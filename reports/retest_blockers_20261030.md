# 日志/证据阻塞修复及 609 项重测结果

## 结论

四类指定阻塞已修改并完成单元测试、一次 gem5 构建及远端预检。最终预检 6/6 PASS；609 项完整计划结束，结果为 **64 PASS / 23 FAIL / 6 TIMEOUT / 516 BLOCKED**。FAIL 按原脚本口径包含 17 项 ERROR；原始记录为 6 FAIL、17 ERROR。

完整门禁未通过。`LOG_RECORD_TOO_LONG` 为 0；TC260 仍有业务停滞、总期限超时和资源保护终止。不能把 TC256–260/263 UpgradeReq 活性判为全通过。

无 Git commit/push。所有编译、测试、仿真均在 `ubcc-dev:ubuntu20.04` 中执行。

## 修改文件

- `scripts/bounded_logs.py`：4 MiB 实用上限；固定空间累积；超限记录提供有界片段、原始字节数、SHA256、截断标志及字节定位；保留 `pieces()` 无损读取。优化 fatal 扫描，避免在普通长行上反复执行昂贵正则。
- `gem5/src/mem/ruby/protocol/chi/ep/EPBackend.cc`、`EPBackend.hh`：保留完整 SNAPSHOT 证据并分块；所有块带不可变 fence 身份、cut/domain/kind/accessClass、计数和时钟证明。TC262 SUMMARY 统一输出实际独立地址存储完成计数；补全最终接纳身份关联的 REJECT/RETRY、逐行深度、轮次及地址归一化。
- `gem5/src/mem/ruby/protocol/chi/ep/EPSNFController.cc`：将真实 wire-data 事件与 CPU DATA 返回区分，防止同一身份重复 DATA。
- `tests/e2e/fence_evidence.py`：验证分块顺序、计数、描述符及成员，按完整 fence 身份无损重组。
- `tests/e2e/memory_order_verify.py`：重组 SNAPSHOT；区分发布证明到达与实际 DATA/有序 COMPLETE；验证 TC263 每阶段、每轮三个真实执行角色的返回值及映射。
- `scripts/patch_combo_audit.py`：使用有界读取及相同的分块重组器。
- `tests/e2e/protocol_watchdog.py`：增量有界读取；长行不再直接转 FAIL；重组并验证 SNAPSHOT，缺块保持失败关闭。
- `tests/e2e/workloads/e2e_memory_order_common.h`：TC262 实际轮次标记；TC263 发出实际执行角色、地址旋转和读回值，无伪造跨进程 tick 或 reads-from ID。
- `tests/e2e/verify.py`：只收集各 TC 验证器真正使用的证据标签，保留全部必需证据，不再把数千万条无关调试行装入内存。
- `scripts/run_upgrade_orphan_retest.py`：新增六项原计划预检选择，完整计划仍为 609 项。
- `tests/e2e/test_protocol_watchdog.py`、`test_retest_evidence.py`：覆盖长行、无换行累积、有界摘要哈希、分块缺失/重复/成员修改、真实计数、发布证明乱序与数据反序、relay 正反例、证据筛选。

## 构建与单元测试

- Docker 镜像 ID：`sha256:d16aec7a25204218bf21103e6daaf0032db62e37e5fe1c504df66b236ee46ea6`。
- gem5 只执行一次 `scons -C gem5 /workspace/build/ARM/gem5.opt -j16`，成功退出。
- 构建 UTC：2026-10-30 13:45:42 至 14:04:20，18 分 38 秒。
- gem5 SHA256：`0d2379b6a6234cd9c8f56f5662d6cf1049aa65f0e52ba60f0e96707882cfc37e`。
- 最终单元测试：118 tests，全部通过。
- 构建日志：`logs/retest-blockers-gem5-build-20261030.log`。
- 单测日志：`logs/retest-blockers-unit-20261030.log`。
- TC262/263 的 2n1s、8n1s、2n2s ELF 均在 Docker 重新编译；其余原有 ELF 沿用，完整运行前后哈希冻结。

## 预检

最终有效预检目录：远端 `logs/preflight2`。

| 原计划 item_id | 结果 |
|---|---|
| `short-tc256-relaxed-split-ISH-ordinary-2n1s-optimized-s101` | PASS |
| `short-tc256-dmb-osh-split-ISH-ordinary-8n1s-vanilla-s101` | PASS |
| `short-tc262-queue-capacity-split-ISH-ordinary-2n1s-optimized-s101` | PASS |
| `short-tc263-acquire-rmw-relay-split-ISH-ordinary-2n1s-optimized-s101` | PASS |
| `regression-regression-2n1s-tc241-optimized-llsc-s101-t1` | PASS |
| `regression-regression-2n1s-tc249-optimized-llsc-token-s101-t1` | PASS |

均为原计划 1000 轮。watchdog、工作负载哈希、启动契约和最终验证器均 PASS。最终哈希复核 PASS。封存后的总墙钟 **1014.887 秒（16 分 55 秒）**；此前 966 秒是最后一项返回时的中间值，不是封存总时长。

预检原始/无损压缩日志经分块审计，最大物理行 **3233 字节**、最大 **93 成员/块**；全部分块重组成功。审计：`logs/preflight2/snapshot-chunk-audit.json`。

第一次预检保留于 `logs/preflight`：TC262 首先暴露了 APPLY/ACK 顺序误判，原失败记录未改写；TC263 旧验证器汇集 25,561,992 行，在完成仿真后终止该验证进程。按 `ps -eo pid,args` 枚举后仅终止容器内 PID 29623，随后枚举确认其消失；后续再次枚举后终止仍做旧日志后处理的 PID 9，容器退出 137。未使用模式杀进程命令。新的代码和第二轮完整预检独立封存。

## 完整重测

- 远端仓库：`/mnt/data-xfs/cgc/cc-ep-remote/retest-blockers-20261030T1350Z`。
- 输出：该目录下 `logs/full-retest`；guest 输出在 `build/runs`，均保留。
- UTC：2026-10-30 **14:59:36.499 至 18:12:02.880**。
- 墙钟：**11546.335 秒（3 小时 12 分 26 秒）**。
- 构建开始至完整重测结束：4 小时 26 分 20 秒，不包含更早的代码分析时间。
- 参数：384 槽位上限，76 jobs，680 GiB RAM 配额；实测峰值 384 槽、39 jobs、592 GiB 调度配额；watchdog 5 秒采样/120 秒停滞期限。
- 609/609 结果封存；容器退出 1；调度末态 used_slots=0、pending=0；源码/二进制最终哈希复核 PASS。
- 64 PASS = TC259 46 项 + 原 48 回归中的 18 项。
- 516 BLOCKED = 原计划 HA 短测不在范围 186 项 + 未实现 TC254 生命周期 48 项 + 新触发磁盘 admission 暂停 282 项。
- 17 ERROR = 磁盘保护 15 项 + 精确 PID 终止后存活检查异常 2 项；汇总计入 FAIL。
- `LOG_RECORD_TOO_LONG` 结果数：0。

### 29 项失败/超时精确集合

下面表中 TC260 完整身份格式为 `short-tc260-{variant}-split-ISH-ordinary-{topo}-{arm}-s101`；TC261 格式为 `short-tc261-store-order-split-ISH-ordinary-{topo}-{arm}-s101`。无省略的 item_id、原始 reason、log_base 在 `logs/full-retest/failing-items.tsv` 和 `failing-items.json`。

原因：**D** = `ERROR_RESOURCE_DISK`（单项 16 GiB 或剩余空间 40 GiB 保护）；**W** = `frozen wall deadline exceeded`；**L** = `FAIL_LIVENESS_STALL`（120 秒无新业务返回/轮次）；**O** = `transaction terminal arrived after fixed stage deadline`；**K** = 精确 PID 终止存活检查异常。

| TC | variant | topo | arm | 原始状态 | 原因 |
|---|---|---|---|---|---|
| 261 | store-order | 8n1s | vanilla | FAIL | O；node4、generation18、seq233539、StoreVisible |
| 261 | store-order | 8n1s | optimized | FAIL | O；node5、generation18、seq237546、StoreVisible |
| 260 | dmb-ish | 2n2s | vanilla | FAIL | L |
| 260 | dmb-ish | 2n2s | optimized | FAIL | L |
| 260 | dsb-ish | 2n2s | vanilla | FAIL | L |
| 260 | dmb-sy | 8n1s | optimized | FAIL | O；invalidate 阶段 round343、node0、generation4047、seq4、InvalidateAck |
| 260 | dmb-ish | 8n1s | vanilla | TIMEOUT | W |
| 260 | dmb-osh | 8n1s | optimized | TIMEOUT | W |
| 260 | dsb-sy | 8n1s | optimized | TIMEOUT | W |
| 260 | dsb-sy | 8n1s | vanilla | TIMEOUT | W |
| 260 | dsb-osh | 8n1s | vanilla | TIMEOUT | W |
| 260 | dmb-ish | 2n1s | vanilla | TIMEOUT | W；watchdog 已 PASS，但整个执行/后处理超总期限 |
| 260 | dmb-ish | 2n1s | optimized | ERROR | K，PID 1704721 |
| 260 | dmb-ish | 8n1s | optimized | ERROR | K，PID 301172 |
| 260 | dmb-osh | 8n1s | vanilla | ERROR | D；17,187,382,208 字节 > 17,179,869,184 字节单项上限 |
| 260 | dsb-osh | 8n1s | optimized | ERROR | D；17,184,119,200 字节 > 单项上限 |
| 260 | dsb-osh | 2n1s | vanilla | ERROR | D；17,191,262,104 字节 > 单项上限 |
| 260 | dsb-sy | 2n2s | vanilla | ERROR | D；剩余 42,551,005,184 字节 < 42,949,672,960 字节保留线 |
| 260 | dmb-osh | 2n2s | vanilla | ERROR | D；剩余空间保留线 |
| 260 | dsb-osh | 2n2s | optimized | ERROR | D；剩余空间保留线 |
| 260 | dsb-ish | 8n1s | vanilla | ERROR | D；剩余空间保留线 |
| 260 | dmb-sy | 8n1s | vanilla | ERROR | D；剩余空间保留线 |
| 260 | dsb-sy | 2n2s | optimized | ERROR | D；剩余空间保留线 |
| 260 | dsb-ish | 8n1s | optimized | ERROR | D；剩余空间保留线 |
| 260 | dsb-osh | 2n1s | optimized | ERROR | D；剩余空间保留线 |
| 260 | dmb-sy | 2n2s | optimized | ERROR | D；剩余空间保留线 |
| 260 | dmb-sy | 2n2s | vanilla | ERROR | D；剩余空间保留线 |
| 260 | dmb-osh | 2n2s | optimized | ERROR | D；剩余空间保留线 |
| 260 | dsb-osh | 2n2s | vanilla | ERROR | D；剩余空间保留线 |

### UpgradeReq 活性覆盖结论

- TC259：UBCC 60 项中 46 PASS、14 被磁盘保护阻断；不是全覆盖通过。
- TC260：UBCC 36 项中 27 已运行，4 FAIL、17 ERROR、6 TIMEOUT；另 9 BLOCKED。没有完整 PASS 项。
- TC256/257/258/263：完整计划中的 UBCC 项均在磁盘保护后未获准启动；不能把预检结果当成完整矩阵 PASS。
- TC256 两项和 TC263 acquire-rmw-relay 2n1s optimized 的最终预检 PASS；TC262 queue-capacity 的最终预检 PASS。TC262 data-reorder、ack-loss 完整矩阵未执行，不声称通过。

## 收据位置

远端保存原始日志、无损压缩日志及逐项结果；本地 `logs/retest-blockers-20261030T1350Z/` 保存汇总、完整 manifest、结果、build/source 哈希、预检收据和失败集合副本。`blocked-items.json` 保存全部 516 项身份和原因。失败的原始记录没有改写为 PASS。
