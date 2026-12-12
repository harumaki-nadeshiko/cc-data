# 195 项 UBCC 对应 HA 复测结果（2026-10-30）

## 正式结果

**HA：165 PASS / 18 FAIL / 12 TIMEOUT，共 195 项；ERROR=0，BLOCKED=0。**

- 192 个矩阵项：162 PASS / 18 FAIL / 12 TIMEOUT。
- TC250/251/252 的 3 个 token-cancel-safety 负例：3 PASS。
- 远端输出目录：`/mnt/data-xfs/cgc/cc-ep-remote/remaining-fixes-20261030/logs/ha-retest-195-20261030T022147Z/`。
- 本地元数据副本：`logs/remaining-fixes-20261030/ha-retest-195-20261030T022147Z/`；完整原始日志及 guest 输出保留在远端。
- 执行时间（UTC）：2026-10-30 02:26:04.847318 — 02:47:13.230697。
- runner 墙钟：**1268.353599 秒，21 分 8.354 秒**；加权调度墙钟 1266.705585 秒。
- 峰值 384 槽、55 个并发项；加权槽利用率 93.9363%。
- runner 容器 `ubcc-ha-retest-195-20261030T022147Z` 退出码 **1**，`OOMKilled=false`。容器结束，全部 195 项均有独立 `result.json`。

| 项目 | UBCC PASS | HA PASS | HA FAIL | HA TIMEOUT |
|---|---:|---:|---:|---:|
| TC241 | 24 | 24 | 0 | 0 |
| TC242 | 24 | 24 | 0 | 0 |
| TC246 | 24 | 24 | 0 | 0 |
| TC249 | 24 | 24 | 0 | 0 |
| TC253 | 24 | 24 | 0 | 0 |
| TC254 legacy | 18 | 0 | 18 | 0 |
| TC254 token | 18 | 18 | 0 | 0 |
| TC264 2n1s | 12 | 0 | 0 | 12 |
| TC264 8n1s、2n2s | 24 | 24 | 0 | 0 |
| TC250/251/252 token 负例 | 3 | 3 | 0 | 0 |
| **合计** | **195** | **165** | **18** | **12** |

逐项比较：**两边都通过 165；仅 UBCC 通过 30；仅 HA 通过 0；两边都不通过 0**。完整对应关系在 `comparison.json`，不是把 UBCC 旧结果改成 HA 结果。

## 精确清单和 HA 映射

直接读取原正式输出 `logs/retest-192-plus3/manifest.json` 的全部 195 条，并验证去掉构建绑定身份后与 `scripts/run_remaining_retest.py:items()` 完全一致。没有从默认矩阵重新猜测清单。

原矩阵 ID 为 `remaining-r{r}-i{ii}-s{seed}`，其中 `(r,seed)` 依次是 `(0,101)`、`(1,202)`、`(2,303)`；`ii` 是下表的两位原配置索引。

| 原索引 ii | 原配置（各索引都跑 3 个 seed） |
|---|---|
| 00/01 | TC254、2n1s、legacy、vanilla/optimized |
| 02/03 | TC254、8n1s、legacy、vanilla/optimized |
| 04/05 | TC254、2n2s、legacy、vanilla/optimized |
| 06/07 | TC254、2n1s、token、vanilla/optimized |
| 08/09 | TC254、8n1s、token、vanilla/optimized |
| 10/11 | TC254、2n2s、token、vanilla/optimized |
| 12/13、14/15、16/17 | TC264、split-ISH，依次 2n1s/8n1s/2n2s，每拓扑 vanilla/optimized |
| 18/19、20/21、22/23 | TC264、wide-ISH，依次 2n1s/8n1s/2n2s，每拓扑 vanilla/optimized |
| 24–31 | TC241 |
| 32–39 | TC242 |
| 40–47 | TC249 |
| 48–55 | TC253 |
| 56–63 | TC246 |

最后五组的 8 项顺序均为：2n1s vanilla lse/llsc，2n1s optimized lse/llsc，8n1s vanilla lse/llsc，8n1s optimized lse/llsc。TC249/253 的实际 entry 为 `llsc-legacy/llsc-token`，历史标签仍对应 `lse/llsc`，没有改换合同。

额外 3 项原 ID 为 `negative-tc250-token`、`negative-tc251-token`、`negative-tc252-token`：2n1s、optimized、llsc、seed=101、rounds=3、timing、`llsc_mode=token`、`contract=token-cancel-safety`。

HA ID 统一为原 ID 前加 `ha-`，并保存 `counterpart_item_id` 和 `counterpart_arm`。原 `vanilla/optimized` 均映射为 `arm=ha-vi`，保留 195 个一一对应的实际运行，不合并重复配置。只更改 arm、带 arm 的 config_id、新执行身份；保留原 seed、rounds、workload、CPU、线程、拓扑、role map、monitor、contract、资源与启动前冻结预算。逐字段核对结果在 `failure-evidence.json` 的 `exact_counterpart_semantics=true`。

- TC254/264：各项 10 轮、原生 O3，setup/measurement/final 均 O3，无 CPU 切换。
- M1/M2：各项 100 轮、timing、1 thread/node。
- 负例：各 3 轮。
- runner 原生 HA 映射：`EP_HA_PROFILE=ha-vi`、`UBCC_POLICY=spill`、`UBCC_BATCH_RS=1`、`EP_SILENT_UPGRADE=1`、`EP_DIRECT_FWD=0`。
- `run_multi.sh` 自带的 HA 参数映射未改，包括 TC246 `HA_EXACT_BYTES=16777216`。
- 195 项实际 launch receipts 均确认 UBIO `--home-controller=ha-vi` 和 gem5 `--ha-profile=ha-vi`，不是只设置外层环境变量。

## 执行及冻结身份

全部仿真、checker 和证据提取均在远端 Docker `ubcc-dev:ubuntu20.04` 内运行，无宿主机执行测试。没有编译、重新链接或替换二进制。

```text
gem5.opt SHA256
711a37594b3011cee571c9eea757391684cd80b4c1cbb223e4a5f04b35dd4b87

ubio SHA256
255ca767f1711812082c1c9068574d6145d5010a72bad7a28e8ab31230b87c36

源码冻结 SHA256
1ca78b39fc2ebcc5b2d6e33fbf5040399d73cc2933a67e78e3d3ef9af65db5db

Docker image ID
sha256:d16aec7a25204218bf21103e6daaf0032db62e37e5fe1c504df66b236ee46ea6
```

外置 driver 存于远端 `logs/run_ha_remaining_counterpart_20261030.py`，只调用原 `run_phase1_wrapup_matrix.schedule/execute`，没有修改被冻结的源码和 runner。容器 UID/GID=1004:1004，工作区挂载到 `/work`，共享内存 16 GiB。

```text
python3 -u /driver.py \
  --baseline /work/logs/retest-192-plus3 \
  --output /work/logs/ha-retest-195-20261030T022147Z \
  --slots 384 --jobs 76 --ram-gib 900
```

加权槽 2n1s/8n1s/2n2s = **5/17/7**；watchdog **5 秒采样 / 120 秒业务停滞**。保留原冻结 wall budget；未因失败延时或重跑。165 个 PASS 均满足 verifier `>>> TC… PASSED <<<`、进程退出 0、clean shutdown、协议 watchdog PASS、workload 哈希和实际启动合同核对。TC246 最慢 554.985 秒，24 项全部完成 100 轮并通过 checker。

## 完整失败集

以下均对三个 `(r,seed)=(0,101),(1,202),(2,303)` 成立：

| HA item_id 规则 | 数量 | 结论 | 精确范围 |
|---|---:|---|---|
| `ha-remaining-r{r}-i{00,01,02,03,04,05}-s{seed}` | 18 | FAIL | TC254、legacy、全部三个拓扑、两组原 UBCC arm |
| `ha-remaining-r{r}-i{12,13,18,19}-s{seed}` | 12 | TIMEOUT | TC264、2n1s、split-ISH/wide-ISH、两组原 UBCC arm |

没有其他失败项。`failing-set.csv` 列出全部 30 个完整 ID、原对应 ID、原因和逐项日志目录；`failure-evidence.json` 保留每项 pending 字段、guest 收据和原日志行号。

### 1. TC254 legacy：HA base-read 与自召回形成循环等待

18 项均只输出 A 的 round=0、errors=0；B 没有 `ORDER-MONITOR-B` 收据，不能判为已完成第 0 轮。实际停在独立 B 的普通 store：

| 拓扑 | node/cpu/context | generation / seq | requester PA | Home PA |
|---|---|---|---|---|
| 2n1s | 0/1/1 | 18 / 7 | `0x18040100` | `0x10018040100` |
| 8n1s | 0/1/1 | 18 / 7 | `0x48040100` | `0x70048040100` |
| 2n2s | 0/2/2 | 18 / 7 | `0x20040100` | `0x10020040100` |

代码路径：

1. `tests/e2e/workloads/e2e_memory_order_common.h:247-288` 的 `omonitor()`，B 对 `other=optr(NUM_NODES-1,0,0x40100)` 执行 fresh LL/SC。
2. `gem5/src/mem/ruby/protocol/chi/ep/EPBackend.cc:884-980`：EP-SNF 的 Unique fill 在 HA 中先发 **HA Read** 取 base，而不是实际写授权。
3. `modules/hamodule/HAController.cc:281-295`：singleton Read 即使 requester 也是 holder，仍发 `FetchOwner`；`modules/ubiomodule/ubio_main.cc:3535-3543` 将它转换为 read `RecallReq`。
4. `EPBackend.cc:1958-2062`：存在本节点 residency 时，走真实 `startReadShared`；`EPRNFController.cc:1426-1462` 发出 `RecallShared`。
5. `CHI-cache-transitions.sm:1033-1049` / `CHI-cache-actions.sm:537-555`：同址已有 BUSY demand，召回排在 demand 后；demand 又等待 Home 的 base-read grant，Home 等这个召回的 `RecallResp`，形成环。

8n1s/seed101 的直接收据：requester reqId=14 发 HA Read；Home internalId=21 发自召回；requester 收到并 drain `RecallReq reqId=21` 后没有 `RecallResp`，reqId=14 持续重试。最后 Home7 `outstanding=1`、`ordinary_pending=1`、`permission_pending=1`；requester `pending_requests=3`、`pending_install=1`、`store_queue=1`。token 18 项全部 PASS。

原判定保留：17 项 `FAIL_LIVENESS_STALL`，`ha-remaining-r1-i02-s202` 为 `FAIL_THREAD_STARVATION`，均是 120 秒未完成该实际操作。它们归 **FAIL**，没有改归 TIMEOUT。

### 2. TC264 2n1s：HA 写发布漏掉同 socket 的 sibling L1 失效

12 项均完成全部 **30 个 scope marker（ish/osh/sy 各 10，errors=0）**，随后没有 `ORDER-RESULT` 或最终 endpoint 退出收据。并非不支持 DMB/DSB，也不是 scope 测量失败后跳过检查。

精确字段：`stop=optr(0,0,0x301000)`，本地 PA **`0x10301000`**。node0 CPU0 发布 `stlr(stop,1)`，node0 **CPU1 与其同 socket=0**，继续在 `oldar(stop)` 读旧 cache line，循环发独立流量，不退出。

代码路径：

- guest：`e2e_memory_order_common.h:485-544`，第 525 行发布 stop，第 530 行其他 PE 轮询 stop。
- Home：`HAController.cc:305-309` 的 `oldSharers & ~requesterBit` 排除整个 requester participant，不负责 requester 内部各 CPU 的失效。
- requester 发布：`EPBackend.cc:381-397` 的 `recordHAInstall()` 按 socket 清理 sibling；`socket == sourceSocket` 直接 `continue`，漏掉**同 socket 另一 CPU 的 L1**。
- HA store-miss fill / shared grant：`CHI-cache-actions.sm:4723-4753` 将已授权 final64 直接发布，不通过本地 unique reacquire；`Sequencer.cc:771-821` 完成 store、记录 install 并发 ACK。

seed101/split-ISH 的日志：stop 的 `WRITE_GRANTED reqId=4742 useLocal=0`、`STORE_MUTATE`、`WRITE_ACK`、`InstallAck` 和后继 DSB RETURN 均存在，writer 随后 suspend 到 barrier；CPU1 的 stop 只有早期 `READ_GRANTED reqId=8`，发布之后没有重新取权限，继续数千次同址 acquire load 和流量循环。2n2s 的独立同节点 worker 在 CPU2/socket1，不在这一同 socket 漏失效范围，12 项全部 PASS。

这些项原始分类是 **TIMEOUT：`frozen wall deadline exceeded`**，wall budget 字段为 **197 秒**，没有修改。记录中的 `elapsed_sec` 还包含进程枚举、停止、快照等退出处理，不能当成修改后的 timeout 值。watchdog 留在 `RUNNING`：独立 worker 的真实返回仍持续出现，但测试 stop/结束协议没有推进；该状态不构成 PASS。checker 没有运行，未把 30 个 scope marker 冒充整体通过。

## 证据和历史不变

- `summary.json`、`results.json`、`manifest.json`：195 项原始正式结论和冻结身份。
- `comparison.json`、`all-items.csv`、`failing-set.csv`：对应关系、全量列表、完整失败集。
- `runs/*/result.json`、`runner.log`、`watchdog_tc*.json`、`verify_tc*.log`、launch receipts 和 guest 输出：远端全部保留。
- `failure-evidence.json`：30 项原始失败字段及定位收据；证据提取前后正式结果文件哈希一致。
- `final-audit.json`：源码、所有产物、原 UBCC manifest/results/summary/build/scheduler 均未变化，实际 HA 启动检查全部 PASS。
- 原 UBCC `results.json` SHA256 仍为 `d6db9d483f27a1607bec5d24f18993abcbf378c4c7628d5192e1ab94ea589c92`，195 PASS。
- 更早的 `/mnt/data-xfs/cgc/cc-ep-remote/patch-combo-20261029/results/results.json` SHA256 仍为 `be8ace551bad0af9fc415a96c96d961a332a514dab848d02be273ea6ab62862f`。
- 本次没有修代码、放宽 verifier、延长预算、覆盖失败或补跑后改写本轮统计。没有 Git commit、amend 或 push。
