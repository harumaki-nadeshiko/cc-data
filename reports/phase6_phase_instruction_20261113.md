# P6 phase / instruction campaign（2026-11-13）

## 状态与范围

本轮仅对 P6 guest 生命周期增加观察标记，使用冻结的
`build/tigon/stability-study/gem5-validate.fast`：
`25ceda152e41e2f167760e090c2d8be6da35bc9ce367f35487a02be1bf1efaff`。
保留 runner 默认 SHA 门禁，矩阵不传 `--gem5` 绕过它。无协议、transition、O3、
Phase1/2/MySQL 修改，无 commit，无正式 ROI/QPS 或 5-seed。

远端：`cgc@10.129.163.38`，工作区
`/mnt/data-xfs/cgc/cc-ep-remote/p6-markers-20261113`。
每格独立 workspace/container，43200s wall timeout、512MiB/run、32MiB/子进程文件、
2GiB reserve；输入 hardlink 共享，输出不共享。所有执行在 Docker
`ubcc-dev:ubuntu20.04` 内。

## 标记及统计口径

- `init_end`：private DB initialize 完成；之前是 loader/libc/private DB 初始化。
- `load_end`：Coordinator 已构造并完成 DSM/transport 设置，即将创建 worker。
- `run_begin`：唯一 worker 观察到原 START 状态；没有修改原同步或调度语义。
- 保留 `P6 TXN node=N worker=0 committed=K`，新增 simulated monotonic `ns`。
- `run_end`：Coordinator 收到成功提交配额，即将执行原停止/清理。
- `exit`：Coordinator.start 返回、guest main 即将退出；析构/进程退出另列。
- `guest_exit/drain_begin/drain_end`：Python 配置记录真实退出及原 m5.drain 边界。

标准 AArch64 `m5_work_begin` 让冻结 simulator 返回 Python；立即读取累计统计后继续，
不 reset stats、不插入 fence、不改变 transition/O3。标记的 printf/flush/m5op
及 host snapshot 有可见开销，因此 wall/sim/inst 不是无扰动性能 ROI。
guest `ns`来自模拟的CLOCK_MONOTONIC，含SE clock固定偏移；sim tick以Python快照为准，
只比较guest ns差值，不能把其绝对值直接换成m5.curTick。

`phase_stats.jsonl`：每节点全 CPU 的 `totalInsts()`、每 CPU 指令、sim tick、host wall、
snapshot host 开销、现有 CHI req/rsp/snp/dat In/Out queue enqueue 计数与 syscall 数。
按统计 ID 去重，防止同一 Process 挂在多 CPU 下重复计数。
CHI 是多跳队列入队数，**不是唯一 CHI 事务数或 DSM load/store 数**。

`phase_summary.json` 给出相邻 marker 增量，包括每次成功提交之间的节点总指令/事件。
它包含 helper threads、重试及对其他节点的服务，不能归因成单个事务的独占指令成本。
P3 device completion 按 simulated completion tick 归入区间，记录 write bytes 和
fsync/fdatasync；最终 WAL 大小另见 result/文件。
UBIO 仅统计现有 timestamped emitted-log records，100,000,000 tick 分桶，
区间只计完整桶并声明边界误差，可能受原日志采样影响，不能叫精确请求数。

`--time_to_warmup=0`，无独立 warmup；run_begin→run_end 是功能执行窗，不称正式 ROI。

## PC 分类及缺口

启用固定二进制已有的 `P3_OBSERVE`，每 1,000,000,000 sim ticks 采样线程
PC/status/current-inst-count，**不是全量 Exec trace**。`classify_pc.py` 用 ELF
addr2line 分类 Tigon/DB、DSM adapter code、pthread/futex/wait code、libc/other。
status=suspended 单列为原因未证明；last syscall 不当作“当前仍在 syscall”。
只报告 sample count / sampled occupancy，不报告 committed-instruction 类别百分比。
DSM 目标地址、触发 coherence 的具体 load/store/atomic/fence、inline 混合代码归因、
精确 syscall wait 时间仍缺；不得把 PC 符号类别当这些地址/因果类别。

## 预验证

1n1s 1tx 冒烟 `sim-1n1s-1794516389238059117` PASS，275.4s，marker 顺序及
每事务快照/计数/退出/drain 通过。该样本在 syscall 去重改进前，保留为机制验证，
不混入新矩阵的指令/事件比较。正式基线先启动 32tx 2n1s。

标记 ELF SHA：`4bfa44e8b3e635b7ff6451cccc3c1960d0f95e28f52baea9146bcc7384314b0c`。
使用 tiny YCSB、16 keys/partition、cross=100、1 worker/node、原 token metadata/RMW。
guest 为静态 ELF，无额外 MySQL/rootfs 依赖。

## 矩阵（实时结果由远端收据更新）

|label|拓扑|tx/node|cpuset|状态|
|---|---|---:|---|---|
|baseline-2n1s-32tx|2n1s|32|0–15|已先启动，待完整基线收据|
|2n1s-64tx|2n1s|64|16–31|RUNNING，已并行启动|
|2n1s-128tx|2n1s|128|32–47|RUNNING，已并行启动|
|4n1s-32tx|4n1s|32|48–71|RUNNING，已并行启动|
|8n1s-32tx|8n1s|32|72–103|RUNNING，已并行启动|
|2n2s-32tx|2n2s|32|104–127|RUNNING，已并行启动|

每格 `campaign/<label>/launch.json` 记录 controller PID、runner PID、命令与 affinity；
sim 目录 `launches.jsonl` 记录所有 gem5/UBIO/networksim 精确 PID。
`completion.json/result.json/phase_summary.json` 是完整成功/失败依据；tick 增长不算进展。

### 已启动记录

|label|container ID 前缀|host container PID|run ID|
|---|---|---:|---|
|baseline-2n1s-32tx|ca443043a340|2739598|sim-2n1s-1794516884526212421|
|2n1s-64tx|1e6300aad3ab|2741537|sim-2n1s-1794516966285036848|
|2n1s-128tx|43621fa69167|2742264|sim-2n1s-1794516966688280357|
|4n1s-32tx|701a95d6d5ac|2742491|sim-4n1s-1794516967036357085|
|8n1s-32tx|bcfd7f3c66ba|2742610|sim-8n1s-1794516967385765020|
|2n2s-32tx|b9ff1ed18a20|2742748|sim-2n2s-1794516967725603452|

所有容器controller PID=1、runner PID=7（各自PID namespace）；host container PID
与每个child的namespace PID不可混用。每run `launches.jsonl`保留精确child PID。
对已启动runner PID7也显式设置32MiB RLIMIT_FSIZE，覆盖runner自身写的device/PC/统计sidecar；
simulator/UBIO/network子进程由原runner设置同一32MiB限额。

阶段采集额外限制：每阶段P3 `write_bytes`包括stdout等文件写，**不等于该阶段WAL字节**；
WAL最终大小可核查，精确阶段WAL文件归因仍缺。现有周期PC observer在首次syscall后才采样，
loader早期窗口没有PC样本。

实时审计命令（只读收据，不发起/停止仿真）：

```sh
python3 /mnt/data-xfs/cgc/cc-ep-remote/p6-markers-20261113/marker_report.py \
 /mnt/data-xfs/cgc/cc-ep-remote/p6-markers-20261113
```

输出`campaign_summary.json`与`campaign_results.md`含结果表、各节点phase分解、逐事务增量。
进程仍RUNNING时只写最近marker的partial totals；不得把它们当最终sim/inst或PASS。

首次取得所有格真实事务标记时的快照（后续远端文件持续更新）：

|拓扑|tx/node|wall s|最近marker sim ticks|最近marker合计inst|已观察commits|退出/drain|
|---|---:|---:|---:|---:|---:|---|
|2n1s 基线|32|793.7|7,851,477,500|27,218,647|5|RUNNING，未判PASS|
|2n1s|64|711.6|6,963,169,500|23,733,003|4|RUNNING，未判PASS|
|2n1s|128|711.2|7,701,211,500|27,207,015|6|RUNNING，未判PASS|
|4n1s|32|711.0|6,249,055,500|31,574,350|4|RUNNING，未判PASS|
|8n1s|32|710.7|5,403,723,500|47,810,206|5|RUNNING，未判PASS|
|2n2s|32|710.2|8,471,843,000|16,104,683|1|RUNNING，未判PASS|

这些partial inst来自不同节点各自最近marker，不是同一全局tick的原子快照。
基线node0的init为1,707,046 inst；load为235,232 inst；worker启动为145,263 inst。
这些数值用于确认phase拆分已工作；完整基线尚未结束，其他格只算独立探索，不能依赖它验收。

已启动只读Docker watcher `p6-markers-watch-v2`（0.25 CPU，每300s），完成后写
`all-complete.json`，并持续更新远端
`reports/phase6_phase_instruction_20261113.md`。主对话返回不影响仿真。

验证：Docker中`test_marker_analysis.py`的4项检查（缺失事务、错序phase、指令回退、
设备边界归属）通过，新增Python脚本语法检查通过。全仓库`git diff --check`报已有的
`docs/design/cc_ep_deliverable3_performance_api.md`末尾空行；该文件非本任务修改。

本轮marker模式会在原drain计时起点之后读取统计快照，因此现有`drain.json.wall_seconds`
含marker snapshot的host开销，不可当纯DrainManager wall；sim drain_ticks仍以真实tick差计算。
`observation_wall_seconds`逐快照单列，可识别采集开销，但不能把相减结果宣传成无扰动性能。
`exit`行的commits来自请求配额，仅作标签；实际完成数以连续`P6 TXN`序列及`run_end`
Coordinator累计数核对。fast保留NDEBUG语义，不能把本轮通过称为SLICC debug断言覆盖。

## 1M 外推

当前尚无 32/64/128tx 标记矩阵的完整结果，**不能认定 1M 线性外推成立**。
后续先在相同2n1s拓扑拆分固定 init/load/exit/drain 与 run 窗口，比较32/64/128的
边际 wall/sim/inst 和 per-tx分布；其他拓扑只作拓扑差异，不混入同一条线性拟合。
即使短区间接近线性，1M也只能是有条件估计，不是已验证运行或 QPS。
