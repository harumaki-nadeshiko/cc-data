# Phase-1 远端 wrap-up 实测结果（2026-10-30）

## 结论

**未全绿。没有完成正式 100k litmus。** 已尝试全部可执行 UBCC 短项 324 个及原回归中的 UBCC 32 个；正式 100k 因前置失败全部 BLOCKED，不冒充已运行。

- 远端：`cgc@10.129.163.38`。
- 远端工作副本：`/mnt/data-xfs/cgc/cc-ep-remote/remaining-fixes-20261030`。远端不存在 `/mnt/data2/cgc/cc-ep`；使用已取得 195/195 的远端原工作副本，未覆盖其源码或二进制。
- 输出：`/mnt/data-xfs/cgc/cc-ep-remote/remaining-fixes-20261030/logs/ubcc-phase1-wrapup-20261030T0315Z/`。
- 本地汇总副本：`logs/ubcc-phase1-wrapup-20261030T0315Z/`。
- 实际测试墙钟：**19,242.469 秒，5 小时 20 分 42.469 秒**，含中断、压缩、继续及最终封存；不含此前环境检查和此后的报告排版。
- 所有可执行测试、单测、汇总审计均在远端 Docker `ubcc-dev:ubuntu20.04` 内；没有构建新二进制。
- 未执行 Git commit、amend、push。

## 数字

| 阶段 | 总数 | PASS | FAIL | TIMEOUT | BLOCKED |
|---|---:|---:|---:|---:|---:|
| Stage A，计划 558 短项 | 558 | 0 | 172 | 152 | 234 |
| Stage B，正式五种子 100k litmus | 1800 | 0 | 0 | 0 | 1800 |
| Stage B，原 48 回归 | 48 | 16 | 2 | 14 | 16 |
| Stage B 合计 | 1848 | 16 | 2 | 14 | 1816 |
| 本次请求清单合计 | 2406 | 16 | 174 | 166 | 2050 |

无 PENDING。实际启动 356 项，没有重复尝试或覆盖失败。Vanilla/Optimized 各 178；每项 `EP_HA_PROFILE=ubcc`。拓扑：2n1s 130、8n1s 114、2n2s 112。短项与回归均 1000 轮。

本次请求不是计划的全部正式非-litmus 990 项，未将其加入本次 2406 项范围。正式 litmus 的目标为计划三臂 1800 runs/180M；其中 UBCC 两臂 1200 runs/120M。实际正式启动数及正式已验证迭代数均为 0。短项留下 26,683 个 litmus 结果迭代，不计为正式成绩。

### 558 与当前代码的差异

计划 558 项为三臂（HA、UBCC Vanilla、UBCC Optimized）；用户本次指定 UBCC-only。因此 Stage A 的 186 个 HA 项、正式 600 个 HA 项、回归 16 个 HA 项均保留为 BLOCKED，未擅自切换为 HA。

现有 `run_phase1_wrapup_matrix.py` 实际只生成 504 配置，TC254 只有 `llsc-pair`，共 18 项。计划要求的 `context/migration/drain/pending-ll × legacy/token × 三拓扑 × 三臂` 72 项不在当前实现中；`test_e2e.py` 只接受 `llsc-pair`，workload 明确无 LL/SC 间的 suspension/migration/drain。故计划 TC254 的 UBCC 48 项 BLOCKED，HA 24 项已包含在 HA 阻塞数中。没有用普通 LL/SC 成功代替生命周期覆盖。

## 失败集与原因

完整精确 item_id、判定、原因、watchdog 拒绝项、日志路径及正式项 `blocked_by`：

- `failing-set.json`
- `failing-set.tsv`
- `精确失败清单.md`
- `exact-failure-groups.json`

全部短项的 seed 均为 101。下表含 HA 和 TC254 的显式阻塞，合计 558：

| TC | PASS | FAIL | TIMEOUT | BLOCKED |
|---|---:|---:|---:|---:|
| 254 | 0 | 0 | 0 | 72 |
| 256 MP | 0 | 54 | 6 | 30 |
| 257 SB | 0 | 4 | 56 | 30 |
| 258 LB | 0 | 51 | 9 | 30 |
| 259 IRIW | 0 | 25 | 35 | 30 |
| 260 fence completion | 0 | 30 | 6 | 18 |
| 261 store order | 0 | 0 | 6 | 3 |
| 262 queue/backpressure | 0 | 0 | 18 | 9 |
| 263 cumulative relay | 0 | 4 | 8 | 6 |
| 264 fence scope | 0 | 4 | 8 | 6 |

实际未通过的 340 次尝试按原因互斥分组：

1. **150 FAIL：120 秒没有新有效逻辑完成。** MP 54、SB 4、LB 51、IRIW 25、TC260 12、TC263 4。watchdog 为 `FAIL_LIVENESS_STALL`，不以 tick/RETRY/REPLAY/LL/失败 SC 续期。例如 `short-tc260-dmb-ish-split-ISH-ordinary-2n2s-vanilla-s101` 只完成 publication 0、1 轮，随后 EP `pending_fences=1`，Home 普通请求/权限责任仍未闭合。TC263 的 4 项均为 `acquire-rmw-relay`、2n1s/8n1s、Vanilla/Optimized。
2. **166 TIMEOUT：启动前冻结的墙钟期限超限。** 152 短项、14 回归。包含停止收据已写但执行器汇总未返回的 8 项；没有延长活动任务期限或改为 PASS。
3. **8 FAIL：watchdog `FAIL_TOTAL_DEADLINE`。** TC260，2n2s，`dmb-osh/dmb-sy/dsb-osh/dsb-sy × vanilla/optimized`。原 watchdog 状态是 FAIL，未改写为 TIMEOUT。
4. **16 FAIL：执行器资源中断，缺完整 PASS 收据。** TC260 10 项、TC264 4 项、回归 TC246 2 项。原执行器 `failure_metadata()` 全量读取多 GB stderr 导致主进程 RSS 超过 130 GiB；输出将远端数据盘余量降至 142 GiB，停止原容器避免占满。原尝试保留，不自动重跑覆盖。TC246 optimized 2n2s llsc 虽有 `PASS_WATCHDOG`，没有完整 runner/checker/退出 PASS 收据，仍未计通过。

### 原 48 回归精确未通过集合

下列均包含 Vanilla 和 Optimized，seed=101、threads=1、rounds=1000；精确 id 见 TSV：

- **FAIL 2：** TC246，2n2s，llsc，执行器资源中断，无完整 PASS 收据。
- **TIMEOUT 8：** TC241/242 × 2n1s/8n1s × 两臂，entry=llsc。固定期限内未闭合；快照分别保存 pending request/result ACK/token/turn 等责任。
- **TIMEOUT 4：** TC250/251 × 2n1s × 两臂，entry=lse、legacy。TC250 有 pending grant/request 及 Home outstanding/tombstone；TC251 有 pending Clear 或 Home outstanding/tombstone。
- **TIMEOUT 2：** TC255 × 8n1s × 两臂，entry=lse、legacy。Clear/outstanding/tombstone 尚未闭合。
- **BLOCKED 16：** 原回归全部 ha-vi 项，原因是用户要求 UBCC-only。

**正式 1200 个 UBCC litmus 项因短门禁/原回归未全过而 BLOCKED；另 600 个 HA 正式项因本次范围 BLOCKED。未启动任何 100k 仿真。**

## 执行和证据完整性

- 槽权重 2n1s=5、8n1s=17、2n2s=7；上限 384，实测峰值 384；继续阶段峰值 56 并发、估算 RAM 准入峰值 624 GiB。
- watchdog 5 秒采样、120 秒无有效业务完成失败；普通外层责任和端点排空保持原 checker，不改白名单、不减轮数。
- 前置 Python gate：protocol watchdog、memory-order checker、matrix、SE-primitives checker、SE-atomic matrix 全部通过；各日志保留。
- 原容器及继续容器均已停止，无残留仿真。继续容器最后仅剩执行器在处理巨量 TC264 原始日志；4 个 TC264 已在固定 deadline 按精确 PID 停止，依据停止收据补记 TIMEOUT。
- 已完成日志在判定后无损 gzip，逐字节解压 SHA256 校验后才回收未压缩副本，1491 个归档收据。活动日志不截断，旧 195/195 目录不改动。
- 每项 `matrix_item.json`、原始 `result.json`、中断补充收据、停止前后进程列表、watchdog、guest 输出、汇总与原始阶段快照均保留。中断、继续、最终封存文件彼此分开。
- 最终审计 `final-audit.json` PASS：唯一配置/尝试身份、全部状态、UBCC 环境、轮数、源码/模型/产物哈希、原 195 历史哈希均检查通过。该审计 PASS 不是测试 PASS。

冻结 gem5 SHA256：

`711a37594b3011cee571c9eea757391684cd80b4c1cbb223e4a5f04b35dd4b87`

冻结 ubio SHA256：

`255ca767f1711812082c1c9068574d6145d5010a72bad7a28e8ab31230b87c36`

**最终判定：UBCC Phase-1 wrap-up（558 短门禁 + 正式 100k litmus）未全绿。**
