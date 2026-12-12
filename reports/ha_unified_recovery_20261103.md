# HA full 统一快照恢复（方案 B 最终 PASS）

## 最终结论（方案 B）

**27/27 定向项 PASS；24/24 生命周期 10 轮门禁 PASS；全新 HA full 205/205 PASS。全部 0 FAIL / ERROR / TIMEOUT / BLOCKED / NOT_RUN。**

- 27 项全部按原 1000 轮合同运行，5591.60 秒。
- 生命周期工程门禁 24×10，77.05 秒。
- HA full 205 项，13275.33 秒（约 3 小时 41 分）；其中 24 个生命周期项均 1000 轮，6 个 TC264 均 streaming PASS、`archives_verified=true`；negative 3 项各 3 轮。
- full 205 个 item_id 唯一，均 `verified=true`、`exit_code=0`，`ha_full_green=true`。
- 历史 PASS 抵扣数量 0。远端容器 `ha-plan-b-205-20261103` 正常退出码 0。
- 远端每阶段及实验结束后 source/model/artifact 全量复核 PASS；结果确定，非 tooling error。

### 方案 B 冻结与构建 SHA

| 输入/产物 | SHA-256 |
|---|---|
| source | `5ddc03733edaa064fcffe108b2eb6bad1d5dfa08cc3019a8d2f42de46adcbd55` |
| model | `f7b6cc7dd79ddc13699578c6eee4fc9da16780ea74193ee325d56a03c2e74f78` |
| binary artifact-set | `b245f1c67d6e735c7dffaad61decda4a7d00ffcc91f7ec40935c7f04ccf2e400` |
| gem5.opt | `39a762ae66758a92ccbb8465b5e26b3dc517266d2c5d1adcec14167edca2c62f` |
| ubio | `5c444c3000347cb88ca7c8f06dcdff888c1144d7aa4847b5b676048586df3b3c` |
| streaming checker | `517e6254dc9943b2eed0e62932c343c67ca32cc4db9afe40ca6e467fc49a4b7b` |
| transport tar | `234479f216fd1902e6eefec7c85aa0c1eeddb164bac366e6bde98cb7c792e272` |

冻结：`logs/unified-snapshot-plan-b-20261103.json`。构建/参考/checker 门禁：`logs/ha-plan-b-build-20261103/build.json`，全部 PASS。

### 1000 轮新增暴露与最终修复

旧冻结 epoch 定向复测在 `short-tc262-ack-loss-split-ISH-ordinary-2n2s-ha-vi-s101` 的 round 510 出现 `UBAdapter.cc:484: TEST-ONLY HA Clear lacks completed install receipt`。
完整旧证据位于远端 `ha-unified-205-20261103/logs/ha-unified-remote-20261103/target27/runs/p1-976218d8f10477635a0c-fd7cfc1fbf/`；stderr 及 oev 均保留 lossless `.zst` 收据。

键序淘汰不是年龄淘汰：requester `_completedQueueClears` 容量 **64**，而 HA Home `completedHAClears` 容量 **256**。两者原本都 `erase(begin())`，小地址新 receipt 在容量满时可立即删除。用户授权方案 B 后，共享树三处改为有界 FIFO：

- `gem5/src/mem/ruby/protocol/chi/ep/UBAdapter.cc:2414-2420` / `.hh:407`：64 项 FIFO，活动 replay 在 `_queueClearFaults` 持有原始请求副本，直到两份真实 duplicate ACK。
- `modules/ubiomodule/ubio_main.cc:2734,3153-3163`：HA Home 使用完整 line/srcNode/srcSocket/reqId 身份键，256 项 FIFO；receipt 仍仅在实际 InstallAck 被接收后生成。
- `modules/ubiomodule/UBCCController.cc:4440-4444` / `.hh:1229`：UBCC Home 64 项 FIFO，完整请求/响应身份校验保留。

以上行号对应**远端方案 B 冻结副本**。
实际 DUT retention blocks 的 1024 次降地址插入回归 PASS，验证新 receipt 保留、exact reqId 及 64/256 容量：`logs/ha-plan-b-fifo-regression-20261103/result.txt`。

### 最终结果文件

本机已回收 metadata 与完整 results：

- `logs/ha-plan-b-remote-20261103/target27/{results,summary,final-hash-check}.json`
- `logs/ha-plan-b-remote-20261103/lifecycle24x10/{results,summary,final-hash-check}.json`
- `logs/ha-plan-b-remote-20261103/full/{results,summary,manifest,final-hash-check}.json`
- `logs/ha-plan-b-remote-20261103/campaign.json`

完整逐项日志/归档保留于远端：
`/mnt/data-xfs/cgc/cc-ep-remote/ha-plan-b-205-20261103/logs/ha-plan-b-remote-20261103/`。

资源：320 核 affinity `32-351`，保守权重/实测上界控制准入，600 GiB RAM 准入；full peak slots=320，peak 容器 busy≈295.23 核，peak 输出≈37.61 GiB。XFS scratch、40 GiB 保留。未因内存/预算强杀。无 commit/push。

### 当前本机工作树与结果适用范围

长时实验期间本机共享树出现其他来源修改，实验结束时 source 已为 `fb6f42eb97900a907d80cec33992701be5325bd5b9846c4f05ea54a195c08368`，涉及 DSM 配置和若干协议文件，并新增 `configs/DsmSegment.hh`、`configs/dsm_smoke.py`。没有回滚这些工作。
**205/205 的资格严格归属远端保持不变的 `5ddc0373…adcbd55` 方案 B epoch，不归属于随后变化的本机工作树。**远端在最终结果回收后再次全量 `verify_epoch` PASS。

---

以下保留初始统一快照的审计与构建过程，旧 SHA 不是方案 B 最终运行身份。

## 状态

- 统一源码/模型已确认与冻结记录完全一致。
- 在 Docker `ubcc-dev:ubuntu20.04` 内构建 gem5、ubio、networksim、barrier_manager、streaming checker 和 43 个所需 topology workload。
- 当前构建/参考/严格 checker 门禁 PASS；详细收据：`logs/ha-unified-build-20261103/build.json`。
- 远端新目录：`/mnt/data-xfs/cgc/cc-ep-remote/ha-unified-205-20261103`。
- 远端 campaign：`logs/ha-unified-remote-20261103`。依次为原始 `target27`（1000 轮）、`lifecycle24x10`、全新 `full`（205 项，普通 1000 轮/negative 3 轮）。未完成项不记 PASS。
- 不复用历史 PASS 抵扣本次 full。无 commit/push，无冻结源码修改。

## 构建身份

| 输入/产物 | SHA-256 |
|---|---|
| source | `74b0b3aafb3a09e94638eb4ec005f281050984d10b4ba3b55f24e161061d5d04` |
| model | `f7b6cc7dd79ddc13699578c6eee4fc9da16780ea74193ee325d56a03c2e74f78` |
| artifact-set identity | `9e53599f9476f43508af340c439167bb7b19c8ac365b0219553729f9a8fab668` |
| gem5.opt | `2094ae3dbe41aef3acaa1e378d84da12142bfcbea1140c52ce1a5bbb3b164dfd` |
| ubio | `a81bdfac3c16ecdc7df86c460dcc989ebff3a5a90da7a5363c82c9d061d5878d` |
| streaming checker | `517e6254dc9943b2eed0e62932c343c67ca32cc4db9afe40ca6e467fc49a4b7b` |
| Docker image ID | `d16aec7a25204218bf21103e6daaf0032db62e37e5fe1c504df66b236ee46ea6` |
| transport tar | `91091dfe4d824b96e5f079eb222e0f5ec87d6366165b46a1967c77f65b27e85d` |

远端 tar SHA 与本机一致；campaign 启动前逐一重算 source、model、全部产物，阶段结束后再次重算。

## 原始结果与历史证据的范围

原远端 full 记录包含 205 个 accounting 项：148 PASS、27 FAIL、6 ERROR、24 BLOCKED，181 项实际可执行。
原结果只读副本：`logs/ha-original-181-20261103.results.json`。

`logs/ha-audit-injection-matrix-20261103/plan.json:16` 明确历史 27/27 使用 `smoke_rounds=2`，是 27 配置工程门禁，不是 1000 轮资格。
历史生命周期 24×10 也是工程门禁。`reports/tc264_checker_progress_20261103.results.json` 的六项为真实归档 checker replay PASS，均 `determinate=true`、`archive_payload_complete=true`。

## 三类 FAIL 的根因与统一树中已有修复

### TC260 dmb 9 + dsb 9

原 fatal：`EPBackend.cc:4600`，`FAIL_INJECTION_NOT_TRIGGERED: TEST-ONLY target/observer deadline`，使用宿主墙钟判注入未触发，受执行速度/竞争影响。

当前代码：

- `protocol/TestOnlyOrderDelivery.hh:16-19`：显式 `EP_SE_PRIMITIVES=1` 门控。
- `protocol/TestOnlyOrderDelivery.hh:42-52`：同 epoch/generation/cut、进程自己的本地延迟和真实 observer completion 计数；不相减不同进程时钟。
- `gem5/src/mem/ruby/protocol/chi/ep/EPBackend.cc:4584-4595`：fence CUT_OPEN 绑定 epoch、observer 起点和 cut。
- `gem5/src/mem/ruby/protocol/chi/ep/EPBackend.cc:4640-4645`：直到真实 released + consumed 才允许 fence 进入完成判定。
- `modules/ubiomodule/ubio_main.cc:4303-4325`：真实 held message 释放，记录 target 身份、delay、observerProgress；移除内部墙钟 deadline。

外部协议 watchdog 和严格 TC260 verifier 保留。`test_order_injection.log:2-10` 覆盖 disabled gate、身份/轮次、严格失败条件等 9 项测试。

### TC262 ack-loss 3

原 fatal：`UBAdapter.cc:1283`，`TEST-ONLY cached Clear receipt unavailable`。HA store 每次执行真实 permission/install，旧注入错误使用 UBCC-only cached-store Clear replay。

当前代码：

- `protocol/TestOnlyOrderFaults.hh:14-30,38-60`：TEST-ONLY HA Clear 是真实已确认 install 的 receipt，不授权或写数据；完整 reqId/epoch/line/端点/session/generation/orderSeq/injection 身份匹配。
- `gem5/src/mem/ruby/protocol/chi/ep/UBAdapter.cc:415-419`：注册显式 Clear 子责任。
- `modules/ubiomodule/ubio_main.cc:3150-3156`：Home 实际接收 InstallAck 后缓存有界精确 receipt。
- `modules/ubiomodule/ubio_main.cc:3104-3116`：重发通过真实传输返回 exact-identity 验证结果。
- `gem5/src/mem/ruby/protocol/chi/ep/UBAdapter.cc:470-496`：requester 收到真实 install confirmation 后发送 Clear，并在真实 ClearResp 后完成子责任。
- `gem5/src/mem/ruby/protocol/chi/ep/EPBackend.cc:4322-4334`：UBCC-only cached-store replay 不再错误用于 HA。

### TC262 queue-capacity 3 + data-reorder 3

原严格 verifier 报实际 backpressure/depth/independent progress 没有覆盖。HA 每个 store 的真实 permission handshake 比 UBCC 慢，固定 publication delay 太短，不保证有限队列真的满。

当前代码：

- `gem5/src/mem/ruby/protocol/chi/ep/EPBackend.cc:3830-3837`：实际 admission reject 触发 `_queueCapacityRejected`。
- `gem5/src/mem/ruby/protocol/chi/ep/EPBackend.cc:4307-4318`：TEST-ONLY 首 publication proof 保持到真实 successor 遭遇有限队列拒绝。
- `gem5/src/mem/ruby/protocol/chi/ep/EPBackend.cc:4261-4277`：独立行真实 terminal store completion 计数，不能用 retry/tick/推断进展替代。
- `gem5/src/mem/ruby/protocol/chi/ep/EPBackend.cc:5012,5040`：真实 ADMIT/DATA/APPLY/COMPLETE 与 maxDepth/rejected/retried/independentProgress 汇总接原 verifier。

## 构建中发现的 tooling 差距

额外参考 `se_contract_reference_test` 初次编译失败：旧 `tools/se_test_stubs/cpu/thread_context.hh` 缺少当前 `sync_wait.cc` 使用的 `cpuId/contextId/setBarrierWait` 以及日志时钟接口。详见 `logs/ha-unified-build-20261103/compile_reference_se_contract.log:11-46`。

在 `logs/ha-reference-overlay-20261103/cpu/thread_context.hh` 提供测试接口适配，不修改冻结 stub 或 DUT，原 `tools/se_contract_reference_test.cc` 断言完整重跑 PASS。原失败收据在 build.json 的 `original_tooling_failure` 保留。overlay 编译、执行收据分别为 `compile_reference_se_contract_overlay.log`、`reference_se_contract.log`。

## 资源与门控

- Docker 内全部构建、单测、checker 与仿真；本机/远端同一镜像。
- XFS 实盘 scratch，40 GiB 磁盘保留。
- 初始 96 核、保守拓扑权重 `2n1s=5 / 2n2s=7 / 8n1s=17`，360 GiB RAM 只控制准入。
- 首批实测后远端 CPU affinity 扩为 `32-351`，准入核预算扩大为 320，收据 `target27/parallelism.json`。不终止已有任务。
- watchdog 协议业务/责任状态、严格逐轮值/因果/endpoint 验证保留；checker 使用真实 I/O/解析进度判断 inactivity。
- 未因内存/核预算强杀任何进程。

## 最终计数

已由上方方案 B 最终计数取代：27/27、24×10 的 24/24、full 205/205 PASS。
