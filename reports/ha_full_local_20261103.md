# HA full 本地修复进展（2026-11-03）

## 结论

TC261 的 1000 轮原合同已 PASS；TC254 生命周期的代码/ABI/矩阵已恢复，`context` 变体在 2n1s/8n1s 的真实控制下 PASS，但 `drain`、`migration`、`pending-ll` 仍未闭环。**HA full 仍未全绿，24 个生命周期项默认仍保持 BLOCKED；没有用 `llsc-pair` 冒充。**

## TC261：唯一 FAIL 的修复与复测

失败配置：`short-tc261-store-order-split-ISH-ordinary-8n1s-ha-vi-s101`。

根因是同一 line 上的环形等待：Home active 事务等待 InvalidateAck/RecallResp；目标节点的 HA permission 请求排在 Home 同地址队列；该节点的 L1 TBE 在 `BUSY_BLKD` 等授权，EP 的本地 CleanUnique/Recall 又被这个 Busy TBE 挡住。最终证据里 Home7 向 node0 发 RecallReq，而 node0 同一 line 上已有未授权 WRITE_ENTER。

本次落地两处修复：

1. `gem5/src/mem/ruby/system/Sequencer.cc`：HA write grant 后，`prepareHAWritePublication` 每次轮询都重新检查；不再因为 `state.granted` 直接返回 2。修掉了“授权后跳过本地发布 barrier”的漏洞。
2. `modules/hamodule/HAController.cc`：读请求的唯一 owner 如果已经在同一地址的等待队列中，不再向它发 FetchOwner，而是走 Home memory。HA 写在 grant 前持久化，未授权的后继请求不会持有更新数据；这直接切断了“召回一个正在等 Home 授权的节点”的环。

复测（Docker `ubcc-dev:ubuntu20.04`，1000 轮，8n1s，seed 101）：

- `logs/ha-tc261-1000-20261102/`：**1 PASS，0 FAIL，252.37 秒**，流式 checker 与 5s/120s watchdog 均通过。
- 该结果取代了 `reports/ha_full_local_20261102.md` 中第三轮 `FAIL_LIVENESS_STALL` 的状态。

## TC254 生命周期：已实现与未闭环

已恢复并接入：

- `gem5/src/cpu/base.{hh,cc}`、`BaseCPU.py`：真实 suspend/activate/drain-closed、pending-LL release、同模型迁移入口。
- `gem5/src/arch/arm/linux/se_workload.cc`：TC254 下 syscall 438 的 op1–op13 路由到真实生命周期；其他 TC 保留 op6/7/8。
- `tests/e2e/workloads/e2e_memory_order_common.h`：恢复 `ocontrolled_pair`、context/drain/pending-ll/migration 的 LL→控制→SC 合同。
- `tests/e2e/test_e2e.py`：恢复 context/migration/drain/pending-ll 的宿主控制循环、`phase1DrainClosed`、resume→唯一 activate。
- `tests/e2e/run_multi.sh`、`scripts/run_phase1_wrapup_matrix.py`：TC254 恢复 `monitor-lifecycle` 与 72 配置（HA 24 项）。
- `gem5/src/cpu/o3/{cpu,bac,fetch}.cc`：暂停/恢复真实 fetch/BAC 状态；halt 线程的 BAC/Fetch Idle、IEW dispatchStatus 清理，修复 idle O3 cold drain 的阻塞。
- `scripts/run_ha_full.py`：新增 `--enable-lifecycle`、`--only-item`、`--smoke-rounds`，默认仍为 181+24 BLOCKED。

10 轮工程 smoke 结果（非正式 1000 轮）：

| 配置 | 结果 |
|---|---|
| `context-legacy-2n1s` | PASS（`logs/ha-lifecycle-smoke-20261102-1/`，101.32s） |
| `context-token-2n1s` | PASS（`logs/ha-lifecycle-targeted-20261102-short-tc254-context-token-2n1s-ha-vi-s101/`，101.59s） |
| `context-token-8n1s` | PASS（`logs/ha-lifecycle-sample-20261102/` 内） |
| `drain-legacy-2n1s` | FAIL，`FAIL_LIVENESS_STALL` |
| `drain-legacy-8n1s` | FAIL，`FAIL_LIVENESS_STALL`；round0/1 完成，round1 后 A/B 不再进入下一轮 barrier |
| `pending-ll-legacy-2n1s` | FAIL，`FAIL_OBSERVATION: unverified TC254 completed rounds lack full lifecycle evidence` |
| `migration-legacy-2n1s` | FAIL，`RUNNING`（迁移目的上下文未继续） |

### 未闭环原因

- **drain**：单进程 `m5.drain()` 只排空本地 gem5；外部 barrier/ubio 仍按自己的 generation 等待。8n1s 的 round1 之后，节点 0 的 A/B 在下一轮 barrier 前不再产生新控制事件；需要在 `run_multi.sh`/协调器中实现全参与者（所有节点 + 外部 Home/EP/barrier）的两阶段 drain 收据，不能只靠单进程 `m5.drain()`。
- **pending-ll**：真实迟到 LL 已能返回，但 watchdog 仍报轮次缺少完整 lifecycle evidence；需要把 ISSUE→PENDING→CLEAR→LATE_LL_RETURN 的安装/不安装证据接到 `check_monitor` 的逐轮事务，而不是只看 guest 完成行。
- **migration**：`phase1MigrateContext` 已能搬运上下文，但目的 CPU 的 resume/activate 后没有继续发起下一轮；需要按 `phase1ContextMigrated` 的目的 Sequencer 重新绑定 order 流，并显式确认目的上下文进入 `Active`。

## 构建与单测

本地 Docker 完整构建 `build/m1/epoch.json` 为 **PASS**；Python 门禁全部 PASS（含 `test_ha_full`、`test_memory_order_verify`、`test_phase1_wrapup_matrix`、`test_pristine_o3`、`test_se_atomic_matrix`、`test_protocol_watchdog`）。未执行 git commit/push。

## 下一步

1. 先修 drain 的分布式收据：每个 gem5 节点、ubio/Home、barrier 参与者完成 quiesce 后统一 `DRAIN_END`，再 resume/activate。
2. pending-LL 把迟到响应与 `check_monitor` 的逐轮证据闭合。
3. migration 目的 Sequencer 重新绑定 order 流，并验证目的 CPU 的下一轮 LL。
4. 以上 4 variant × 2 monitor × 3 topo 的 10 轮门禁全绿后，再跑 24×1000，最后才把 `run_ha_full.py` 默认从 181+24 切到 205 可执行。
