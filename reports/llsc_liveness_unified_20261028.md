# LL/SC 统一活性修复与定向验收

## 结果

最终产物定向门禁 **26/26 PASS**。不运行 150 项矩阵，不运行 100k 正式长程，不做 Git commit/push。全部编译、链接、Python 测试、参考测试和 gem5 仿真均在 `ubcc-dev:ubuntu20.04` 中执行。

最终证据：

- `logs/llsc_unified_verified_gate/evidence_summary.json`：原始 Home COMMIT、成功 SC、每 monitor 完成、普通取消原因和 guest 终态汇总。
- `logs/llsc_unified_verified_gate/merged_results.json`：26 个最终用例结果。
- `logs/llsc_unified_verified_gate/SHA256SUMS`：冻结二进制身份。
- 每项独立保存 `watchdog_tc*.json`、`watchdog_tc*.log`、launch manifest、所有节点的原始 Home/CPU/guest 日志及 PeerExit/NetworkExit 验证。

## 根因与改动

1. 原实现把 LL、失败 SC 及普通请求重发均当作整行冲突，消耗本方 token 后又撤销所有 reservation，产生持续提交但 SC 无成功的活锁。现在 LL/失败 SC 不撤销他人 token；原子写在 evaluate 一次确定 `didWrite` 后进入独立 revoke barrier，普通可写权限在身份/合法性处理后、授权前建立 barrier。
2. Home 采用公共 `AtomicLiveness` 逐行 ticket FIFO，LL 提交后释放真实数据事务槽，独立保留保护 turn。精确匹配 token、tokenEpoch、stream 和 MonitorId 的 SC 使用 continuation credit，不排在后继 LL 后面。重试不重置 ticket、等待年龄或 lease。
3. token credit 在受理 LL 时预占，tokenEpoch 固定；到期只移除精确 token，不再 expiredLines→整行 revoke。独立 release 控制不占 atomic reqId stream，处理 CLREX、monitor 替换、无关数据访问、context 变化、drain 和 O3 squash；迟到 token-only revoke 不再调用全行失效去误取消下一次 LL。
4. InProgress/Busy 只能在当前 attempt 首次有效响应时增大原 deadline，不能缩短指数退避，也不能通过重复响应无限延期；backoff 饱和。失败 SC 的下一 LL 退避具有独立唤醒事件，避免 BufferFull 后再无 retry 回调。
5. HA parity 使用同一策略。门禁额外发现 HA 在 HN 目录丢失后外部回调直接释放 L1 Busy CacheEntry，破坏本地 LoadHit 终态。现在阻止同线新需求，等待本地事务退出 Busy 后释放，再回 ACK；真实读 recall 同时清除该行独占 monitor。
6. 扩展 UBCC/HA 的原子 active/waiters/replay/token/turn/credit/revoke/progress 计数和每 monitor 事件；CPU 独立输出 pending atomic/release。日志区分 `controller=ubcc/ha/cpu`。
7. 独立 watchdog 固定 5 秒采样；ROI 中 120 秒没有逻辑调用返回/round 完成即 `FAIL_LIVENESS_STALL`，LL/失败 SC/RETRY/REPLAY/tick 不延寿。另检查 pending invocation、固定 K 服务界、ticket 越过、保护期外部 revoke、正常到期和冻结总墙钟上限；失败先落盘状态与事件环，由 runner 仅停止本项记录的进程。

## 最终 SHA256

```text
81ecf01c21fb5c7555e657d18bc94506fdf5c839e35aa50f0ffcdac8fa4aa66f  build/ARM/gem5.opt
ae5bcffac6c1ecd7f18111755c494ac8449facaca6829e4d0e3ce977b3adcb14  build/bin/ubio
1ad3c660d3e9c60d890143b4e537d52946d1c50bfc9863c618bc2e01abbde750  build/bin/networksim
```

## 8n1s、200 轮

| 用例 | 臂 | 轮数 | 原始 Home 成功 SC | 结果 | watchdog |
|---|---|---:|---:|---|---|
| TC241 LL/SC | Vanilla | 每线程 200，8/8 参与者 | 402 | PASS | PASS_WATCHDOG |
| TC241 LL/SC | Optimized | 每线程 200，8/8 参与者 | 402 | PASS | PASS_WATCHDOG |
| TC241 LL/SC | HA | 每线程 200，8/8 参与者 | 402 | PASS | PASS_WATCHDOG |
| TC250 冲突写 | Optimized、legacy monitor | 200 独占对 | 0（预期冲突失败） | PASS，200 条真实失效因果链 | PASS_WATCHDOG |

TC241 的 402 次成功包含每轮赢家、每轮 reset 以及边界同值写；不是要求全部竞争线程每轮都成功写。其余竞争者 compare mismatch 正常返回。公平加一由无内部 barrier 的 TC242 单独验收。

## 连续两次 1k 短门禁

以下每一行均按先第一项完成、再执行第二项的顺序运行；每项均为完整 1,000 轮，不拆短重启。

| 拓扑 / 用例 / 臂 | 第一次 | 第二次 | 每次关键证据 | watchdog |
|---|---|---|---|---|
| 8n1s TC241 Optimized LL/SC | PASS | PASS | 8/8 线程各 1k 返回，2,002 次成功 SC | 两次 PASS_WATCHDOG |
| 8n1s TC242 HA LL/SC | PASS | PASS | 各线程 1,000 次热点成功 SC；最终值 8,000；总成功 SC 8,004（含边界检查）；0 revoke | 两次 PASS_WATCHDOG |
| 2n1s TC241 HA LL/SC | PASS | PASS | 2/2 线程各 1k 返回，2,002 次成功 SC | 两次 PASS_WATCHDOG |
| 2n1s TC242 Optimized LL/SC | PASS | PASS | tickets 0..1,999 无洞无重复；2,004 次成功 SC（含边界） | 两次 PASS_WATCHDOG |
| 2n1s TC250 Optimized legacy | PASS | PASS | 每次 1,000 次真实冲突失败，数据错误 0 | 两次 PASS_WATCHDOG |
| 8n1s TC251 HA legacy | PASS | PASS | 每次 1,000 次 LL<真实 recall<失败 SC，8/8 节点完整，数据错误 0 | 两次 PASS_WATCHDOG |
| 2n1s TC252 Optimized legacy | PASS | PASS | 每次 1,000 次真实 eviction 因果失败 | 两次 PASS_WATCHDOG |

所有 token 模式热点运行均无 write/permission/expiry 外部撤销；TC241 的 revoke 全部为持有者 compare mismatch/显式结束取消，不是竞争者 LL 撤销。TC242 所有 8 个 monitor 均有 1,000 次热点成功记录，无单线程饥饿。

## 2n1s 回归

| 用例 | 臂 | 轮数 | 结果与 watchdog |
|---|---|---:|---|
| TC249 | Optimized、HA | 各 1,000 | PASS，成功数各 1,000；PASS_WATCHDOG |
| TC253 | Optimized、HA | 各 1,000 | PASS，成功数各 1,000；PASS_WATCHDOG |
| TC241/242 | 上述 LL/SC 代表臂 | 两次各 1,000 | PASS，见短门禁 |
| TC246 | Optimized、HA，LSE 入口 | 各 1,000 | PASS；各 17,000 次真实提交，宽度/偏移/guard/目录状态/非法 wire probes 校验通过；PASS_WATCHDOG |
| TC2 flag-off | Optimized、HA | 固定单场景，不是 1k 循环 | PASS；原子 watchdog 不适用，runner 总 deadline 生效 |

## 参考与负例

- `atomic_rmw_reference_test`、wire ABI test、`atomic_liveness_reference_test` 和 `ha_controller_reference_test` 通过。
- 公共策略参考覆盖 8/32 monitor FIFO、稳定 ticket、满 replay 窗口 continuation、逐 token 到期、不同 generation 拒绝、单次 claim。
- Python：原子 checker 12 项、watchdog 5 项、独占 checker 6 项、矩阵调度器 19 项全部通过。
- 负例拒绝 LL/失败 SC/重复回包延寿、全局有成功但固定线程永远重试、年轻 ticket 越过、旧 monitor/token 成功 SC、重放重新签 token、非 owner 撤销保护 token。

## 构建与历史失败如实记账

没有实现“一遍构建成功”：初始统一构建在 M9SelfTest 旧 wire 长度断言失败；随后进行 gem5 续建，并在运行期修复迟到 token revoke、失败 SC retry 唤醒、ARM 本地拒绝 STXR 的观测、HA Busy CacheEntry 释放及读 recall monitor 问题，各自有增量构建日志。最终上述 26 项全部使用 `81ec...66f` / `ae5b...cb14` / `1ad3...e750` 三个冻结产物，结束后再次校验哈希一致。

最终批次最初四个 Optimized 回归项在 ROI 前因 Unix socket 路径超长启动失败；改用短 `/dev/shm/llsc-<hash>` 私有 IPC 路径后只重跑这四项，结果合并在 `merged_results.json`，原始失败仍在历史 `results.json`。历史 HA TC251 断言和 watchdog FAIL 均保留，不冒充最终 PASS。

## 本次改动文件

以下仅列本任务实际编辑的文件，不包含工作区原有文档和既有未提交实现：

- `protocol/CoherenceMessage.hh`：MonitorId、v2 原子 wire、精确 release 控制契约。
- `protocol/AtomicRmw.hh`：拒绝旧原子描述符版本。
- `protocol/AtomicReplay.hh`：continuation 预占、inflight/done 统计与原水位保持。
- `protocol/AtomicReservation.hh`：预占 token credit、精确消费/取消/到期、固定 tokenEpoch。
- `protocol/AtomicLiveness.hh`：UBCC/HA 共用逐行 FIFO 和独立 LL 保护轮次。
- `modules/ubiomodule/UBCCController.hh`：保护策略、release、写前撤销阶段及统计声明。
- `modules/ubiomodule/UBCCController.cc`：公平准入/continuation/精确 revoke/普通授权屏障与状态输出。
- `modules/hamodule/HAController.hh`：共同策略接口、预算与观测状态。
- `modules/hamodule/HAController.cc`：HA FIFO/turn/continuation/精确取消到期及写前撤销。
- `modules/ubiomodule/ubio_main.cc`：release 路由及 HA 精确 token 控制消息。
- `gem5/src/mem/ruby/protocol/chi/ep/CoherenceMessage.hh`：公共 wire 的逐字节镜像。
- `gem5/src/mem/ruby/protocol/chi/ep/UBAdapter.hh`：attempt 与可靠 release 状态。
- `gem5/src/mem/ruby/protocol/chi/ep/UBAdapter.cc`：退避不缩短/不重复延期、可靠控制和 CPU 状态。
- `gem5/src/mem/ruby/protocol/chi/ep/EPBackend.hh`：release 与 HA 同线失效 drain 接口。
- `gem5/src/mem/ruby/protocol/chi/ep/EPBackend.cc`：精确 monitor 路由、真实 recall 清 monitor、Busy CacheEntry 安全释放。
- `gem5/src/mem/ruby/protocol/chi/ep/M9SelfTest.cc`：v2 wire ABI 断言。
- `gem5/src/mem/ruby/system/Sequencer.hh`：MonitorId/LL 身份、release 与 retry 唤醒声明。
- `gem5/src/mem/ruby/system/Sequencer.cc`：CLREX/无关请求/context/drain 取消、防迟到复活和失败独占证据。
- `gem5/src/arch/arm/isa.cc`：架构 monitor 清除与本地拒绝 STXR 的共同 hook。
- `gem5/src/cpu/o3/lsq_unit.cc`：squash 在途 LL 时取消 Home reservation。
- `tools/coherence_message_abi_test.cc`：公共契约布局验证。
- `tools/atomic_rmw_reference_test.cc`：版本负例与 token 基本语义。
- `tools/atomic_liveness_reference_test.cc`：新增 8/32 monitor FIFO/credit/expiry 定向参考。
- `tools/ha_controller_reference_test.cc`：HA LL→SC FIFO、重放不续租和成功交棒历史。
- `scripts/build_m1.sh`：集成构建目标、完整预编译 workload 与新参考测试。
- `scripts/compile_workload.sh`：M1 优化编译，受约束 LL→SC 不插入编译器栈访问。
- `tests/e2e/workloads/e2e_tc250_llsc_remote_write.c`：运行时轮数及业务轮次证据。
- `tests/e2e/workloads/e2e_se_llsc.h`：无干扰独占业务轮次证据。
- `tests/e2e/workloads/e2e_se_interference.h`：干扰独占业务轮次证据。
- `tests/e2e/atomic_verify.py`：token/turn/ticket 重放与近线性因果索引。
- `tests/e2e/test_atomic_verify.py`：公平/身份/重放负例。
- `tests/e2e/protocol_watchdog.py`：独立墙钟业务/义务 watchdog 和失败状态包。
- `tests/e2e/test_protocol_watchdog.py`：无效进展、重复事件和单线程饥饿负例。
- `tests/e2e/run_multi.sh`：Docker 约束、watchdog 生命周期、预算 manifest 与私有进程停止。
- `tests/e2e/m1_matrix.py`：矩阵启用业务 watchdog。
- `tests/e2e/llsc_unified_gate.py`：26 项资源受限、两次连续 1k 定向批次。
- `tests/e2e/llsc_finish_gate.py`：仅重跑 ROI 前启动失败项。
- `tests/e2e/llsc_gate_report.py`：按原始一致性与 per-monitor 证据汇总，不使用 tick 判活。
- `reports/llsc_liveness_unified_20261028.md`：实现、产物和验收记录。

## 验收边界

最终定向项没有仍失败的用例。本次不声称完成未执行的 32 线程 E2E、2n2s、新 fault 注入全历史及 100k 正式矩阵；8/32 FIFO/credit 的纯策略参考与实际 8n1s 1k 热点是不同级别的证据。主 agent 继续执行完整矩阵和长程验收。
