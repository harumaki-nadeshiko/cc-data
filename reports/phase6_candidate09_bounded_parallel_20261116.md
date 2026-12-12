# Candidate09受限内存8路复现：32次资源OOM，未得到非OOM FAIL

## 最终结论

按8路×4批实际执行到32个上限，**0 PASS、0非OOM FAIL、32 OOM**。
所有run均用冻结candidate09、2n1s、YCSB64tx/节点、cross100、rucomb0、
phase-markers/drain、43200s timeout、32MiB/file、512MiB/run。
Tier A清理容器未被操作；未改协议、未commit、未运行5-seed；原18/17失败保留。

|批次|label范围|PASS|非OOM FAIL|OOM|
|---|---|---:|---:|---:|
|1|uf09m2-b01-r01..r08-64off|0|0|8|
|2|uf09m2-b02-r09..r16-64off|0|0|8|
|3|uf09m2-b03-r17..r24-64off|0|0|8|
|4|uf09m2-b04-r25..r32-64off|0|0|8|

每label对应容器`p6-<label>`。每批8个slot的cpuset依次：
0–15、16–31、32–47、48–63、64–79、80–95、96–111、112–127。
run独立workspace/IPC/session/out，无共享可写仿真状态。

## 内存与失败分类

- 每run Docker Memory/MemorySwap均6GiB，所有32个Docker `State.OOMKilled=true`已独立核验。
- sampler每个2GiB、最多同时2个；sampler OOM为0，采样均保留退出前现场。
- controller1GiB，offline2GiB，watcher512MiB，设计总和55.5GiB；本轮watcher未启动。
- 宿主启动可用约910GiB，结束约899GiB。上限控制有效，没有扩容逃避约束。
- r02/r03在尚未采样时两个gem5各约2.8–2.9GiB；runner约16MiB、UBIO各约40–46MiB。
  内存压力主要来自gem5，尚未定位其中具体容器/数据结构；不能把它归因于日志采样器。
- 全部在业务run_begin阶段被资源限额截断，未run_end/exit，没有成功global drain。
  OOM不能算协议FAIL，也不能算原18/17的有效复现。未出现非OOM FAIL，因此未人工停止其他run；
  到32个后controller自然退出，没有追加。

## 逐label结果

下表label省略统一前缀`uf09m2-`及后缀`-64off`。sim为最后线程采样tick/1e12，
不是ROI或精确死亡时刻；每格均OOM，同18/17根因关系均“未证实，资源截断”。

|label|commits node0/1|wall秒|sim秒|
|---|---|---:|---:|
|b01-r01|43/41|6631.498|0.067007708|
|b01-r02|48/46|7660.994|0.078007708|
|b01-r03|47/47|7708.048|0.078007708|
|b01-r04|52/37|6987.591|0.071007709|
|b01-r05|21/21|6935.175|0.073007709|
|b01-r06|48/47|7093.062|0.073007709|
|b01-r07|29/33|6303.174|0.066007708|
|b01-r08|42/44|6556.240|0.068007708|
|b02-r09|38/42|6386.103|0.065007708|
|b02-r10|38/48|7112.771|0.073007709|
|b02-r11|49/44|7182.785|0.073007709|
|b02-r12|39/33|6851.982|0.070007709|
|b02-r13|43/48|7035.977|0.071007709|
|b02-r14|10/12|6283.106|0.069007709|
|b02-r15|20/19|6708.602|0.071007709|
|b02-r16|40/43|6889.090|0.070007709|
|b03-r17|44/42|6775.660|0.069007709|
|b03-r18|37/49|6857.803|0.069007709|
|b03-r19|46/43|7301.502|0.074007709|
|b03-r20|38/42|6627.936|0.068007708|
|b03-r21|45/45|7373.580|0.076007709|
|b03-r22|46/39|6565.831|0.067007708|
|b03-r23|45/43|7276.821|0.075007709|
|b03-r24|40/42|6879.941|0.070007709|
|b04-r25|4/3|5345.729|0.059007708|
|b04-r26|45/47|7500.842|0.077007708|
|b04-r27|38/47|6812.498|0.070007709|
|b04-r28|3/3|5498.951|0.060007709|
|b04-r29|42/41|6583.853|0.068007708|
|b04-r30|42/41|6398.842|0.066007708|
|b04-r31|44/40|6604.013|0.067007708|
|b04-r32|43/46|7020.935|0.072007709|

## 退出前现场

控制器每30s从启动采集commits/tick/insts/phase和cgroup usage，全部进度180s不增或
成功提交600s不增触发只读采样。同run采样最短间隔1800s；保存当时进程清单后attach，
不调用inferior函数、禁用pretty-printer/自动Python、最大展开1MiB，map有界和cycle检查。
本轮未再出现上一批SIGILL/SIGSEGV。gdb结束均detach；工具不终止被观察进程。

较明确的commit活锁候选现场（尚非原18/17唯一根因）：

- r14 captures `1794773139`与`1794774944`：同一node0事务12、node1事务1099511627790，
  commits10/12，均abort_lock=true、pendingResponses=0；两次worker在Executor重试sleep路径。
- r25 capture `1794786590`：node0事务6、node1事务1099511627781，commits4/3，
  abort_lock=true、pendingResponses=0。最后一次快照部分内存缺页，明确保留为不完整。
- r28 captures `1794786551`、`1794790162`：同一node0事务5、node1事务1099511627781，
  commits3/3，pendingResponses=0；abort_lock由true变false，worker在metadata CAS/load间变化，
  包含VA `0xfffff0013cc0`、`0xfffff0011ec0`、`0xfffff00132c0`等。

上述说明存在“同一事务成功提交不增长、重试仍执行”的候选活锁，
但没有可信的同一冻结点锁owner/冲突key循环证明，且最终都是资源OOM，不能报唯一根因。
EP pending/ORDER head、home outstanding/epoch原始输出、guest寄存器/缓存行/私有内存均保留。
部分DWARF pair类型仍显示UNDECODED_PAIR；共享backing内存不作为一致锁字证明。

## 下一步实际修复方向

当前唯一可确认的执行blocker是 **Docker 6GiB/run的memory.max在目标64tx完成前触发OOM**。
不能继续用相同限额和binary追加run，也不能未经授权增大总预算。
下一步应先做不改协议的gem5内存归属诊断：在1/3/5GiB点保存进程smaps及有界allocation样本，
区分allocator保留页、ORDER历史/事务日志容器或真正泄漏；只有找到可释放生命周期后再提最小patch。
如果必须增加单run预算，则需重新分配并发数以保持55.5GiB总预算，并先取得用户确认。
若业务活锁机制被独立证实，再评估Executor重试RNG/backoff或acquire/abort记账，
不能先修改RU/after/snapshot机制。

## 收据

远端根：`/mnt/data-xfs/cgc/cc-ep-remote/p6-ru-fix-20261113`。
campaign：`until-fail09-memory-v2/`；逐格表`results.md`、结构化`resource-results.json`，
controller终态`complete.json`；原始内存/cache/core在各run/captures中。
封存`until-fail09-memory-v2-sealed/`已回拷本地
`build/tigon/existing-sharer-ru-20261113/until-fail09-memory-v2-sealed/`。

冻结SHA：
- gem5 `17e06989cc86b7f3d964d96a69629f4386588e523f849fe5eb078da0495cd253`
- UBIO `4f2fc05fad59395ae3124f5c70d8c9c0da52d832ce9907f16150b22f05bdba2c`
- guest `4bfa44e8b3e635b7ff6451cccc3c1960d0f95e28f52baea9146bcc7384314b0c`

每run的SHA、wall、sim、commits、phase、PC、退出/drain、OOM与采样器状态均在summary.json。
本轮仅编排、采样和报告变更；所有执行/离线解码在Docker内。
