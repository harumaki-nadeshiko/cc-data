# Phase 3.5–8 交付实施与容量计划（2026-11-06）

## 0. 决策摘要

**采用 12 周主交付计划，8 周完成集成与首批正式结果；保留 54 单元、5 seeds、270 runs，主方案调整为每 run 10s O3 预热 + 10s O3 ROI。** 正式批次按 1/2/8 节点的实际 host 权重、内存、写时复制增量联合准入；第 2 周冻结资源路线，第 6 周冻结 QPS 和统计方案，第 7–11 周生产，第 12 周复核交付。

实现预算采用 **2 名全职工程师、合计约 90–110 人日**：A 负责模拟时间/三臂/资源工具，B 负责 MySQL/XA/Tigon；统计与验收分别由另一人交叉检查。单人实施采用 **18–22 周**排期，依据是相同人日预算加正式批次重叠运行时间。以下速度收益属于待测目标，日历准入由测量值决定。

### 交付参数决议

| 项目 | 执行方案 | 量化依据与冻结点 |
|---|---|---|
| 正式矩阵 | 保留 `3 arms × 3 node counts × 6 workload/QPS profiles = 54` | MySQL 4 档 + TPC-C + YCSB，5 个配对 seeds，共 270 runs |
| O3 预热/ROI | 主方案 **10s+10s**；同矩阵 **5s+5s** 为容量降档；**30s+30s**为长窗校准及完整规格升级档 | 20s 相对 60s 成本 1/3；10s 相对 60s 成本 1/6；第 6 周以稳态、有效样本和预算共同冻结 |
| seeds | 正式固定 101/202/303/404/505；pilot 用 901/902/903 | 三臂、节点数、arrival/key trace 使用同一 seed 家族；正式先完成全部 5 seeds 再作结论 |
| host 预算 | 生产 **384 logical-CPU 权重**，64 工程/统计，64 OS/服务/余量 | 当前 litmus 使用 300，余下 212 中给新任务 128、余量 84；完成后转上述生产划分 |
| 主日历准入 | 有效 node-slots `C≥76`，20s 单 run 计划成本 `d≤1.867 天` | 等价于当前保守成本 3.733 天的 ≥2×净加速；生产含打包/重试预算 **约 30.5 天** |
| 容量降档 | `C≥76` 时，5s+5s、基线速度即可达到同样约 30.5 天 | 用长窗对照、事件数量和统计 CI 冻结短窗，不按结果正负选择窗口 |
| litmus | 360 格各 **10k×5**，当前 seed101 计入，新增 4 seeds | 新增 14.4M 迭代；300 核预算 **7.8–8.5 天**，计划 10 天；三拓扑全覆盖 |
| 完整 30+30s 升级 | `C=76` 时净加速约 **6×**，或约 **228 node-slots + 2×** | 两者均将完整 270-run 批次压到约 31–34 天；作为第 2 周容量分支实测决策 |

**保留的质量标准**：Goal1 十二组比较的 ΔL 95% CI 下界>0；Goal2 MySQL L(8)≥0.95；Goal3 TPC-C≥0.8、YCSB≥0.5。正式报告同时列点估计和 CI，采用更强的“下界越过阈值”作为推荐签收口径。性能目标由实验判定；工程完成 gate 是可复现、正确、有明确统计 verdict 的完整交付包。

窗口长度是交付规格的显式修订项。第 6 周签署 `campaign-v1.json` 后执行；若项目选择原始 30+30s，则按上表增加容量/取得净加速，或采用第 3 节计算出的延长日历。

---

## 1. 证据基线、代码依据与待测量定义

### 1.1 已有实测

* litmus 时间截面：2026-11-06 09:24，267/360 完成、已完成项全 PASS，24 active，weight 300/300，busy avg 263.6，40.9h；剩余预计 6–10h。**当前封账状态由 360/360 verifier receipts 确认**，当天 D1 完成收尾审计；预算使用整批 46.9–50.9h。
* Atomic init：64 核 fast 4578s，32 核 fast 4709s，64 核 opt 5172s。fast 相对 opt 实测 wall 降幅 **11.49%**；64 相对32降幅 **2.78%**。
* O3-32 L1 ready 2830.89s，总3316.45s；无 cache ready5821.96s，总6759.31s。L1 对启动 wall 降幅 **51.37%**，全链约 **50.93%**。当前持续 UPDATE 成本已经来自 **L1+fast**，预算在此基础上计算。
* 持续 UPDATE：14980–15113 wall秒/sim秒；保守60s成本 **11.2天**，单次启动另计0.033天。正式 busy 窗口 60.63s wall 内完成55 device/28 fsync，60.64s内53/26。
* 当前 MySQL 功能链用 host AF_UNIX 连接两个独立 SE 实例。服务器执行成本可作为本计划初始标尺；正式请求延迟和 offered QPS 在统一模拟时间接入后重新计量。
* 完整历史证据：`reports/phase3_o3_server_20261106.md`、`apps/phase3/transparent-evidence/o3-diagnose/summary.json`。

### 1.2 代码核对给出的实施边界

| 代码位置 | 现有能力 | 下一步实现/测量 |
|---|---|---|
| `configs/phase3/transparent_se.py:53–88` | 单 System、SimpleMemory、每CPU一个 createThreads；可选32KiB L1 | 新建 `configs/phase4/application_se.py` 接生产 CHI/DSM 多节点拓扑；与 P3 classic L1 的结果分别记录模型身份 |
| `apps/phase3/UnixSocket.hh:32–58,67–87` | 非阻塞 host socket，模拟事件每1µs轮询；流式数据路径为AF_UNIX | P4新增同一模拟时间域的字节流 endpoint 和已标定网络适配；host wall 只负责执行/监控 |
| `apps/phase3/PersistentDevice.hh` | 380MB/s、100µs flush、depth64；每请求日志 | 保留服务模型，添加计数/摘要模式、可序列化状态；持续进展用完成数和责任计数 |
| `apps/phase3/Compat.hh:174–199` | timed futex等待列表与超时事件 | 核对 checkpoint 时waiters、deadline、ThreadContext重绑定；先实现同进程Atomic→O3切换 |
| `apps/dsm/dsm.h`、`platform.h` | allocator、MCS/RW、MPSC/SPMC/MPMC、barrier | 新应用直接调用公开接口，P2目录及harness保持冻结 |
| `apps/dsm/README.md:143–145` | CAS前dmb sy；generation访问枚举存在随历史增长成本 | D3测1k/2k/4k/8k应用消息，拟合线性/二次项；预算引入实测`g_n`；按安全quiescent边界设计P4适配层epoch轮换 |
| `scripts/run_litmus_pilot.py:47,627–650` | 已有9.9/15.1/33.8权重、三拓扑、seed、rounds、严格verifier | 原样调用，新增外层排程/收据索引；每次仿真仍执行冻结Phase1检查器 |
| `configs/phase3/frozen.json` | 旧二进制/源码hash和旧SQL状态 | 新建P4独立manifest，引用新PASS证据与旧标定；D1重新哈希并校验一致性 |

仓库应用入口当前是 `apps/dsm/` 和 `apps/phase3/`；P4–P8代码作为新目录/脚本实现。Tigon artifact、论文/代码版本、编译依赖在D1–D2锁定到明确SHA；D3产出原生参考结果。此项投入上限2人日，产出供应来源、API清单、workload contract及构建receipt。

### 1.3 “5核/节点”分成两个参数

1. **host_weight_per_node=5**：调度gem5+ubio+networksim+client的宿主预算，影响并发准入。
2. **guest_contexts_per_node**：当前MySQL已验证32；8触发clone EAGAIN。正式先保留32，测16/24/32/40的创建峰值和ready/SQL。

gem5单进程通常以一个host执行线程驱动多个guest O3核。把32 guest核改成5不会自然得到6.4×host加速。若业务要求“5个活跃计算核”，单独实现SE线程复用/调度模型并验证公平性，或采用全系统Linux调度；这条路线估计10–20人日，安排到主交付之后。主计划通过**host权重压缩和空闲上下文成本实测**取得容量收益。

---

## 2. 分阶段实现、测试与工期

所有新增代码在 `apps/phase4..6/`、`configs/phase4..8/`、`scripts/phase4..8_*`；保持Phase1/2源码与harness、O3 pipeline主体冻结。编译/链接/原生单测/模拟/分析脚本都在 `ubcc-dev:ubuntu20.04` 中执行；保留工作区patch和manifest，以交付包封版。

| 阶段/周 | 实施任务与改动点 | 人日 | 依赖 | 验收gate与时间目标 |
|---|---|---:|---|---|
| **3.5 W1–2** | 独立应用runner；host/guest资源分离；预置datadir；同进程Atomic启动→drain→O3；统计分窗；日志摘要；PGO A/B；容量探针 | 12–16 | 现有P3 PASS | 3 seeds SQL正确；切换后寄存器/进程/FD一致；定时器唤醒；5/10/30s成本模型；host/RSS/磁盘p95；取得主档净加速或短窗档资格 |
| **4 W2–3** | `arm_manifest.json`冻结vanilla/optimized/ha-vi；应用配置接生产CHI/DSM；统一时间loadgen/网络；JSON结果schema；三臂相同CPU、内存、设备、arrival trace | 10–12 | 3.5时钟、P2接口 | 1/2/8节点每臂：请求数/返回值/事务校验相等；网络与storage标定误差≤10%；send≤delivery≤response；协议责任归零 |
| **5 W3–5** | MySQL分片路由、DSM请求/结果ring、worker connector、XA协调器、去重表和事务oracle；跨片2PC | 20–24 | P4基础、P2库 | 1k原生事务/seed，5 seeds；1/2/8节点gem5短跑；单片/跨片commit+abort+重试；金额/库存守恒、无部分提交、XID闭合；预算`g_8`上界 |
| **6 W3–5** | Tigon-HWDSM适配：版本冻结、record布局、DSM ptr/allocator、锁/发布、分区、TPC-C/YCSB驱动及参考oracle | 16–20 | 与P5共享P4后端 | 相同输入trace与参考实现最终hash一致；事务/读一致性与原算法相符；1/2/8节点3 seeds；生命周期/队列满/跨home边界PASS |
| **7 W5–6** | pilot36、QPS容量搜索、稳态/窗口长度/自相关分析；6个TPC-C/YCSB补充容量pilot；长窗anchor9 runs；冻结矩阵/统计/资源manifest | 10–12 | P5/6正确性 | QPS四档、workload mix、topology、5 seeds、窗口和warmup写入campaign-v1；预测正式≤35天主预算；稳态与CI精度gate见第5节 |
| **8 W7–11** | 270runs按配对三臂块调度；rolling checker、摘要归档、分层bootstrap；参数固定后的全矩阵run | 12–14 | P7冻结 | 每cell5 receipts、模拟时长精确、全部value checks、完整事务账；Goal1/2/3逐项数值判定 |
| **交付 W12** | 二次计算、配对索引/异常闭合、图表、复现说明、10%运行抽检或必要补seed | 8–10 | P8 | 数据→表→结论可重算；明确规格版本、ROI和seed；附所有PASS/重跑记录 |

总量88–108人日，按90–110人日配置。W1–6有效开发60人日；W7–12还可投入60人日用于集成尾项、观察与复核。W5长窗校准与W7生产重叠，把耗时实验放入夜间/周末执行。

### 2.1 Phase 4 三臂公平基线

采用仓库既有三臂名：`vanilla`、`optimized`、`ha-vi`。逐字段复制冻结model receipt，包括directory策略、batch-RS、silent-upgrade、direct-fwd、fence域、LL/SC模式；与 `reports/m1_r2_matrix_usage.md` 对照。每run记录真正传给gem5、ubio、networksim的最终环境和参数，三臂差异只出现在授权算法字段。

P3 classic L1 单机是功能/执行成本基准；正式三臂使用相同的生产CHI配置。P4在同一1节点负载上测classic→CHI成本比，纳入`g_n`，并重新跑设备/网络标定与QPS搜索。

正式时钟方案：负载发生器按global sim tick产生到达；网络消息带send_tick/sequence，接收事件按标定延迟和带宽排序。多进程沿用生产同步/网络传输，测lookahead 0.1/0.5/1/5µs；全局ROI屏障要求节点模拟时间到齐并关闭跨边界记账。guest mysql CLI用于功能对照；正式connector保持真实MySQL协议/SQL执行，输入到达和输出完成都用统一sim tick记账。

### 2.2 Phase 5 最小可交付数据路径

`global arrival → shard router → DSM request ring → per-shard guest connector → mysqld → DSM response ring → coordinator → completion`。

* MySQL服务端二进制保持原样；新增connector链接协议客户端和P2 DSM库，直接运行在guest环境；每个fragment的DSM入口、socket请求和响应均带`request_id/transaction_id/sequence`。
* 分片键、跨片比例（建议pilot 0/10/50/100%）、数据规模、读写比先写manifest；正式使用交付要求指定的mix。
* XA状态机：START→SQL→END→PREPARE→决定记录fsync→COMMIT/ROLLBACK→所有participant确认→返回。持续成功路径保留真实prepare/commit持久化开销。
* 单片显式走本地事务优化；三臂使用同一规则。重试重用逻辑事务ID、增加attempt；最终commit只记一次。
* 新协调器采用quiescent批次发布和回收，不复写P2原语。满队列产生明确backpressure与admission计数；attempt/commit/abort/retry全部统计。
* 调试测试覆盖timeout/重复request/连接重建；主工期聚焦稳态事务正确性和性能。XA prepared数量最终为0，`XA RECOVER`与协调器账本对齐。

### 2.3 Phase 6 Tigon-HWDSM

先冻结Tigon具体算法和artifact，再适配它的共享对象、并发控制及索引访问；把原语映射到`dsm::ptr/space/allocator`和已验收的同步API。原生后端承担大规模数据/事务oracle测试，gem5后端承担实际DSM/一致性访问与时间测量。

TPC-C固定warehouse/shard映射、new-order比例、remote比例、think-time、输入数据seed；YCSB固定A/B/C或交付指定mix、Zipf参数、value大小、读一致性和记录数。每node弱扩展数据量和全局强扩展数据量各做pilot，正式只采用冻结的一种并清晰命名。三臂运行同一应用与输入。

---

## 3. 资源算账与1/2/8节点混合排程

### 3.1 正确的计费单位

每个node count有 `3 arms ×6 profiles ×5 seeds=90 runs`。

```
run数                 = 90+90+90 = 270
node-run数            = 90×1 +90×2 +90×8 = 990
原60s总node-slot-days  = 990×11.2 = 11088
C                     = min(C_CPU, C_RAM, C_disk, C_IO, C_FD)
C_CPU                 = floor(B_host / measured_host_weight_per_node)
T理想                  = Σ_run[n_run × d_run] / C
T计划                  = T理想/0.85 + 最大单run成本 + 0.033天
```

`0.85`是计划利用率，覆盖packing、checker、重跑和尾部等待；实测重跑率单独留账。每个多节点run的`d_run`由最慢节点和同步决定，而节点数通过资源权重计入；使用monolithic多System时，实测事件总量直接决定d_run与CPU权重，采用同一总core-hour公式。

### 3.2 单机512 logical CPUs、生产预算384的容量表

下表假定每node的速度等于当前L1实测、各node并行、跨节点成本比`g_n=1`，作为待验证规划基准；`g_n`与并发SMT/内存降速在第2周加入。单次启动按47min保守计。

| 总O3秒数/run | host权重/node | 可并行node-slots | 单run天 | 理想日历天 | 计划日历天 |
|---:|---:|---:|---:|---:|---:|
| 60 | 5 | 76 | 11.20 | 145.89 | **182.87** |
| 60 | 3 | 128 | 11.20 | 86.63 | **113.14** |
| 60 | 1 | 384 | 11.20 | 28.88 | **45.20** |
| 20 | 5 | 76 | 3.733 | 48.63 | **60.98** |
| 20 | 3 | 128 | 3.733 | 28.88 | **37.74** |
| 20 | 1 | 384 | 3.733 | 9.63 | **15.09** |
| 10 | 5 | 76 | 1.867 | 24.32 | **30.51** |

**主路线**：20s、权重5、净加速2×，等价最后一行，正式约30.5天。**第二路线**：20s、测得权重≤3，原速约37.7天，W6末开始到W12中完成。**第三路线**：10s、权重5、原速约30.5天，需短窗统计gate通过。若维持60s/权重5/原速，工程+生产计划约 **33周**；这个数字给原规格提供明确的扩容依据。

所有配置的实际准入使用 `d(n,a,w)=0.033 + 11.2×T/60×g(n,a,w)×η_concurrency/S_net`。`S_net`为同一模型/负载下build、外围实现和日志策略的实测组合速度收益；`η`通过并发1/2/4/8/16/…运行测量；512 logical CPU的SMT增益由实测决定。定义净系数`f=g×η/S_net`，主路线要求weighted f≤0.50且慢项run≤约2天；若8节点`g8=2`、其他=1，总工作量增加 `1710/990=1.727×`，原31天主档升级到约53天，随即转10s档或增配76个node-slots。

### 3.3 可直接实现的mixed wave

以76 node-slots为保守准入：每个三臂配对block耗 `3n` slots。

* 阶段A：每wave放 **9个8节点run（3个三臂block）+3个1节点run（1个block）**，共75 slots。10 waves完成90个8节点和30个1节点。
* 阶段B：每wave放 **18个2节点run+12个1节点run**，共48 slots。5 waves完成90个2节点和剩余60个1节点；余28 slots用于尚在运行的长窗anchors或补seed。
* 最保守整wave排程：15×1.867=28天；预留~3天检查/重跑，即31天。实际使用rolling backfill可提高利用率。
* 每wave内部随机化arm启动次序，节点数优先排8节点长作业；同seed/trace三臂同批或相邻批，记录host/NUMA时段作为block变量。

若达到128 slots，采用 **15×8+6×1=126 slots** 共6 waves，完成90个8节点、36个1节点；后续用2/1节点填空。排程器按sum weights逐项准入，报告每wave实际占用。

### 3.4 内存与磁盘具体预算

先测RSS/PSS与cgroup `memory.peak`；D1登记`MemAvailable`、socket/NUMA布局、FD上限及当前9个容器资源。以下是容量阈值，单位GiB：

| 每node p95 footprint（含共享摊销/DSM实际驻留） | C=76所需应用RAM | 另留20%后的最低MemAvailable |
|---:|---:|---:|
| 2 | 152 | 190 |
| 4 | 304 | 380 |
| 8 | 608 | 760 |

多节点网络/协调器额外内存加入逐run reservation。若可用RAM=256GiB且每node=4GiB，先定C_RAM=51，再用 `T计划=(990×d/51)/.85+d`：10s原速约44.5天；通过净1.5×加速或追加至少124GiB可用RAM恢复31天档。

现有磁盘 `/`70G、`/mnt/data-xfs`198G：工作数据全部写xfs，根盘用于镜像/工具，根盘保留30G；xfs保留40G，当前可用于新增scratch约158G。litmus现有31.49GB输出保留完整收据，按已有保留策略归档，新增任务以实时free空间计。

* 76 slots、每node CoW增量上限 **1GiB**：76GiB；每node诊断ring+摘要≤64MiB：4.75GiB；共享镜像/模板/checkpoint预算20GiB；checker/build scratch20GiB；合计约121GiB，落在158G预算内。
* 每node脏增量2GiB时，上述合计约197GiB：新增至少40GiB容量，或C_disk降到56并重新计算日历。数据集更大时采用实测增量而非1GiB模板值。
* `cp --reflink=always`成功后使用CoW；不支持reflink的文件系统改用只读base+稀疏overlay，D2对比du/写放大。
* 保留每run输入manifest、事务digest、latency histogram/1s桶、stats、verdict、hash，总目标≤20MiB/run，即270runs≤5.4GiB；详细trace采用64MiB环形缓冲、触发后落盘。诊断失败独立预算10GiB并外移归档。
* perf只在pilot抽样30–120wall秒，生产保留轻量计数。每秒一次模拟桶在ROI60s下每node60条记录。

---

## 4. 性能优化清单：收益、真实性与实验

新增收益以当前 **fast+L1、约15000wall/sim** 为分母；每项提供测量区间，最终采用同一负载组合实测净收益，避免百分比重复相乘。

| 优化 | 预期/实测wall降幅 | 保真度影响与控制 | 实验及接受条件 | 人日 |
|---|---|---|---|---:|
| 现有O3/native/LTO fast | init实测11.49%；已计入基线 | fast关闭assert的行为单独验收；保留opt诊断 | 相同输入SQL/DSM结果、统计计数对照；新guest状态无语义差异 | 0.5 |
| PGO+LTO build | **新增0–20%**目标 | 仅host编译优化；训练覆盖三臂、syscall、DSM与三workload | `-fprofile-generate`训练→`-fprofile-use -fprofile-correction`，2/8节点短ROI各3seed；commit/hash一致、模拟计数精确匹配或解释线程交错差异 | 2–3 |
| L1/生产cache | P3启动实测51%；正式现有基线已带L1 | 属硬件模型变化；三臂同参数、classic/CHI身份分开 | 32/64KiB仅作pilot；交付固定32KiB或原规格，校验miss/带宽/设备时间 | 1–2 |
| Atomic init一次+datadir复用 | 每run省4578s；270run最多省343.35串行小时 | 数据库初态固定、每seed独立克隆，初始化不进入ROI | SHA/行数/redo状态/文件集合；干净shutdown模板 | 1 |
| Atomic启动→O3预热/ROI | startup目标从47min到约11–15min；总60s成本降幅约0.2% | cache/predictor必须在O3重新预热；线程/FD/timer在原进程保留 | stock switchCpus/drain API，CPU数量相同；同seed全O3对照，稳态指标±3%、p99±5% | 3–5 |
| checkpoint复用 | 目标ready恢复30–180wall秒，相对47min省94–99%；对长ROI约0.3% | P3 static waiters/socket/device事件需序列化或quiescent重建 | 首版只checkpoint无在途I/O/连接的quiescent边界；cold/warm状态各5恢复对照、timeout/FD/offset/时钟一致 | 3–5，排在同进程切换后 |
| O3只执行正式预热+ROI | 省load/DDL/建库/功能压力的O3成本，具体由阶段计时求和 | 10s预热也用O3，ROI统计reset在屏障后 | 统计ready/load/warmup/ROI/drain五段；arrival时间轴从切换后重新初始化 | 1–2 |
| 非O3 host快路径 | **新增0–25%**探索；idle收益单列 | 改P3/4 host事件/trace/分配，保持相同guest返回和模拟完成tick | 同步字节流event触发取代轮询；队列/timeout事件次序对照；单线程/并发轮询微测 | 3–4 |
| allocation压缩 | 总hotspot allocation+free9.25%；全部该热点局部2×对应约4.63%总wall降幅（1.0485×速度） | 只优化P3 buffer、日志、连接元数据；实际可优化份额由perf确认，O3 DynInst主体保留 | 复用buffer pool，容量/ownership/取消单测；perf确认该代码占比 | 1–2 |
| stats/trace摘要 | **新增0–15%**；磁盘目标降≥90% | 保留验收关键计数和digest；生产与诊断证据分开 | 详细/摘要同seed：事务/设备/fence计数一致，轻量hash一致；wall/RSS/bytes对比 | 2 |
| host 5→3→1核权重 | 容量从76→128→384 slots，分别1.68×/5.05× | 权重是admission；真实CPU争用仍计η | 每node记录process-tree p95 CPU/RSS；并发阶梯+SMT对照；总throughput提升且η≤1.15为目标 | 1–2 |
| guest context精简 | 32→24/16，目标新增0–10%host成本/RSS下降 | 线程创建容量和调度语义固定 | 峰值活线程≤contexts−4、3seed全SQL+XA；8核EAGAIN作为负向对照 | 1–2 |
| DSM generation/epoch适配 | 目标解除随历史增长的超线性项；收益由fit给出 | quiescent必须无outstanding/pending/waiter；不清除在途协议责任 | 1k/2k/4k/8k消息，比较t/m及尾部成本；生产需8k末段cost≤1k首段1.2×或计入g | 3–5 |

**净2×目标的取得途径**：host编译/摘要的组合目标1.15–1.35×，余量来自统一时间客户端消除无效活动、DSM边界控制及更低host资源权重。用一次全路径pilot测净系数，不预支任何单项收益。若净系数落在0.5–1.0，主交付进入5+5s窗口或128slot路线，工期仍按相同公式闭合。

正式O3的Fetch/CPU::tick/IEW/IQ/LSQ/DynInst算法与宽度保持冻结；兼容性通过stock切换/统计API、外围配置和应用层改动实现。

---

## 5. SQL正式设计、统计功效与窗口冻结

### 5.1 指标和12组比较

定义在D2写入metric contract并与原交付定义逐字段对齐。建议扩展效率：

`L_a(n,q)=X_a(n, n×q)/(n×X_a(1,q))`，其中X为每模拟秒成功提交的逻辑事务数，q为每node offered QPS。latency从统一sim clock的到达时刻算到最终提交响应；记录queue/service/end-to-end和p50/p95/p99。

如果已有交付中的L采用其他归一化，D2以原合同为准，重新生成公式和QPS表；本计划把L的分母、load模式和交易类别作为冻结字段，避免不同解释混入比较。

建议十二组Goal1为：MySQL四档 × {`optimized−vanilla @2n`、`optimized−vanilla @8n`、`optimized−ha-vi @8n`}，4×3=12。它是**待D2确认的比较映射**，正式contract须明确每一组的arm/node/load和ΔL方向。Goal2在四个MySQL档逐项报告L(8)及CI；Goal3使用各自冻结workload mix与容量点。

QPS区分：主扩展表采用per-node offered q保持固定（全局nq），附固定global QPS的延迟表。选择统一q依据pilot各臂可持续容量的共同区间。四档建议`{0.25,0.50,0.75,0.90}×Q_ref`；Q_ref由事先规定的参考臂容量或三臂最小容量定义，D2固定规则。并列提供容量饱和曲线，使低负载完成率与容量扩展效率都可解释。

### 5.2 pilot36和正式54的映射

* pilot36：`3 arms ×{1,2,8}nodes × MySQL四个试探负载`，先seed901；关键6单元追加902/903估seed方差。
* TPC-C/YCSB补充容量6单元：`3 arms ×2 workloads @8n`，加各workload1n参考短跑；它们登记为独立补充pilot，不改变36的定义。
* 短pilot层级：0.02s、0.1s、0.5s sim ROI，按当前成本约5min、25min、2.08h wall，再选代表项2s ROI（约8.4h）和长窗anchor。
* 长窗anchors：`3 arms ×{MySQL Q3,TPC-C,YCSB} @8n ×pilot seed901`，共9runs，30+30s；用于窗口偏差/稳态对照。该seed与正式分离。按2×净加速单run约5.6天，W5启动，9runs占72slots，一周完成；按原速安排W4启动、约11.2天完成。它是每workload一个配对诊断seed，正式统计仍来自5个正式seeds。

### 5.3 窗口长度资格

冻结10+10或5+5的依据同时满足：

1. cache miss、buffer pool hit、redo脏页、XA prepared数、DSM队列深度、TPS、p95/p99至少连续5个子窗稳定。TPS/主要计数归一化斜率≤1%/sim秒，前后半段TPS差≤3%，p99差≤5%，无持续队列累积。
2. 对同seed的5/10/30s前缀及最后稳态段，主要L差的95% CI落在±0.02或距Goal阈值margin的1/3以内，取更严格者；p99相对差CI位于±5%。用9个长窗anchor验证，补充短pilot seeds评估交错敏感性。
3. 每seed ROI至少 **10,000个成功逻辑事务**用于p99（约100个tail观测），且每个关键跨片类别≥1,000；低QPS项延长到`T≥max(10,10000/X,1000/X_cross)`秒并重新算该cell成本。若q=100TPS，尾延迟精度所需约100s；该cell登记长窗或只按已冻结的较宽尾延迟CI口径签收。
4. 自相关有效block数≥20；block长度≥2倍估计相关时间，bootstrap按seed外层、时间block内层联合重采样。若相关时间0.5s，10s ROI只有约10独立blocks，延至20s取得20blocks；如果计入burn-in后稳态更快，按实测缩短block长度。
5. 同一profile所有arms/nodes采用同一warmup/ROI选择规则；补时由样本量/稳态触发，使用预先声明上限，保留全部结果。

预热到稳态、ROI event-count和时间窗是三个独立条件。最终采用满足条件的最短统一窗口，长窗cell在调度表登记独立d_run；由生产预算约束选择增配slots或延后分析批次。

### 5.4 seeds与功效

seed为独立实验单位，时间block增强估计的条件精度；270runs中的每5seed依然是5个独立重复。配对bootstrap每次抽同一组seed索引，同时抽各seed内对应arrival时间blocks，1n分母也一起重算L；使用10,000次重采样，给95% CI、差值、原始5点和leave-one-seed-out敏感性。

用于预算的近似筛查：令配对差均值为δ、seed标准差为s_d，双侧95% CI、80% power近似需
`δ/s_d ≳ (t_.975,k−1+0.842)/sqrt(k)`。

| seeds | 粗筛所需标准化效应 δ/s_d | 用途 |
|---:|---:|---|
| 3 | 2.97 | pilot方向/方差筛查 |
| 5 | 1.62 | 主正式合同 |
| 8 | 1.13 | 预先追加seed方案 |
| 10 | 0.98 | 小效应/窄margin增强 |

以上是计划近似，D10用pilot估计的分布进行Monte Carlo功效计算（10,000次、包含12组选择和实际bootstrap流程）。例如期望ΔL=0.05且s_d=0.02，标准化效应2.5支持5seed；若s_d=0.04，效应1.25，预登记8–10seed。Goal2若真实L约0.98，5seed的CI下界到0.95要求约`s_L<0.0242`；若真实L=0.96，要求`s_L<0.00805`。ratio协方差和paired设计用pilot实测更新。

“12组均有95%下界”按交付逐组口径报告；同时输出max-t simultaneous 95%下界和Holm校正，给出全家族结论。独立近似下12个95%区间的联合覆盖约0.95^12=54%，因此联合判定采用校正后的区间；pilot的功效模拟使用同一最终口径。正式结果冻结前决定是否追加所有受影响配对blocks，保持顺序检验/alpha spending预登记。

小seed数的分辨率也进入合同：5个独立配对seed的一侧精确符号检验最小p为1/32=0.03125；8个全同向seed为1/256=0.003906，达到12项Bonferroni的0.05/12门槛。逐组95% bootstrap采用5seed主合同；若签收要求分布无关的12组联合显著性，预登记MySQL全部36单元8seed，新增108runs、396node-runs，总378runs/1386node-runs，正式资源工作量增40%，主档生产约42天或增加约40%有效slots。此项由D10功效报告和W6规格冻结明确选择。

### 5.5 SQL矩阵调整选项（按测量选择）

| 档位 | 正式规模 | 窗口 | 基线host权重5、76slots计划天 | 适用gate |
|---|---:|---:|---:|---|
| 主交付A | 54×5=270 | 10+10 | 61.0；净2×后**30.5** | 稳态/尾样本及净速度达标 |
| 主交付B | 54×5=270 | 5+5 | **30.5** | 短窗与长窗等效资格达标 |
| 原规格 | 54×5=270 | 30+30 | **182.9**；净6×后约30.5 | 原窗口规格，按容量扩展 |
| 分层研究包 | 36个MySQL单元×5 +18个TPC-C/YCSB单元×3 =234 | 10+10 | 约53.4；净2×约26.7 | 三seed只用于探索性TPC/Y结果，Goal3确认阶段补到5seed |
| 全3seed先导 | 54×3=162 | 10+10 | 约38.1；净2×约19.1 | 正式5seed批次的前3seed进度点，第4/5seed继续排入 |

节省seeds的边际收益小于缩短窗口且直接影响功效，所以主方案首先调整窗口/slots，保留5seed与54单元。270run完整30+30的安排已有明确容量公式：按每node5host权重，3台同规格host加净2×速度给228slots，可在约34天完成；单机净6×给约31天。

---

## 6. litmus正式方案

### 6.1 样本与日历

**选10k×5全覆盖**：360配置格 × seeds101/202/303/404/505，每格50k，总18M迭代。三拓扑2n1s/2n2s/8n1s和三臂保持当前冻结列表；seed101现有最终receipt计入。新增4个整批按300核相同权重顺序执行，总187.6–203.6h，**7.8–8.5天，工程预算10天**；SQL开发使用其余128host权重。

当前267个完成项全PASS是本截面事实；D1收齐360项及严格轮数/value checks，将“seed101全PASS”写入最终收据后启动新增seeds。

### 6.2 统计覆盖解释

零违规时，若迭代近似独立，单格95%单侧违规概率上界为`1−0.05^(1/N)`：

| 每格累计N | 单格95%上界 | 360格Bonferroni同时95%上界 |
|---:|---:|---:|
| 10k | 2.995×10^-4 | 8.878×10^-4 |
| 50k（10k×5） | **5.991×10^-5** | **1.776×10^-4** |
| 100k | 2.996×10^-5 | 8.881×10^-5 |
| 150k | 1.997×10^-5 | 5.921×10^-5 |

对每次独立试验p=10^-4的缺陷，50k次至少检出一次概率约99.33%；p=10^-5时约39.35%。要达到95%检出p=10^-5，每格约299,572迭代。统计上界是采样模型陈述，协议正确性由严格forbidden-outcome/值检查、责任闭合和设计不变量共同支持。

同seed循环有关联时，以schedule diversity、每seed违规计数、自相关/有效N报告覆盖；seed不会自动把全部迭代变成独立。5个seeds改善调度多样性。若需要“每格全家族上界≤10^-4”，累计约88,865独立迭代/格，选择10k×10（100k总）并额外留 **9.8–10.6天**（在5seed基础上新增5批）。

### 6.3 长跑寿命覆盖

另选 **36格×100k×1**（每拓扑12格，跨三臂均衡，覆盖最长历史/热点/屏障/同地址竞争），作为长代际/内存增长专项，预计等于一个完整10k批的迭代工作，300核约 **2.0–2.2天**；用6项100k pilot校正超线性后再冻结时间。选择依据在跑前登记，以历史成本和协议路径为准。

这样全矩阵18M + longevity3.6M = **21.6M迭代**；新增工作总计约10–11天，计划12天。原100k×5全360格对应180M，为10k×5的10倍，按当前速度总约98–106天/300核；将长期规模与本轮交付窗口分开登记，获得明确的覆盖/时间折中。

沿用冻结harness、严格verifier及证据保留策略；每run必须完成精确迭代数、forbidden outcomes=0、expected事件数匹配、责任计数闭合。定量coverage不能由“tick仍增长”替代。

---

## 7. 下一步两周：命令、产物、判据

### 7.1 执行约定

以下`R`为当前本地或远端仓库绝对路径，`E`为该机xfs上的新证据目录。先在host用`ls`确认父目录，目录创建/运行在Docker内。远端命令通过已配置ssh host别名执行同一Docker命令；D1把实际hostname/image ID/挂载点写入资源manifest。表中标为**新增CLI**的命令是本周实现的接口合同，按列出的交付日创建脚本后执行。

```sh
R="$PWD"
# 远端在对应clone根执行；local可将E设为/tmp/opencode/p3-delivery
E=/mnt/data-xfs/cgc/phase3-delivery-20261106
docker run --rm --user 0:0 -v "$R:$R" -v /mnt/data-xfs:/mnt/data-xfs \
  -w "$R" ubcc-dev:ubuntu20.04 bash -lc \
  'lscpu; free -b; df -B1 / /mnt/data-xfs; ulimit -n'
docker stats --no-stream
```

容器内`free`与cgroup上限一起记录。监控器新增采集 `/sys/fs/cgroup/.../cpu.stat`、`memory.current/peak`、`io.stat`和process-tree CPU，支持cgroup v1/v2。每次停止先`ps -eo pid,args`，仅终止本run收据中的确切PID，随后复核。

### 7.2 D1–D14执行表

| 时间/负责人 | 命令与具体任务 | 测量数字/接受判据 | 预期产物 |
|---|---|---|---|
| D1 A | 上述资源快照；现有 `python3 scripts/phase3_o3_results.py` | 5条现有PASS可重算；R/W镜像hash、MemAvailable/NUMA/free/cgroup基线 | `resources.json`、`baseline.json` |
| D1 B | 冻结L/12比较/QPS合同、Tigon artifact SHA/API；核对MySQL XA语法 | 54单元和12比较逐项列出；artifact原生可构建 | `metric-contract.json`、`tigon-source.json` |
| D1–2 A | litmus已有wrapper的`--dry-run`后封账，新增seeds开始 | 360唯一item/seed、三拓扑；seed101最终267→360；精确10k | 5seed计划清单、seed101 receipts |
| D2 A | 现有 `phase3_o3_diagnose.py --tag d2-o3 --cores 32 --caches --wall 7200 --sql-repeats 50`，Atomic对照 | SQL hash一致；启动/SQL分别计时；p95 RSS、dirty bytes、fds、contexts peak | 每node footprint与startup表 |
| D2–4 A | **新增CLI** `phase4_clock_probe.py --nodes 1,2,8 --arms all --sim-ms 20 --seed 901` | 同一arrival trace；模拟延迟随标定网络/flush变化；时间因果正确，结果一致 | `clock-cost.csv`，g1/g2/g8第一版 |
| D3–4 B | **新增CLI** `phase4_dsm_cost.py --messages 1000,2000,4000,8000 --nodes 2,8 --seed 901` | t/msg、event/msg、历史长度、责任计数；末段/首段≤1.2或fit明确 | `dsm-growth.json`，epoch适配任务 |
| D3–5 A | **新增CLI** `phase35_switch_probe.py --from atomic --to o3 --contexts 32 --seeds 901,902,903 --roi-ms 20` | clone/FD/timers/所有结果正确；与全O3稳态性能差≤3%/p99≤5% | switch gate、startup降幅 |
| D4–6 B | **新增CLI** `phase5_xa_probe.py --nodes 1,2,8 --transactions 1000 --cross-frac 0,0.1,0.5,1 --native` | commit/abort/XID闭合、最终值oracle、重试一次生效 | 原生事务路径PASS；gem5每档16txn smoke |
| D4–7 A | **新增CLI** `phase35_build_ab.py --variants fast,pgo --train-seed 901 --eval-seeds 902,903 --roi-ms 100` | 相同输出/时序服务合同；host成本新增降幅；编译预算≤1天wall | SHA/profile/速度A/B |
| D5–8 B | **新增CLI** `phase6_tigon_probe.py --backend native --workloads tpcc,ycsb --seed 901`，再`--backend gem5 --nodes 2 --transactions 16` | 原算法oracle与DSM版输出一致，跨home访问与原子序正确 | 可构建Tigon-HWDSM首条路径 |
| D6–9 A | **新增CLI** `phase4_capacity.py --nodes 1,2,8 --concurrency 1,2,4,8,16 --roi-ms 100 --budget-cores 128` | 每批g/η/RSS/IO/FD；free低于reserve时自动停admit；测host weight5/3/1的资格 | `capacity-fit.json`，C_CPU/RAM/disk |
| D8–10 双方 | **新增CLI** `phase7_pilot.py --matrix pilot36 --seeds 901 --warmup-ms 20 --roi-ms 100 --budget-cores 128` | 36cell正确性、成功TPS、QPS队列趋势、device/DSM counters；额外TPC/Y短pilot | pilot成本/响应曲线 |
| D10–12 A | **新增CLI** `phase7_power.py --pilot pilot36.json --bootstrap 10000 --comparisons metric-contract.json` | s_d、tau、N_eff、达到Goal margin的功效；生成5/8/10seed候选 | `power-plan.json` |
| D10–14 B | **新增CLI** `phase7_steady.py --seeds 901,902,903 --roi-seconds 0.1,0.5,2 --profiles sql-q3,tpcc,ycsb` | TPS/queue趋势、分位数/相关性、同批速率稳定；2s项按8.4h baseline准入 | warmup/ROI初筛表 |
| D14 双方 | **新增CLI** `phase8_plan.py --matrix formal54 --seeds 101,202,303,404,505 --budget-cores 384 --capacity capacity-fit.json --days 35` | 解出10+10/5+5/扩容三档的slots、RAM、disk与日历；总预算匹配 | 第一版可执行270run排程；W6最终冻结 |

现有诊断命令的Docker封装：

```sh
docker run --rm --user 0:0 -v "$R:$R" -v /tmp/opencode:/tmp/opencode \
  -w "$R" ubcc-dev:ubuntu20.04 \
  python3 scripts/phase3_o3_diagnose.py --tag d2-o3-unique \
  --cores 32 --caches --wall 7200 --sql-repeats 50
```

新增CLI一律采用相同封装，先写命令manifest，再spawn运行；`--roi-ms`仅为新CLI接口，现有P3 runner按已有参数执行。

litmus新增seed示例（**沿用现有脚本**；核对与当前seed101配置清单相等后使用）：

```sh
docker run --rm --user 0:0 --cpus 300 \
  -v "$R:$R" -v /mnt/data-xfs:/mnt/data-xfs -w "$R" \
  ubcc-dev:ubuntu20.04 python3 scripts/run_litmus_pilot.py \
  --output /mnt/data-xfs/cgc/phase3-delivery-20261106/litmus-s202 \
  --tc-group 256-259 --variants all --domain all --rounds 10000 \
  --seed 202 --topos 2n1s,2n2s,8n1s --arms vanilla,optimized,ha-vi \
  --cores 300 --deadline-sec 86400 --checker-jobs 1 --disk-reserve-gb 40 \
  --dry-run
```

dry-run审计360个item及来源hash后，以新output去掉`--dry-run`执行；deadline取`max(86400,1.5×seed101同拓扑p99 wall)`，若发生预算超时按实际进度补测并保留首次记录。seed303/404/505依次同法，使用既有300核调度器，避免四个独立300核预算叠加。

### 7.3 两周预算与当场决策

* 两周工程预算20人日；上述表优先完成时钟/SQL/XA/容量闭环，PGO和checkpoint按3.5人日上限轮转。
* 短pilot总量按36×0.12sim秒≈4.32sim秒计；完整36格每种node count12格，node-seconds=`12×(1+2+8)×0.12=15.84`，约66.4node-hours；36次启动另约28.3run-hours，按132个node实例计约103.8node-hours。因此首轮pilot约170.2node-hours（未含g/并发折损）；Atomic启动复用可压缩启动部分。正式同步后实测g进入预算。
* D14得到`w_host、m95、dirty95、η、g8、S、tau、s_d`八个数字。将`C`和每cell d代入第3节公式，输出唯一主档及备份档：**76slots+净2×→10+10；128slots+原速→10+10；76slots+原速→5+5；60s合同→228slots+净2×或76slots+净6×**。
* W6长窗/统计gate为最终窗口资格；采样不足的低QPS cell延时单列。超过35天生产预算的增量换算为额外slots和存储，按合同选择扩容或延长批次结束日。

---

## 8. 交付包与完成判据

交付包含：P4三臂manifest；P5 MySQL分片/XA/DSM正确性收据；P6 Tigon source/ABI与TPC-C/YCSB收据；P7 pilot36/QPS冻结；P8全部54单元×5seed的paired索引、事务digest、模拟时间stats、latency histogram、bootstrap原始与联合CI；litmus10k×5收据及长跑专项；代码patch、Docker image ID和完整SHA链。

**主计划的确定动作是：本周完成统一模拟时钟和容量测量，两周确定资源档，六周冻结应用/矩阵，随后以约31天正式批次完成12周交付。** 工程选择通过可测阈值驱动：保留五个独立seeds和54单元，把窗口、host slots、每node footprint与净速度作为主要预算调节量；性能结论逐项使用实际CI和阈值出具。全部构建与实验Docker-only，工作树保留可审计变更，交付过程不执行commit。
