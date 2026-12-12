# a05 latch 复核与 a06 独立退避实验

## 第二轮独立复测完成：a06 两批共 8/8 PASS

本节覆盖下文首轮时的数量口径。第二轮不重建、不改协议/guest，启动前对远端
输入重新计算并校验三个SHA，全部与首轮一致。新campaign为
`systematic-a06-4way48g-r2-20261123`，没有复用或覆盖首轮目录。
两批按时间先后独立启动，不是同一结果重复计数；不是不同seed覆盖证明。
本次完成第二批后封存，未追加可选第三批。

### a05/a06逐run总表

|候选/批次|label|commits|wall秒|采样峰值GiB|状态|两gem5/两UBIO自然exit0|global drain|
|---|---|---|---:|---:|---|---|---|
|a05|sysa05-b01-r01-64off|36/26|30898.749|35.174|非OOM STALL，手工停止|否|否|
|a05|sysa05-b01-r02-64off|64/64|10073.315|21.931|PASS|是|是|
|a05|sysa05-b01-r03-64off|64/64|9440.294|17.683|PASS|是|是|
|a05|sysa05-b01-r04-64off|64/64|9997.009|20.227|PASS|是|是|
|a06第一批|sysa06-b01-r01-64off|64/64|9760.664|19.485|PASS|是|是|
|a06第一批|sysa06-b01-r02-64off|64/64|9325.294|19.026|PASS|是|是|
|a06第一批|sysa06-b01-r03-64off|64/64|9375.590|19.010|PASS|是|是|
|a06第一批|sysa06-b01-r04-64off|64/64|9734.458|18.173|PASS|是|是|
|a06第二批|sysa06r2-b01-r01-64off|64/64|9367.140|18.674|PASS|是|是|
|a06第二批|sysa06r2-b01-r02-64off|64/64|9908.284|21.493|PASS|是|是|
|a06第二批|sysa06r2-b01-r03-64off|64/64|9823.373|19.366|PASS|是|是|
|a06第二批|sysa06r2-b01-r04-64off|64/64|9806.036|18.450|PASS|是|是|

所有峰值列统一为controller最大采样current，不是内核精确peak。第二批保存的
memory.peak分别为20051210240、23079596032、20794863616、20322353152 bytes；
尤其r04采样current最大值低于内核peak，不能混用。原15秒attribution序列保留。

第二批配置与首轮相同：2n1s/64tx/node/off/cross100/markers/drain/timeout43200；
每run48GiB，四容器独立workspace/IPC，cpuset0–15、16–31、32–47、48–63。
逐run memory.events oom/oom_kill均0，OOMKilled=false；宿主最低MemAvailable
921284886528 bytes，PSI some/full avg10最大均0。启动前可用959527492KiB、PSI0。
pressure.jsonl、启动收据、attribution的前/中/退出阶段序列均封存。

四run的markers、ORDER/UBCC、WAL/fsync、ring/drain及运行配置门禁全部通过。
network的exits_before_cleanup仍为null，不声称network自然exit0。退出阶段出现
自动ALL_PROGRESS_FROZEN capture后均正常完成；这些capture保留，不当成业务stall，
没有人为停止run或拖延到43200s。最后docker ps确认第二批无业务容器仍运行。

### 收据与结论边界

第二批远端封存：`systematic-sealed-1795407673/`；本地：
`build/tigon/existing-sharer-ru-20261113/systematic-sealed-1795407673/`。
223文件SHA在Docker内全部核验通过，首轮同样223文件封存不变。
summary.json列结果，complete.json保留四个真实result路径、SHA、exit/drain检查。

**a06两次独立4x48GiB批次共8/8 PASS、0 OOM、未观察业务stall。**
这增强该配置下的重复运行证据，但a05 36/26精确冲突因果链仍未严格闭合；a06已
变更guest退避实现，不是guest不变的纯协议对照。原18/17未复现、未获修复证明，
不能将本结论表述为所有liveness路径或无限运行下全面安全/无饥饿已证明。
本次只追加复测和报告，无协议改动、无构建、无commit/push/reset/checkout，
未修改gunicorn/lab-web/user@1006/systemd-oomd，未删除旧失败。

## 结论及证据强度

**a06 一轮4x48GiB全部PASS；a05仍未验收，原18/17未复现。**
本次反驳了“a05 r01一直卡在最后看到的metadata latch”这一推断，发现并修正了
retry delay RNG被事务seed恢复的缺陷。但尚未取得原a05每次失败的精确冲突因果链，
不能把4 PASS升级成“原36/26唯一根因及全部协议安全已证明”。

## 15轮capture、30份双端guest栈复核

使用原guest ELF及原snapshot.bin，在标准Docker中执行ru_snapshot_core.py，
再用gdb-multiarch/ru_offline_state.gdb离线解码，不调用live inferior，不修改锁。
收据：`build/tigon/existing-sharer-ru-20261113/a05-latch-audit-20261123/`。
每个capture下两份 `gem5-N.snapshot.latch-state.txt`；summary.json保留事务和阶段。

最后capture1795386296：
* node0 worker id0 / guest LWP104，transaction_id=38，abort_lock=true，pendingResponses=0。
* 栈：Executor::start → TwoPLPasha::abort → release_migrated_rows →
  release_migrated_row → MetadataShared::lock → platform::cas。
* readSet[5] key=30、partition1、cached_migrated_row=0xfffff00100c0；该VA是metadata
  对象/64B对齐地址。未把cache中同低位的0x100100c0擅自认作其homePA。
* ELF反汇编PC0x4ca4ec=`stlxr w4,x1,[x20]`，x20=0xfffff00100c0。
  x2(expected)=x3(LL读取)=0x1c008010141，x1(desired)=0x800001c008010141。
  **LL读到的latch(bit63)=0**；这是尝试获取锁的瞬间，不是锁被占住的证据。
  不把尚未执行的STLXR状态寄存器当成功；没有伪造原子完成。
* node1 worker id0 / LWP110，transaction_id=1099511627804，abort_lock=true，
  pendingResponses=0，处于Executor.h:208退避睡眠。

跨capture反证：
* node0在1795360921对同一0xfffff00100c0执行unlock；1795362740在
  remote_write_lock_release；1795377236再次在成功remote_take_write_lock_and_read
  的unlock路径（success=true）；其他capture切换到0xfffff0010ac0/1ec0及睡眠。
* node1也在reader decrement、unlock、write/read获取、abort释放和睡眠间变化。
* 30份栈始终是同两个事务ID，但abort_lock在true/false间变化；没有线程退出证据。

因此可分类为“事务重试无提交”，**不是已证明的单个lost latch unlock，也不能
认作正常有限竞争而撤销FAIL**。既有两home LL/SC和turn释放计数继续推进与此吻合。
metadata word未编码可直接读取的worker owner/transaction generation，不能凭bit63
推导owner；tid字段也不能无依据当latch owner。

## snapshot局限与对照

离线core不包含上述DSM VA：gdb明确报Cannot access memory。cache dump必须按真实
PA映射及state权限解释，不能按地址后缀或无效cache数据拼出锁owner。
a03/a05 PASS没有同事务/同阶段冻结快照，不能伪造相应metadata行的逐字对照；
本轮对照仅有其真实完成/drain和新a06业务运行结果。原a05最后unlock“最后写者”
链及每次abort触发者尚缺；本次未宣称数据面可见性错误被完整排除。

## 可复现的retry缺陷与修正

Executor两个失败分支原序列：
1. 从workload `random`取sleep delay；
2. `random.set_seed(last_seed)`；
3. reset并重试同事务。

如果重试执行消耗相同随机序列，下一次delay相同；调度退避也被回滚，不能保证
打破重复竞争相位。冻结seed node0=89430820751818、node1=28021027234484。
新增 `RetryBackoff.hh`：独立node/worker流，只在实际abort后的sleep分支前进，
不恢复；两个失败分支均使用它。事务输入seed仍按原逻辑恢复；不换事务、不跳过
rollback、不改变锁字、CAS/内存屏障、不强制unlock、不增加timeout。

`prepare.py`生成overlay；`build_retry_guest.py`另建private source/ELF，未覆盖
原source及bench_ycsb.elf。该修正解决调度随机性退化，不提供无限对抗调度下的
确定性无饥饿定理；原36/26是否仅由此造成仍是实验支持而非严格反事实证明。

## 测试

Docker内 `tools/tigon_retry_backoff_test.cc` PASS：冻结seed重复128次，旧delay集合
大小1，新流超过32种，且workload seed不变；另含固定冲突相位模型的旧不进展/
新能分离。**这是退避缺陷的确定性模型，不是gem5原36/26复现。**
原系统回归再次PASS：`systematic-tests-1795397164/`（旧Read和旧drain预期abort
仍按具体断言匹配，非把任意崩溃计作old-fail）。

## a06构建身份

指定build_ru_candidate.py --name systematic-liveness-20261123-a06 --jobs 4完成。
* UBIO `e67b384a7c3b62ca6f9ef3bc5a681a22570c4a6b2a9760233501374118781672`（与a05一致）
* gem5 `6ab4135da00c606bb63f32413df9f0e582d69998ce2c314fca0557793034959c`
* 新guest `997e0e282cf20ee31cb2a8a7bc1b92c1922103b1409622da89a8689c01237af4`

guest manifest：`build/tigon/retry-guest-a06/manifest.json`，command.json/build.log保留。
本轮没有gem5协议源修改，但重建二进制SHA不同，严格使用新SHA记录，不冒用a05。
因包含guest修正，这不是“只换home协议、guest完全相同”的对照。

## 4x48GiB最终结果

配置：2n1s、64tx/node、off、cross100、markers/drain、43200s上限；独立容器/目录/
IPC，cpuset分别0–15/16–31/32–47/48–63。没有为了等待超时拖延PASS。

|label|commits|wall秒|采样峰值GiB|status|
|---|---|---:|---:|---|
|sysa06-b01-r01-64off|64/64|9760.664|19.485|PASS|
|sysa06-b01-r02-64off|64/64|9325.294|19.026|PASS|
|sysa06-b01-r03-64off|64/64|9375.590|19.010|PASS|
|sysa06-b01-r04-64off|64/64|9734.458|18.173|PASS|

四run OOM events=0；MemAvailable最低918739726336 bytes，PSI some/full avg10最大0。
四run两gem5和两UBIO自然exit0、global drain/ORDER/UBCC/WAL/fsync/ring门禁为真。
network在exits_before_cleanup字段为null，不写成network自然exit0。
退出阶段触发ALL_PROGRESS_FROZEN capture后正常完成，保留capture；不把这些当
业务stall。未kill任何本轮run。

封存远端`systematic-sealed-1795397137/`已回拷同名本地目录，223文件SHA全部通过。
含result、pressure/progress、15秒attribution、live/PC、capture等。

## 验收边界

a05仍FAIL；a06本轮4/4 PASS、未观察36/26或18/17。没有原失败checkpoint恢复后
仅更换退避的反事实执行，缺失精确冲突owner链；不得因此宣称全面修好。
无commit/push/reset/checkout；旧SHA和证据保留；所有构建/测试/离线分析/仿真
在Docker；未修改禁止操作的系统服务。
