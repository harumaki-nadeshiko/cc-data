# R2 STEP 4：冻结构建与远端定向复测

## 结论边界

本轮六项均已落代码，一次构建成功；本地 smoke 和远端复测发现仍有失败，**不满足全绿交付条件**。没有 commit/push，没有修改 ARM snoop 清 monitor、Home FIFO、token continuation、保护 turn 或超时协议。

所有构建、参考测试、Python 测试与仿真都在 `ubcc-dev:ubuntu20.04` 中执行。远端为 `cgc@10.129.163.38`，使用容器 `r2-step4-remote-retest-v2`，最大 36 个独立 item 并发，390 个加权进程槽。第一次远端容器因默认用户无法写 root 所有的日志目录而在启动 Python 前退出，改为容器 root 后启动；没有把该启动失败算为测试结果。

远端原始输出目录：

`/mnt/data-xfs/cgc/cc-ep-remote/se-phase1/logs/r2-step4-retest-20261028`

## 六项落点

1. `gem5/src/sim/sync_wait.cc::barrierArrive` / `barrier_mask.hh::normalizeBarrierMask`：以 `M1_BARRIER_MASK_KIND=node|plane` 明确入场编码，node mask 在边界一次展开，2n2s `3→15`，同一 wire key 匹配 release；UBIO 源断言保留。
2. `gem5/src/mem/ruby/system/Sequencer.cc::requestHAReadPermission`：同一 `validType` 控制诊断与 fatal，精确加入 SE 的 store-miss `Store_Conditional/ST + LLSC + Write + !Atomic`；普通 store 权限筛选未放宽。
3. 同文件 `Sequencer::makeRequest` / `SERequestContract.hh::sePreserveLocalRead`：同 context、本地非 DSM 普通读保留 token，DSM 访问、写、新 LL、context/drain/snoop 路径保留。
4. `tests/e2e/workloads/e2e_se_llsc.h::main` / `se_primitives_verify.py::verify_llsc`：一次独立冷启动 LL/原值 SC，cause/status 对账，正式 R 轮仍必须全部成功。
5. `Sequencer.cc::llscLoadLinked/invalidateSEEvidence/consumeSEEvidence/llscSummary` / `SEEvidencePair.hh`：证据与真实 cache lock 分离，首次 LL 无 cache entry 仍建 pair，按 context/line 消费一次，无条件输出最终计数。
6. `scripts/run_se_atomic_matrix.py::item_contract/execute` / `se_primitives_verify.py::contract_errors/token_safety_errors/causal_errors`：显式 mode/contract，旧 token 诊断与新增 legacy 因果验收分账，owner release/在途 LL 取消不计 legacy 因果证据。

## 冻结构建

构建命令：容器内 `bash scripts/build_m1.sh`；退出码 0。日志：`logs/r2-step4-build.log`。

| 文件 | SHA256 |
|---|---|
| `build/ARM/gem5.opt` | `64316adbde4292236696cdc0892dcc71e4bb51660a1815e088ca1c1f064340cd` |
| `build/bin/ubio` | `82936a8761972a018714b5da9e996e3487397992fce58295180f9a3b029ad093` |
| `build/bin/networksim` | `1ad3c660d3e9c60d890143b4e537d52946d1c50bfc9863c618bc2e01abbde750` |
| `build/bin/barrier_manager` | `fe277855943db6648d57158d096c9afb0e56866658ab4155ab3977f00307bde2` |

完整 ELF/参考二进制哈希：本地 `logs/r2-step4-frozen-SHA256SUMS`。源、`build/ARM/gem5.opt`、`build/bin/*`、`build/m1`、脚本/测试已同步到远端；远端三主二进制哈希与本地一致。运行期间每项检查主二进制及实际 ELF 未变。

新增共享 helper 参考测试覆盖 node→plane、plane 保持、tag、稀疏节点、非法位、未选节点、连续代际、early release、HA SC gate 128 种布尔组合、本地读分类与首轮 pair 生命周期。`se_contract_reference_test`、atomic RMW、liveness、消息 ABI、HA controller 参考测试通过；Python 12+6+6+21=45 项通过。远端相同参考/脚本测试再次执行，退出码 0，见 `remote-reference-tests.log`。

## 本地 smoke

目录 `logs/r2-step4-local-smoke`：1 PASS / 3 FAIL。

冻结二进制的补充 smoke：`logs/r2-step4-local-smoke-extra`，TC251 Optimized legacy R=3、TC252 HA legacy R=3、TC255 Vanilla legacy R=1，3/3 PASS，watchdog 全 PASS。未重新构建。

| 用例 | 轮数 | 结果 | 证据 |
|---|---:|---|---|
| TC255 Optimized legacy 8n1s | 1 | PASS | 八节点完成，目标 `pairs=invalidated=failed=1`，watchdog PASS |
| TC253 Optimized token 2n1s | 3 | FAIL | 冷探测失败且值未变；正式 2/3 成功，errors=4；没有无关本地读 owner release；watchdog PASS |
| TC250 HA legacy 2n1s | 3 | FAIL | read gate 已通过，后续 HA store-permission action 断言 panic |
| TC246 HA token 2n2s | 3 | FAIL | 完成且 watchdog PASS；轮数不足覆盖全部 HA 初始状态，严格 coverage 拒绝 |

## 原 33 项与纠正合同映射

旧 item 身份仍保留，seed=101、threads=1。`original-50`、`original-200` 保留原运行模式；新 token 诊断只承担取消安全性，不宣称外部失效覆盖。`corrected-50/200` 的每条 `old_item_id` 指向原 token item，新增 `-corrected-legacy` 身份。

| 原组 | 项数 | 保留模式/合同 | 新增配套 |
|---|---:|---|---|
| E TC246/248 2n2s 三臂双入口 | 12 | 原 legacy/LSE 或 token/LLSC 原子合同 | 无 |
| F TC250/251/252 三臂 LLSC | 9 | token-cancel-safety | 同身份来源的 9 项 legacy-cache-invalidation |
| F TC253 三臂 LLSC | 3 | token-pair，冷探测+严格正式轮 | 1000 轮 legacy/token 双模式回归 |
| F TC250 HA LSE | 1 | legacy-cache-invalidation | 无 |
| G TC255 三臂双入口 | 6 | legacy 严格因果；token 仅取消安全 | 3 项 token 来源的 legacy 配套 |
| H TC249 Vanilla/Optimized LLSC | 2 | token-pair，冷探测+严格正式轮 | 1000 轮加入 HA 和 legacy 回归 |

## 已完成阶段

| 阶段 | PASS | FAIL | 范围 |
|---|---:|---:|---|
| 原 33 项，50 轮 | 22 | 11 | 全部已运行 |
| 配套 legacy，50 轮 | 10 | 2 | 12 项，无删旧 item |
| 原 33 项，200 轮 | 24 | 9 | 全部已运行 |
| 配套 legacy，200 轮 | 10 | 2 | 12 项 |
| 第一轮 1000 轮 gate | 38 | 10 | 48 项 |
| 第二轮连续 1000 轮 gate | 38 | 10 | 同 48 项、同 SHA |
| 首轮证据+四线程定向批次 | 22 | 5 | 27 项；其中 3 项 watchdog 映射误报，单独复跑 |
| 修正 watchdog 后 TC241 8n1s 四线程复跑 | 3 | 0 | 三臂，200 轮，watchdog 全 PASS |

主批次 213 项全部结束，164 PASS / 49 FAIL。逐项日志、实际 mode/contract/rounds、watchdog、所有子进程退出码、旧新映射及证据保存在远端 `result.json`、`campaign-summary.json`、`retest-audit.json`。两个 1000 轮 gate 每轮均为 44 个 watchdog PASS、2 个 120 秒停滞 FAIL、2 个 panic 中止前 RUNNING；44 个 watchdog PASS 中有 6 个 TC249/253 token 一致性失败。

### 两轮 1000 轮逐类结果（两次完全相同）

| 类 | 每次 PASS/总数 | watchdog |
|---|---:|---|
| TC241 token，2n1s+8n1s 三臂 | 6/6 | 全 PASS |
| TC242 token，2n1s+8n1s 三臂 | 6/6 | 全 PASS |
| TC246 双入口，2n1s+2n2s 三臂 | 10/12 | Optimized 2n2s 双入口 120 秒 FAIL；其余 PASS |
| TC249/253 legacy 三臂 | 各 3/3 | 全 PASS，正式 successes=1000、errors=0 |
| TC249/253 token 三臂 | 各 0/3 | watchdog PASS，但正式 successes=999、errors=1001，严格 verifier FAIL |
| TC250/255 legacy 三臂 | 各 2/3 | Vanilla/Optimized PASS，HA panic，watchdog 未完成 |
| TC251/252 legacy 三臂 | 各 3/3 | 全 PASS |

TC255 Vanilla/Optimized 在 R=1、50、200、1000×2 均达到完整 `pairs=invalidated=failed=R`，没有降低因果门槛。原 token TC250/251/252/255 在 50、200 都是 12/12 取消安全性 PASS，legacy 因果计数保持 0。

### 四线程 watchdog 的独立修正

TC241 8n1s 四线程三臂的原定向记录被 watchdog 判线程饥饿，但原始 guest 已完成约 40–60 代、同一 Sequencer 已返回数十次 LL，watchdog 却仍引用 invocation=1。根因是 CAS 不匹配走 CLREX 返回，没有成功 SC；原 watchdog 只在该 node 只有一个 pending thread 时用 M1-OP 清除逻辑调用，四线程永不清除。

`protocol_watchdog.py::consume` 现由 `[LLSC-CONTEXT]` 的实际 `system.cpuN.data_sequencer` 建立 node/Sequencer→guest thread 映射，M1-OP 只结束匹配线程，不能清除兄弟线程的 pending。没有把裸 LL/失败 SC 当进展，没有延长 120 秒。新增四线程 CAS/CLREX 定向单测后 watchdog 测试 7/7 通过，二进制与 ELF 未变。三项原始 FAIL 保留，复跑独立记录于 `watchdog-fixed-8n241`。

复跑实测 **3/3 PASS**，三臂均完成 200 轮、32 个线程的全部 CAS/RESET，verifier、子进程退出和 PeerExit 全通过，watchdog 全 PASS。最终四线程 TC241/242 在 2n1s+8n1s 为 12/12 PASS；TC246 在 2n1s+2n2s 为 5/6 PASS（Optimized 2n2s 120 秒停滞）；TC248 同拓扑 6/6 PASS（保留 r2 故障注入）。

最终本地脚本测试 12+7+6+21=46 项全部通过，日志 `logs/r2-step4-final-script-tests.log`。远端主复测容器已退出 1（严格保留真实失败），watchdog 修正后三项复跑容器已退出 0，无本轮仿真继续后台运行。

最终共 216 次真实远端运行，含保留的 3 条 watchdog 原误报；原主批次和重跑均不覆盖或删除旧记录。所有二进制/ELF 的完整 SHA 清单在远端 `build/m1/FROZEN-SHA256SUMS`，最终 `full-artifact-sha256-check.log` 全部 OK。

本轮未运行完整 150 项矩阵，也未补跑计划中的其余 39 原 PASS 项、TC243/244/245/247 及 TC2/80/82/90/91/98/portable 全规模回归；不得把定向结果写为全项目回归通过。最终输出的周期 Home 状态可能早于最后提交，仍非统一的退出最终快照；`retest-audit.json` 保留非零 gauge，不伪造全零排空证据。

## 剩余失败根因

1. **TC249/253 token：本轮新增 probe 后读回目标行会建立缓存副本，下一次 LL 再次真实 self-recall。** UBCC 冷探测被取消，随后第一个正式 LL 也被取消；HA 冷探测成功，但第一个正式 LL 被取消。1000 正式轮均为 successes=999、errors=1001；legacy 三臂全为 1000/1000、errors=0。没有把第二次取消当作合法预热通过，也没有恢复 monitor 或补 token。
2. **HA TC250/255 legacy：窄 read gate 修复暴露后续 SLICC SC 路由错误。** `AckHAReadThenStartStore` 无条件排 `HAStorePermission`，但 `requestHAStorePermission` 按计划仍拒绝 SC，`Callback_HAStorePermission` 在 `CHI-cache-actions.sm:4688` 断言。没有把 SC 改成普通无条件写。
3. **TC246 Optimized 2n2s：业务停在 generation 18 后，tick 持续增长但没有逻辑进展。** 两入口在 50、200、第一轮 1000 都被 120 秒 watchdog 拒绝；当时原子请求/队列/turn 已空，双 Home 仍重复 RESULT_ACK/RETIRE。不能以 tick 或全零 Home outstanding 声称测试完成。
4. **50 轮 TC246 Vanilla coverage 不足。** seed=101 的 50 轮未覆盖 G_M，严格 verifier 拒绝；200/1000 覆盖完整并通过。没有为了短轮数降低 coverage。

遵守一次构建冻结要求，发现以上失败后未重建、未修改冻结源码/ELF、未改严格成功阈值。该批结果是修复未闭环的真实证据，不是全绿验收报告。
