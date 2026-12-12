# P6 2n1s YCSB 64tx 停滞诊断

## 结论

**已定位维持停滞的机制：node0 的事务写回被一条永久 BUSY 的 data-bearing ReadUnique 卡住；home 将“已有全局 sharer”一律导向另一个 Upgrade 路径，当前请求却仍沿 ReadReq 重试，没有完成数据/权限接续。**

精确身份：home **0:0**，PA **`0x1001b2c0`**，requester **0:0**，reqId/baseEpoch **16805 (`0x41a5`)**，ORDER **CPU3/context3/generation38105/seq13986**。

这不是“线程都在sleep”的应用 barrier，也没有证据归为此前的 `SnpRespData/BUSY_INTR` 错路由。node0 worker确实不退休；node1则持续发生锁冲突abort和重试。**根因归类为 EP/UBCC 数据获取与权限升级衔接的协议活性缺口**；最初为什么形成该“全局仍是sharer、当前需要数据”的局面，还缺停滞起点的缓存驱逐/目录事件链，不能宣称完整初始因果闭合。

最后检查墙钟约40719s（11.31h），原容器仍RUNNING、事务48/42、无result.json。没有停止或重启原run；原43200s timeout仍由既有runner管理。本报告不把未来超时或运行状态写成PASS。

## 证据与现场

远端 `cgc@10.129.163.38`；根目录：
`/mnt/data-xfs/cgc/cc-ep-remote/p6-markers-20261113/`。

64tx运行：`jobs/2n1s-64tx/build/tigon/sim-2n1s-1794516966285036848/`。

实际SHA：
- gem5 `25ceda152e41e2f167760e090c2d8be6da35bc9ce367f35487a02be1bf1efaff`
- marker guest `4bfa44e8b3e635b7ff6451cccc3c1960d0f95e28f52baea9146bcc7384314b0c`
- UBIO `b1db838f0cf51ffbb46066fa7cbc5bb758f0d7bbf4c23379c60c8a8222f26fe5`

namespace PID：network=8、UBIO=10/16、gem5=22/28、runner=7。诊断均在 `ubcc-dev:ubuntu20.04` Docker中；短时gdb attach/单步后detach，无inferior函数调用、无数据写入、无协议修改。辅助容器使用原PID namespace和SYS_PTRACE，CPU128–129，不修改原run cpuset16–31。最终五个仿真PID都为running、TracerPid=0。

### A. 停滞线程不是被换出/睡眠的worker

|线程|node0|node1|
|---|---|---|
|CPU0 main|Coordinator周期日志/clock_nanosleep|同类周期处理|
|CPU1 dispatcher|IncomingDispatcher::start/fetchMessageFromCoordinator，指令持续增加|同类活动|
|CPU2 logger|周期sleep，指令持续增加|同类活动|
|CPU3 worker|**PC=0x417328，insts=31138038长期固定，status=0**|metadata load/CAS、get/release_migrated_row、abort后sleep，指令持续增加|
|CPU4 manager|coordinator_start轮询/yield|wait4_stop/队列非空等待/yield|
|CPU5|未使用，status=3|未使用，status=3|

guest反汇编确认 `0x417328 = strb w1,[x3]`，符号链：
`dsm::platform::store_byte → tigon_dsm::copy → SCCNoOP::do_write → TwoPLPashaHelper::update → write_and_replicate`。
注意sample的x0是源数据位置，不应误当store目标；目标身份取自EP ORDER和home实参。

node0最后成功marker48：tick76156622000，wall7246.521s；node1 marker42：tick75495816500，wall7182.619s。
node0 worker从采样tick78007708500起固定PC/inst数，至至少517007708500仍相同；一次统计连续438个样本完全相同。增长的是其他线程指令和服务事件，不是该事务进展。

### B. 同一未完成ORDER身份与头部阻塞

多次只读EP快照：
```text
_pendingReadTxns[268546752]:
  homePa/localLinePa=0x1001b2c0 homeNode=0 homeSocket=0
  reqId=epoch=16805 neededPerm=1 writeIntent=true
  outerStartTick=77102046500
  retryCount=207362606 → 207876954 → 208719201
stream cpu=3 context=3 generation=38105:
  next=14049 visible=completed=13985 entries=63
  seq13986: store=true cpuReturned=false localVisible=false localComplete=false
    Grant(node0,socket0,id16805): visible=false complete=false
    Control(node0,socket65535,id13986): visible=false complete=false
_archStoreQueues[(0,0,111296)]: 32 byte stores, first seq13986
```

后续seq13987等private source load已完成，却受连续退休水位阻挡；seq13988等同一cacheline后续字节store也在等。**长期底数是这63条worker责任，不是总ordinary_pending一直恒定64/71**。其他线程的短期pending会使总数上下波动。

UBAdapter同一reqId16805保持inflight，ready response采样为空，重传deadline持续更新。node1采样时pendingRead/pendingGrant/orderChildren为0，worker ORDER已退休到1303/next1304，没有node0同样的长期grant责任。

### C. home收到请求并主动拒绝：最强证据

对运行中的**实际UBIO二进制**设条件断点 `processOuterRequest`，只匹配line=0x1001b2c0；从x86_64 ABI读取：
```text
rsi=0x1001b2c0  rdx=1(Unique)  rcx=1(writeIntent)
r8=0(requesterNode) r9=0(requesterSocket)
stack baseEpoch=reqId=0x41a5
return eax=0xffffffff (-1 / BUSY)
```

单步实际执行分支，排除了completed-read duplicate命中；最终走到：
```text
[UBCC-SHARER-UPGRADE] pa=0x{:x} requester={}
is existing sharer — deferring to UPGRADE_PENDING
```
该点寄存器显示 requester=0、目录sharersMask=**3**（node0和node1）、otherSharers=**2**，`ruCombineEnabled`的实际静态值为0。返回分支位于该binary `processOuterRequest+21647..21712`。

对应现有源码 `modules/ubiomodule/UBCCController.cc:2078–2101`：G_S下existing sharer且`!ruCombineEnabled()`直接返回-1，要求另一个permission-only Upgrade流程接手；不会在这里创建invalidate/grant outstanding。

隔离gem5 `EPBackend.cc:1383–1388` 对负grant清临时outerTxnPending后返回retry；`UBAdapter.cc:719–751`延迟后重发相同ReadReq。现场正是同一身份重复到home，home持续拒绝，责任始终不完成。这解释了为什么UBCC可以几乎全空、EP却一直卡住。

证据文件在 `jobs/2n1s-64tx/`：
- `stall64-home-reject-identity.log`：实参、目录mask、实际reject字符串和配置值。
- `stall64-home-path.log`：沿实际二进制执行的分支路径和返回-1。
- `stall64-home-return-path.log`：completed-read identity查找未命中。
- `stall64-node22-*.gdb.log`：多次EP/ORDER身份；`stall64-node28-1794557171.gdb.log`：node1。

### D. UBCC及队列：不是容量满导致的等待

UBIO本身无DWARF，使用**实际二进制wakeup反汇编确认字段偏移**后只读内存：

|快照|home0|home1|
|---|---:|---:|
|lastStateLogTick|508800013500|508900003500|
|dir/capacity|702/57344|323/57344|
|outstanding|0|0|
|tombstones|0|0|
|resident_waiters|0|0|
|pending_requesters|0|0|

另一home0采样有1条瞬时outstanding，地址**0x1001b400**，并非卡住的0x1001b2c0。无证据指向容量等待、resident waiter堆积或network饱和；目标ReadReq可被home及时取出和处理，排除了它一直堵在网络队列未送达的解释。没有取得所有network/ZMQ队列的精确长度，不能宣称所有队列瞬时为空。

**现有ubio日志末尾不能当当前状态**：两份日志受runner 16MiB保存上限影响，最后落盘UBCC采样tick只有2e9/6.8e9，远早于停滞。gem5-1主日志也已封顶；PC sidecar仍更新。以上当前UBCC值来自现场内存，不来自旧日志尾。

### E. 锁与CHI边界

node1 PC重复经过`get_migrated_row/release_migrated_row/remote_take_read_lock_and_read`，guest.err持续`commit:0 abort:1 (0/1/0)`。样本metadata地址为VA **0xffffe801b400**，值曾为`0x800003c00001b481`，按packed定义包含latch=1、write_lock=1、reader_count=0。随后又见无latch的`0x3c00001b481`；说明不是该metadata latch永久不释放，而是事务锁冲突/回退仍在发生。

这与node0在持锁事务写回中无法完成相符；但没有取得独立锁owner/事务read-write-set快照，**不把node1这个metadata强行宣称为0x1001b2c0所属同一行的锁**。也没有锁持有者被guest调度换出的证据：node0 worker active、固定store、零退休。

gem5 fast无DWARF，诊断曾借同源opt提供类型。EP身份已由独立UBIO ABI实参交叉确认；但opt/fast的NDEBUG可改变布局，CPU深层字段和部分UBAdapter deque解码确实出现不合理值，均排除，不当作内存损坏。Cache TBE表的辅助采样显示空表，但没有完成逐类fast-layout验证，因此**不据此宣布所有Ruby TBE为空或排除全部CHI hazard**。当前已经有独立于这些类型解码的home拒绝分支证明，无需先改CHI transition。

## 128tx PASS对照

`jobs/2n1s-128tx/build/tigon/sim-2n1s-1794516966688280357/result.json` 实际passed=true，wall19835.155s。gem5、guest、UBIO SHA相同，topo相同；环境差异仅quota64/128、session/IPC及容器HOSTNAME（cpuset分别16–31/32–47）。

128tx node0从48→49：tick76635707500→77852879500，wall7146.734→7258.533s；node1从42→43：tick61371559500→62943877500。两节点还都跨过64→65并达到128。128tx两worker最长相同PC+inst数连续采样仅1次；store_byte曾被采样，但没有64tx的长期零退休。

因此“在第64次事务触发固定barrier/计数溢出”不符合现场：失败时只成功48/42，尚未到64停止边界；更可能是请求交错/缓存状态触发的活性缺口。PASS没有同址完整trace，不能声称它走过完全相同hazard并证明安全。原RUNNING停滞不被128tx PASS覆盖。

## 应修哪里与下一步最小实验

1. **修复评审重点是UBCC G_S existing-sharer RU准入与EP/CHI fallback接续**，不是Tigon barrier或放大ORDER容量。核对本地数据已丢失但全局sharer仍在时，数据获取与权限升级谁拥有完成责任，如何从BUSY进入有进展的替代路径。
2. 现有`ruCombineEnabled()`分支与CHI `Initiate_ReadUnique_HitUpstream`的shared-data→Upgrade fallback可供比较；本次未启用、不改值，也不把简单开启开关当已验收修复。尤其要查为什么当前发出neededPerm=1/writeIntent=true而未落入可完成的shared-data fallback。
3. 最小定向实验：2节点、同一条home0 line；建立global G_S/sharers={0,1}，令node0丢失实际本地数据副本但保留全局sharer，再执行node0 byte store。冻结同样binary配置，观察ReadReq/BUSY/Upgrade的责任接续；只记录目标line、reqId、expected债务和缓存目录，不跑大矩阵。
4. 若不能直接构造上述状态，只重跑一次同64tx，围绕tick **76–78e9**、line **0x1001b2c0** 及其metadata加有界只读trace。需要补起点的last-data eviction、EP-RNF/global sharer、HNF需求/TBE及该事务锁owner，区分遗漏fallback、目录过期和队列唤醒丢失。
5. 不扩大timeout当修复，不丢pending、不放宽门禁、不新增宽松transition。原run保持运行，原runner自然超时后应记录TIMEOUT，不重新标签。

汇总快照：远端 `stall64-diagnosis-snapshot.json`；采样脚本 `apps/tigon/stall64_evidence.py`。新增gdb脚本只用于诊断；本轮无编译、无协议修改、无commit。
