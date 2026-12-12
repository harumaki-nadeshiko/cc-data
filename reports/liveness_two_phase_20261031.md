# 两阶段修复与 36 项重测

## 结论

本次不是验收通过：Phase A **11 PASS / 3 FAIL / 0 TIMEOUT / 22 ERROR**；Phase B **26 PASS / 0 FAIL / 2 TIMEOUT / 8 ERROR**。

- TC260-2n2s 的三个历史目标越过了原 publication round=255 停点，分别到达 552、551、549 后命中证据配额。**三项都不是 PASS**。
- TC261-8n1s 两个 arm 均完成 round=999、最终值 1000、errors=0，但日志尾部核验超过观测阶段 120 秒预算。**两项均 TIMEOUT/OBSERVATION_TIMEOUT，不是 PASS**。
- 全部 72 项都有 supervisor 终态收据，`remaining_pids=[]`；没有 cleanup survivor。
- 没有执行 609 项完整重跑；历史目录和历史结果未改写。没有 git commit/push。
- 编译、单测、仿真、审计脚本均在 Docker `ubcc-dev:ubuntu20.04` 内运行。

## 修改文件

### Phase A

- `tests/e2e/protocol_watchdog.py`：已完成事务移除摄取墙钟年龄检查，保持同源模拟 tick 检查；live clock 排除 scan/drain；每文件字节预算轮询；水位和 lagBytes；判时限前再扫尾；完整压缩 footer 检查。
- `gem5/src/mem/ruby/protocol/chi/ep/EPBackend.cc/.hh`：高频 ORDER-ACCESS/ORDER-OBLIGATION/OUTER-ORDER/OUTER-CHILD 进入无损 gzip 证据流；保留身份和全部字段；诊断副本默认关闭；队列压力诊断按 2 的幂汇总；证据配额命中显式 fatal `FAIL_LOG_BUDGET`。
- `tests/e2e/memory_order_verify.py`：一次消费输入，SQLite 磁盘事件库和有界缓存，不保留全部原始文本和全部字典双份；ACCESS/child/cut 索引按需查阅。
- `scripts/bounded_logs.py`、`tests/e2e/verify.py`、`tests/e2e/run_multi.sh`：流式压缩证据读取和 verifier 接线。
- `scripts/run_supervisor.py`：每 run 独立 Linux subreaper，精确 `(pid,starttime)` 身份，分阶段 TERM/KILL，收养和 wait 后代，持久化信号/退出/回收收据；原始 failure 先于 cleanup 写入。
- `scripts/run_phase1_wrapup_matrix.py`：独立 simulation/observation/checker 预算和分类，保留 watchdog 原状态；576 MiB 运行日志预算；cleanup_error 不覆盖 primary failure。
- `scripts/run_liveness_sample.py`：独立 36 项选择，不改原 609 项计划。
- `tests/e2e/test_protocol_watchdog.py`、`test_liveness_loggrowth.py`：摄取延迟、真实 tick 超期、公平读取、半压缩流、单次生成器、预算、孙进程回收和旁路进程隔离。

### Phase B

- `UBAdapter.cc/.hh`：accepted=0 对称删除 `_fenceWireIds`、`_fenceRetries`，调用 failure completion，输出 REJECTED 并明确 fatal；保留 4096 上限；InvalidateAck 保留原始 order stamp。
- `protocol/OuterOrder.hh`：使用 Stamp 原有 6 字节 reserved 编码注入 epoch，wire sizeof 不变。
- `modules/ubiomodule/ubio_main.cc`：session/cpu/context/generation/epoch/测量地址匹配；round/epoch 进入 retired key；重复 ARM 和 fresh reqId 同轮幂等；下一轮须前轮 close；仅显式 RETURN 后 close 回收；保持 256 上限；REJECTED/EXPIRED 明确打印未武装。
- `EPBackend.cc/.hh`：publication 在实际测量访问本地 completion 上延迟，finished/control 地址不消费；下游 stamp 绑定 epoch；fence RETURN 后发 close；真实注入身份和 delay 可观测。
- `memory_order_verify.py`、`protocol_watchdog.py`、`verify.py`：REJECTED/EXPIRED 失败关闭，要求真实目标注入证据。
- `scripts/protocol_log_sink.py`、`run_multi.sh`：对其余诊断作无损分帧压缩，原始小文件只保留启动/错误/PeerExit 定位；读者使用完整压缩证据。
- `test_order_injection.py`：实际 Home 实现片段编译执行，覆盖拒绝重复、fresh reqId、epoch/cpu/控制字匹配、未关闭不得进入下一轮、close 回收、unarmed 失败；adapter 清理先于回调的静态断言。

## 构建、单测和运行参数

镜像 ID：`sha256:d16aec7a25204218bf21103e6daaf0032db62e37e5fe1c504df66b236ee46ea6`。

| 阶段 | 一次构建 | SHA256 |
|---|---|---|
| A | gem5，`scons -C gem5 /workspace/build/ARM/gem5.opt -j16` | `2e82d5ecb9ad65109e9029f0b621faafda1c03e689d7404d133f2cdc29ca6a60` |
| B | gem5，同命令一次 | `35971cebbd731c9dc37b03d607c1dc9df43b22b32ef64722bac332ea9fb2de47` |
| B | ubio，`bash scripts/build_ubio.sh` 一次 | `4d7d2285f7df50d38920393ae324894c0692bc665719b0f0343667ad689232ce` |

A 单测：watchdog 41、资源 4、checker 37、matrix 27，共 109 项通过。另跑证据回归 9 项通过。
B 最终相关单测：注入 3、资源 4、watchdog 41、checker 37、证据 9，共 94 项通过；matrix 27 项另行通过。没有将 adapter 静态断言冒充 gem5 拒绝包端到端测试。

两轮相同 36 项，正例均 1000 轮，三个 negative 按原契约 3 轮；384 weighted slots 上限、24 jobs、680 GiB 调度 RAM 上限、watchdog 5 秒采样/120 秒停滞。

## 逐项目标对照

V=vanilla，O=optimized；E-D=ERROR/诊断配额，E-L=ERROR/证据配额，F-L=原始 FAIL/证据配额（A 分类残留），T-O=TIMEOUT/OBSERVATION_TIMEOUT。
表中每行的每个 arm 都是独立项目，共 36 项。

| TC / 配置 | topo | arm | A | B |
|---|---|---|---|---|
| 260 DMB-ISH | 2n2s | V | E-D | E-L；publication 552 |
| 260 DMB-ISH | 2n2s | O | E-D | E-L；publication 551 |
| 260 DSB-ISH | 2n2s | V | E-D | E-L；publication 549 |
| 261 store-order | 8n1s | V | F-L | T-O；main 999 |
| 261 store-order | 8n1s | O | F-L | T-O；main 999 |
| 262 queue-capacity | 2n1s | O | E-D | PASS |
| 262 queue-capacity | 8n1s | O | E-D | E-L；capacity-1 999、capacity-2 624 |
| 262 queue-capacity | 2n2s | O | E-D | PASS |
| 263 acquire-rmw-relay | 2n1s | O | E-D | PASS |
| 263 acquire-rmw-relay | 8n1s | O | E-D | E-L；lse 323 |
| 263 acquire-rmw-relay | 2n2s | O | E-D | PASS |
| 241 LL/SC | 2n1s | V | PASS | PASS |
| 241 LL/SC | 2n1s | O | PASS | PASS |
| 242 LL/SC | 2n1s | V | PASS | PASS |
| 242 LL/SC | 2n1s | O | PASS | PASS |
| 246 LL/SC | 2n1s | V | E-D | PASS |
| 246 LL/SC | 2n1s | O | E-D | PASS |
| 249 token | 2n1s | V | PASS | PASS |
| 249 token | 2n1s | O | PASS | PASS |
| 253 legacy | 2n1s | V | PASS | PASS |
| 253 legacy | 2n1s | O | PASS | PASS |
| 256 relaxed | 2n1s | O | E-D | PASS |
| 256 DMB-OSH | 8n1s | O | E-D | PASS |
| 256 DSB-ISH | 2n2s | O | E-D | PASS |
| 257 relaxed | 2n1s | O | E-D | PASS |
| 257 DMB-OSH | 8n1s | O | E-D | PASS |
| 257 DSB-ISH | 2n2s | O | E-D | PASS |
| 259 relaxed | 2n1s | O | E-D | PASS |
| 259 DMB-OSH | 8n1s | O | E-D | PASS |
| 259 DSB-ISH | 2n2s | O | E-D | PASS |
| 260 DMB-ISH，原 verifier survivor | 2n1s | O | E-D | E-L；publication 553 |
| 260 DMB-ISH，原 watchdog survivor | 8n1s | O | F-L | E-L；publication 133 |
| 260 DMB-ISH，原 checker timeout | 2n1s | V | E-D | E-L；publication 552 |
| negative 250 token | 2n1s | O | PASS | PASS |
| negative 251 token | 2n1s | O | PASS | PASS |
| negative 252 token | 2n1s | O | PASS | PASS |

## 资源和残留

- A 最长输出 574,343,159 bytes，B 最长输出 404,558,689 bytes，均低于 576 MiB。该数只计 run 日志目录，不计 guest m5out；逐项 guest_bytes 单列在审计 JSON。
- A/B 采样到的单 run 进程 RSS 峰值分别为 4,676,080 / 5,476,276 KiB。每 5 秒采样，不是 kernel 精确峰值。
- 两个 B TC261 的 snapshot lagBytes 分别仍有约 40 MB；watchdog 在尾部 drain 超过独立观测预算。已完成终态没有因消费墙钟被报为 late-terminal，但观察吞吐没有达到要求。
- 当前证据 writer 仍用文本字段的无损 gzip，而不是设计要求的字段字典/delta codec；每节点保守均分配额导致 8 项提前资源终止。该保守额度与 supervisor 轮询不是完整的运行级共享硬限额实现。
- TC260 只测到 publication 阶段；invalidate/clear/install 四阶段 1000 轮未完成，Home wire 精确匹配和 expiry 的端到端闭环未验收。不能把越过 round256 当成完整注入修复 PASS。
- 当前 fresh-reqId 幂等测试没有覆盖“曾拒绝的旧 reqId，在同 epoch 更新为接受后再次重放”的判决稳定性；retired 单水位还需补该覆盖和实现审计。
- checker 输入和 ACCESS/child 索引已磁盘流式化；部分子检查仍按 testcase/round 汇集所需历史，不宣称所有 testcase 的总内存已经数学上常数有界。
- 真实 simulation/checker 超时分型单测已通过，但本次实测只有 OBSERVATION_TIMEOUT，没有实测 SIMULATION_TIMEOUT/CHECKER_TIMEOUT 项。
- 首次远端启动权限错误无仿真；随后一轮 supervisor `/proc` 双读竞态失效，已精确终止并保留 `phase-a-sample`。有效 A 为独立 `phase-a-sample-v3`。没有把失效轮次改成通过。

## 收据路径

远端根：`/mnt/data-xfs/cgc/cc-ep-remote/liveness-two-phase-20261031`。

- A：`logs/phase-a-sample-v3/{manifest,build,results,summary}.json`；原始 runner/watchdog/supervisor 收据在 `runs/*`。
- B：`logs/phase-b-sample/{manifest,build,results,summary}.json`；原始/压缩证据在 `runs/*`。
- 两轮 `final-hash-check.json` 均 PASS。
- 独立审计：`logs/liveness-two-phase-audit.json`，保存全部 72 项身份、轮次、预算/阶段、输出 bytes、RSS、水位和回收结果。
- guest：`build/runs/<run_id>/tc<tc>/m5out`。
- 本地构建及单测日志：`logs/liveness-phase-{a,b}-*`。
- 原始 609 项：`/mnt/data-xfs/cgc/cc-ep-remote/retest-blockers-20261030T1350Z/logs/full-retest`，未重跑、未改写。
