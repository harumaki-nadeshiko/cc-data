# P6 a06 未覆盖矩阵 + P5 clean Prepare 进度跟踪

只读进度跟踪报告。跟踪员仅执行远端 SSH 只读查询、本地 Docker 只读查询与文件读取；不构建、不仿真、不 kill、不修改配置。

- 远端 P6 根目录：`/mnt/data-xfs/cgc/cc-ep-remote/p6-ru-fix-20261113/p6-a06-matrix-20261123/jobs/`（9 jobs，容器前缀 `p6-a06m-*`）
- 本地 P5 容器：`p5-se-20261109`，输出 `/mnt/data2/cgc/cc-ep/build/mysql_dsm/o3full2`
- 说明：P6 TPC-C 未启动属正常（a06 输入仅 `bench_ycsb.elf`），不计为遗漏/失败。

---

## Poll #1 — 2026-11-23 17:11–17:13 CST (09:11–09:13 UTC)

### P6 总体

状态：全部 9 个容器 **Up**，**仍在运行**，尚无任何 `result.json`（未终态）。

| label | 容器状态 | 各节点 commits (最新) | phase (最新) | result | 疑似停滞 |
|---|---|---|---|---|---|
| a06m-2n1s-64on    | Up | n0=35, n1=42 | run_begin | none | 否 |
| a06m-2n1s-128off  | Up | n0=45, n1=52 | run_begin | none | 否 |
| a06m-2n1s-128on   | Up | n0=47, n1=53 | run_begin | none | 否 |
| a06m-2n2s-32off   | Up | n0=13, n1=12 | run_begin | none | 否 |
| a06m-2n2s-32on    | Up | n0=10, n1=11 | run_begin | none | 否 |
| a06m-4n1s-32off   | Up | n0=32(run_end), n1=24, n2=26, n3=19 | n0=run_end, 其余 run_begin | none | 否 |
| a06m-4n1s-32on    | Up | n0=26, n1=29, n2=29, n3=29 | run_begin | none | 否 |
| a06m-8n1s-32off   | Up | n0=18,n1=11,n2=10,n3=8,n4=9,n5=17,n6=18,n7=16 | run_begin | none | 否 |
| a06m-8n1s-32on    | Up | n0=11,n1=13,n2=18,n3=14,n4=18,n5=15,n6=13,n7=17 | run_begin | none | 否 |

gem5 tick 基线（live.json，各 job 首个/代表节点，均持续增长，last_wall 为实时）：
- 2n1s-64on: n0 tick=69.60e9 / n1 tick=69.60e9
- 2n1s-128off: n0 tick=82.90e9 / n1 tick=82.90e9
- 2n1s-128on: n0 tick=82.70e9 / n1 tick=82.70e9
- 2n2s-32off: n0 tick=85.50e9 / n1 tick=85.50e9
- 2n2s-32on: n0 tick=84.60e9 / n1 tick=84.60e9
- 4n1s-32off: n0..n3 tick≈60.90e9
- 4n1s-32on: n0..n3 tick≈60.90e9
- 8n1s-32off: n0..n7 tick≈35.20e9
- 8n1s-32on: n0..n7 tick≈38.30e9

注：a06m-4n1s-32off node0 已达 `run_end`（commits=32），其余节点仍在 run_begin，等待该 job 汇聚；未见异常。

### P6 资源（远端 10.129.163.38）

- `free -g` available = **842 GB** / total 944 GB
- PSI memory: some avg10=0.00 avg60=0.00 avg300=0.00；full avg10=0.00 avg60=0.00 avg300=0.00
- 各容器内存占用（docker stats）：2n1s-64on 5.0G, 2n1s-128off 6.5G, 2n1s-128on 7.3G, 2n2s-32off 4.2G, 2n2s-32on 5.3G, 4n1s-32off 12.0G, 4n1s-32on 8.7G, 8n1s-32off 10.0G, 8n1s-32on 11.0G

### P5 clean Prepare

状态：**仍在运行**（prepare 未完成）。

- 容器 `p5-se-20261109` Up 12 days；本次 run 进程 elapse ≈ 2h25m（`run_chi.py` / 2×gem5 / 2×UBIO / networksim 均在）。
- `node0/p5.log`：`P5-CHI BEGIN node=0 recovery=0 ...`（仅此一行）
- `node1/p5.log`：`P5-CHI BEGIN node=1 recovery=0 ...`（仅此一行）
- 未见 `SQL READY` / `COMPLETE` / `DRAIN pending=0`
- `result.json`：**not present**
- `o3full2.launcher.log`：0 字节（暂无输出）
- stats.txt 持续增长更新（node0/node1 均 >1GB），resources.jsonl 末样本活跃（gem51 CPU 活跃、ubio/network rss 稳定）。判定：**正常运行中**。
- 注意：容器内部时钟/资源 wall 计数与宿主存在偏移（容器 wall≈12.3h，宿主实耗≈2h25m），仅作为相对进度参考。

### 异常 / 证据

- 无 OOMKilled、无 Exited、无停滞。
- 证据：P6 live.json 全部 last_wall 接近当前时刻；P5 stats.txt 持续 mtime 更新。

### 结论

P6 全部 9 job **仍在运行**；P5 prepare **仍在运行**。尚未出现任何 PASS/FAIL 结论。

---

## Poll #2 — 2026-11-24 05:47 CST (终态)

坐席时钟存在跳变（sleep 15min 后墙上时钟前移约 12.5h），以实际观测为准。本次两批均已到达终态。

### P6 总体：全部 9 个 job 已结束（Exited (0)），全部有 result.json，全部 PASS

| label | 容器状态 | commits (各节点) | result | wall_seconds | drain | 结论 |
|---|---|---|---|---|---|---|
| a06m-2n1s-64on   | Exited(0) | n0=64, n1=64 | passed=true | 13808.6  | global_drained=true | PASS |
| a06m-2n1s-128off | Exited(0) | n0=128, n1=128 | passed=true | 21159.0 | global_drained=true | PASS |
| a06m-2n1s-128on  | Exited(0) | n0=128, n1=128 | passed=true | 21546.8 | global_drained=true | PASS |
| a06m-2n2s-32off  | Exited(0) | n0=32, n1=32 | passed=true | 18721.0 | global_drained=true | PASS |
| a06m-2n2s-32on   | Exited(0) | n0=32, n1=32 | passed=true | 18796.3 | global_drained=true | PASS |
| a06m-4n1s-32off  | Exited(0) | n0..n3 = 32,32,32,32 | passed=true | 11215.1 | global_drained=true | PASS |
| a06m-4n1s-32on   | Exited(0) | n0..n3 = 32,32,32,32 | passed=true | 10371.5 | global_drained=true | PASS |
| a06m-8n1s-32off  | Exited(0) | n0..n7 全 = 32 | passed=true | 20622.1 | global_drained=true | PASS |
| a06m-8n1s-32on   | Exited(0) | n0..n7 全 = 32 | passed=true | 20112.5 | global_drained=true | PASS |

- 所有 job 的 gem5 退出码 0；ubio 退出码 0；network 在清理阶段为 null（正常，最终退出 0，见容器 Exited(0)）。
- 所有 `result.json` 中 `checks` 各节点均 true（exit_zero / exact_values / no_guest_error / no_fatal / order_drained / global_drained / drain_once / fsync / wal_nonempty / queue_empty / ring_credit_drained 等）。
- commits 与配置期望一致（64on→64，128on/off→128，其余 32*→32 每节点）。无 OOM、无停滞、无异常。
- TPC-C 未启动属预期（a06 仅 bench_ycsb.elf），不计失败。

### P6 资源（终态后，远端）

- `free -g` available = **915 GB** / total 944 GB（已释放）
- PSI memory: some/full avg10/60/300 全 0.00

### P5 clean Prepare：已完成（result.json 出现）

- 容器 `p5-se-20261109` Up（容器仍在，但 run 已结束）
- p5.log：
  - node0：`P5-CHI BEGIN` → `P5-CHI SQL READY` → `P5-CHI WINDOW` → `P5-CHI COMPLETE`
  - node1：`P5-CHI BEGIN` → `P5-CHI SQL READY` → `P5-CHI COMPLETE`
- `build/mysql_dsm/o3full2/result.json`：**已出现**
  - `passed = true`
  - `stage_passed = true`
  - `mode = prepare`, `nodes = 2`, `profile = ubcc`
  - `wall_seconds = 44473.8`（≈12.35h，符合预期 13h 级）
  - `exits`: network=-9（清理期 SIGKILL，正常）, ubio0=0, ubio1=0, gem50=0, gem51=0
  - `mysql_architecture_passed = false`，`acceptance_scope = "SQL/XA prepare stage only"`（该字段不属于本 prepare 阶段验收范围，非异常）
  - 终态 UBCC-STATE：node0/node1 均 outstanding=0 tombstones=0 resident_waiters=0 pending_requesters=0；NODE-STATE final=1 pending=0
- launcher.log 尾部即 result.json 内容，无 error 字段。
- 无异常。

### 最终结论

- **P6 a06 未覆盖矩阵：9/9 PASS**（全部 result.json passed=true、global_drained=true、exits 全 0）。
- **P5 clean Prepare：PASS**（stage_passed=true，SQL READY + COMPLETE，DRAIN pending=0，exits 正常）。
- 两批均已终态，无 STALL / OOM / FAIL。跟踪收口。
