# P6 candidate09：4路48GiB动态内存归属

## 结论

本批4个独立run均 **64/64 PASS，0 FAIL、0 OOM**，完成自然退出和global drain。
没有重跑旧验收目录；这是新内存归属观测批次，没有修改协议或guest，未commit。
用户允许全PASS后追加，本轮先封存完整动态统计，**未追加下一批**。

主要内存归属已明确到 **两个gem5进程的用户态`[heap]`**：

- 运行期gem5合计PSS拟合增长55.6–66.7MiB/min，UBIO、runner、sampler远小于此。
- cgroup峰值17.950–18.960GiB，均发生在两个节点已经64提交、`run_end`之后的退出阶段。
- 峰值时gem5合计PSS17.417–18.365GiB；单gem5最大的heap映射RSS约8.236–9.496GiB。
- 峰值file/page-cache约84–86MiB，slab约1.7–2.5MiB，pagetables约39–41MiB，sock=0。
- 退出后cgroup回落约0.101–0.102GiB。不能把退出释放后的首尾斜率当运行期增长率。

**这是进程/映射归属，不是分配调用栈根因。** 尚不能区分活对象积累、真实泄漏或tcmalloc保留；
也不能把PASS曲线直接代替之前长重试/OOM的完整smaps曲线。

## 运行配置与预算

全部：candidate09、2n1s、YCSB64tx/节点、rucomb0、cross100、phase-markers、drain、
timeout43200、file-limit32MiB、run-limit512MiB。每格独立目录/IPC/session/out。

|label|容器|cpuset|run cap|结果|wall秒|
|---|---|---|---:|---|---:|
|ua09-b01-r01-64off|p6-ua09-b01-r01-64off|0–15|48GiB|PASS64/64|9502.855|
|ua09-b01-r02-64off|p6-ua09-b01-r02-64off|16–31|48GiB|PASS64/64|9887.170|
|ua09-b01-r03-64off|p6-ua09-b01-r03-64off|32–47|48GiB|PASS64/64|9948.656|
|ua09-b01-r04-64off|p6-ua09-b01-r04-64off|48–63|48GiB|PASS64/64|9767.245|

4×48GiB run +2×4GiB sampler +2GiB controller +4GiB offline +512MiB watcher =
**206.5GiB ≤210GiB**。MemorySwap=Memory；采样collector计入各run的48GiB cgroup，
不额外扩大预算。独立watcher512MiB采集helper资源。
启动要求MemAvailable≥200GiB加完整预算；执行中低于200GiB或PSI越阈值先留证再停止自身campaign。
保留上次阈值：some avg10≥1%或full avg10≥0.1%。
437个controller宿主压力样本，最低可用 **803.970GiB**，some/full avg10最大均0。
没有触发压力保护，没有修改/登录/重启gunicorn、lab-web、user@1006、systemd/oomd或Tier A。
未独立审计外部服务存活，不能承诺所有外部负载的oomd行为。

## 从启动开始采集的字段

`ru_attribution_run.py`先启动collector再调用原`ru_campaign.py`，冻结binary/guest不变。
collector每15秒采集，样本含wall时间与采集耗时，非原子同时快照：

1. 自身cgroup `memory.current/peak/max/stat/events/pressure`，stat保留全部字段，包含anon/file/
   slab/kernel_stack/pagetables/sock；值统一bytes。
2. namespace内gem5、UBIO、networksim、runner、collector：PID及start_ticks防PID复用，
   `/proc/PID/status` VmRSS/VmHWM、`smaps_rollup`所有数值字段（RSS/PSS、Private/Shared、Swap）。
3. smaps流式遍历，不保留全文件在内存；匿名、heap、file、special各保留RSS最大的5个映射，
   以及每类总RSS/PSS/Size。没有调用inferior函数或读服务进程。
4. 读取guest phase marker/per-tx commits、线程PC tick/insts并关联到同一wall样本；
   `run_begin`作为worker开始标记，不虚构额外worker_start。无marker时标init。
5. 日志/证据磁盘大小单列`evidence_bytes`，不是RSS；helper容器内存另记`helpers-memory.jsonl`。

采样质量：每run634/660/664/652个样本，最大间隔 **15.016s**，最长采集0.693s。
helper采样实际峰值：controller约13.7MiB，watcher约10.6MiB，offline约682MiB，
gdb采样器约368–381MiB，均在限额内。采样器OOM=0。
RSS会重复计共享页，归属以PSS与cgroup stat交叉校验；cgroup异步stat与逐进程读取存在时间偏差。

## 0→10→50→100%成功事务进度

百分比定义为**两个节点各自至少达到64的相应比例**，不是整个生命周期wall比例。
10%首次满足为7提交；100%不等于退出/drain。0%取首个双方节点可观测样本，约15秒。
下表为对应样本cgroup current GiB，括号为采样wall秒：

|run|0%|10%|50%|100%|全生命周期采样峰值|
|---|---:|---:|---:|---:|---:|
|r01|0.615(15)|1.525(1501)|4.784(5015)|9.071(9098)|18.960|
|r02|0.614(15)|1.748(1727)|4.568(5510)|13.453(9684)|17.950|
|r03|0.613(15)|2.343(2192)|4.362(5660)|8.610(9579)|18.869|
|r04|0.613(15)|1.603(1531)|3.879(4910)|13.787(9564)|18.776|

峰值不是只看终态：r01/r03在100%提交时仍约9/8.6GiB，此后退出阶段跃升到约19GiB。
r02/r04的node0先完成64提交，其后超过12GiB时node1仍59/58，需逐node phase解释。
这些现象需进一步关联gem5退出/drain/统计输出分配，不能仅从map名断言具体函数。

### 首次越过阈值

|run|阈值|wall秒|node0/node1 commits|最后线程tick|
|---|---:|---:|---|---:|
|r01|6GiB|6185.8|39/43|65007708500|
|r01|12GiB|9128.5|64/64|97007708500|
|r02|6GiB|6891.4|45/43|74007708500|
|r02|12GiB|9218.5|64/59|99007708500|
|r03|6GiB|7251.8|47/44|78007708500|
|r03|12GiB|9669.0|64/64|103007708500|
|r04|6GiB|7056.6|51/44|76007708500|
|r04|12GiB|9008.4|64/58|97007708500|

所有run均未越过24/32/48GiB；完整wall/tick/commits/phase已写thresholds_gib，未发生不填造值。

## 归属与斜率

OLS斜率仅纳入存在gem5进程的样本，排除进程退出后的RSS归零；包含退出前阶段，
所以它描述该观察区间而不是纯业务ROI，也不是单凭斜率判定泄漏。

|run|cgroup OLS MiB/min|gem5合计PSS OLS MiB/min|峰值gem5 PSS GiB|峰值UBIO PSS GiB|峰值network PSS GiB|
|---|---:|---:|---:|---:|---:|
|r01|67.75|66.72|18.365|0.303|0.159|
|r02|66.89|65.84|17.417|0.307|0.110|
|r03|56.47|55.59|18.281|0.329|0.172|
|r04|66.65|65.52|18.326|0.207|0.113|

峰值runner合计PSS约0.019–0.021GiB，collector约0.007GiB；绝非主导项。
最大gem5文件映射RSS约29MiB+15MiB，远小于heap。原始smaps区分Private_Clean/Dirty、
Shared_Clean/Dirty、Swap；本机无swap，采样中Swap=0。

## PASS与长重试/OOM的分组边界

本批全部PASS，没有长重试OOM终态可做同采样器的因果对照。之前32GiB批次存在9OOM和
稳定重复txn现场，但没有从启动到结束同分辨率的smaps归属序列，不混入本批拟合。
本批采样器误触发的drain阶段“无提交增长”快照不算业务失败。
下一步优先在**隔离诊断构建**增加分配调用栈或allocator统计，重点观察run_end前后，
分别验证活对象、历史记录和allocator空闲保留；不得直接修改RU/after或扩大cap掩盖问题。

## 证据路径与SHA

远端根：`/mnt/data-xfs/cgc/cc-ep-remote/p6-ru-fix-20261113`。

- 原始序列：`until-fail09-4way48g-attribution/<label>/attribution/memory.jsonl`
- 最新单样本：同目录`latest.json`
- helper归属：campaign下`helpers-memory.jsonl`
- 摘要：`attribution-summary.json`、`final-attribution.json`
- host保护：`pressure.jsonl`、`host-pressure.json`
- 各run真实收据在对应`build/tigon/sim-*/result.json`，commands/environment/drain保留。
- 封存已回拷：`build/tigon/existing-sharer-ru-20261113/until-fail09-4way48g-attribution-sealed/`。

冻结SHA：
- gem5 `17e06989cc86b7f3d964d96a69629f4386588e523f849fe5eb078da0495cd253`
- UBIO `4f2fc05fad59395ae3124f5c70d8c9c0da52d832ce9907f16150b22f05bdba2c`
- guest `4bfa44e8b3e635b7ff6451cccc3c1960d0f95e28f52baea9146bcc7384314b0c`

执行脚本仅编排和只读采样变化，全部执行/分析在Docker标准镜像中。
