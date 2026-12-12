# R2 三项残留修复与冻结远端复测（2026-10-29）

## 修复

1. `modules/ubiomodule/UBCCController.cc::replayPendingRequesters`：删除临时 Outstanding 提前提交/退休的 Batch-RS 分支，排队 RS 统一走 `processOuterRequest → GRANT_HANDSHAKE/WAITING_CLEAR → processClear`；匹配 Clear 完成后才记录 completed identity、启动重复包 tombstone 窗口。
2. `gem5/src/mem/ruby/protocol/chi/CHI-cache-actions.sm::AckHAReadThenStartStore` / `Sequencer.cc::isStoreConditional,completeHAStoreConditionalMiss`：按真实 primary/secondary/packet 类型识别 SC，HA 读发布/ACK 后进入专用条件完成，验证无 cache lock，由 `writeCallback(noCoales=true)` 消费真实 monitor 并失败，不写 SC payload、不置 dirty/unique；普通 ST gate 保持 `primary == ST`。直接 miss 优化不接收 SC，有效命中 SC 保留原条件完成路径。
3. `tests/e2e/workloads/e2e_se_llsc.h::main` / `se_primitives_verify.py::verify_llsc`：保留一次同线 LL/原值 SC 冷探测，删除其后的普通目标行读回；日志明确 `stored_original=0 readback=deferred first_round=no_target_access`，正式首轮 `old=0,status=0`，R 次正式成功、`old=i`、最终值 R。没有 CLREX、换地址、补 token、恢复 monitor 或忽略真实 snoop。

## 构建及冻结

全部编译、链接、参考测试、Python 测试、仿真均在 `ubcc-dev:ubuntu20.04`。只调用一次 `scripts/build_m1.sh`，容器 `r2-residual3-build-20261029`，退出码 0。日志 `logs/r2-residual3-build-20261029.log`。

| 二进制 | SHA256 |
|---|---|
| `build/ARM/gem5.opt` | `a0ffd3f6619b1fada451eee4d46f019818ae405e8aaa5c6d79c6a4e77bc184a2` |
| `build/bin/ubio` | `e425bf2b3967b8a05151a241145d9750152c4f462063bf1f00c40d628d04f859` |
| `build/bin/networksim` | `1ad3c660d3e9c60d890143b4e537d52946d1c50bfc9863c618bc2e01abbde750` |

51 个主程序、参考程序、工作负载的完整冻结清单：`build/m1/RESIDUAL3-SHA256SUMS.json`。远端主二进制与本地 SHA 一致。同步范围包含源代码、`gem5/src`、`build/ARM/gem5.opt`、`build/bin`、`build/m1`、scripts/tests/config/configs/tools/framework。

6 个参考程序通过；Python 测试 `12+7+8+21=48` 项通过。新增 capacity 回归验证：首个 Clear 延迟到 20,000,001 tick，超过原 10,000,000 tick 窗口后仍保有 pinned WAITING_CLEAR；错误 node/reqId 不消费责任，正确 Clear 提交一次，重复 Clear/Read 不重复提交；连续三个 RS 逐个 Clear 后才推进 epoch。远端同一批参考/脚本测试退出码 0，原始日志见远端 `remote-reference-tests.log`。

## 本地 smoke

主目录 `logs/r2-residual3-local-smoke-20261029`，30 项实际运行，28 PASS / 2 FAIL，watchdog 30/30 PASS。

| 类 | 轮数 | 结果 |
|---|---:|---|
| TC249/253 × 三臂 × legacy/token | 各 1、3 | 24/24 PASS；首个正式 LL old=0、SC 成功，最终值与正式轮数一致 |
| HA TC250 legacy 2n1s、TC255 legacy 8n1s | 各 1、3 | 4/4 PASS；SC miss 专用完成，失效后 SC 失败，不写 payload，因果证据完整 |
| TC246 Optimized 2n2s LSE/LLSC | 各 50 | 2 项完整执行结束、值正确、watchdog PASS；严格 verifier 因缺 G_M 初态覆盖判 FAIL，不改判 |
| 同一冻结构建补跑 TC246 Optimized 2n1s+2n2s LSE/LLSC | 各 200 | 4/4 PASS，watchdog 全 PASS |

补跑目录 `logs/r2-residual3-local-246-200-20261029`。没有重新编译。

## 远端范围

- 远端 `cgc@10.129.163.38`，512 核，Docker 容器 `r2-residual3-remote-20261029`。
- 64 item 并发上限、450 加权进程槽、700 GiB 内存预算；实测 CPU 使用 456 核。
- 输出 `/mnt/data-xfs/cgc/cc-ep-remote/se-phase1/logs/r2-residual3-retest-20261029`。
- 每项 watchdog 每 5 秒采样，120 秒无逻辑进展即 FAIL；tick/重试/维护消息不算业务进展。严格 verifier、实际子进程/PeerExit 退出状态和 workload/binary SHA 同时验收。
- 仅原 33 项、配套 legacy 12 项、两次连续 48 项 1000 轮门禁、27 项定向首轮/四线程复测；没有运行完整 150 项矩阵。

最终逐项证据写入 `result.json`、`campaign-summary.json`、`retest-audit.json`、`residual3-evidence.json`；保留失败原始记录，不覆盖旧轮次日志。

## 远端最终结果

213 次真实远端运行全部结束：**209 PASS / 4 FAIL，213/213 watchdog PASS，1689 个子进程退出码全部为 0**。51 个冻结产物最终校验全部一致。主复测容器退出码为 1，严格保留 4 条 coverage FAIL，不伪报整批全绿。

| 阶段 | 轮数 | PASS/总数 | watchdog |
|---|---:|---:|---|
| 原 33 项 | 50 | 29/33 | 33/33 PASS |
| 配套 legacy 严格因果 | 50 | 12/12 | 12/12 PASS |
| 原 33 项 | 200 | 33/33 | 33/33 PASS |
| 配套 legacy 严格因果 | 200 | 12/12 | 12/12 PASS |
| 连续门禁 A | 1000 | 48/48 | 48/48 PASS |
| 连续门禁 B | 1000 | 48/48 | 48/48 PASS |
| 四线程定向 + 首轮 TC255 | 200 / 1 | 27/27 | 27/27 PASS |

### 两次连续 1000 轮门禁逐类（每次结果相同）

| 类别 | 每次 PASS/总数 | watchdog |
|---|---:|---|
| TC246 三臂 × 2n1s/2n2s × LSE/LLSC | 12/12 | 全 PASS |
| TC249 三臂 × legacy/token，2n1s | 6/6 | 全 PASS |
| TC253 三臂 × legacy/token，2n1s | 6/6 | 全 PASS |
| TC250 legacy 三臂，2n1s | 3/3 | 全 PASS |
| TC255 legacy 三臂，8n1s | 3/3 | 全 PASS |
| TC251/252 legacy 三臂，2n1s | 6/6 | 全 PASS |
| TC241/242 token 三臂 × 2n1s/8n1s | 12/12 | 全 PASS |

HA TC250/255 每项、每次 1000 轮均精确记录 `SC_MISS_COMPLETE=1000`、目标 SC 成功数 0、失败数 1000、对应 SC `STORE_MUTATE=0`，最终目标行 `pairs=invalidated=failed=1000`。工作负载同时核对远端写入值未被失败 SC 的 `0xffffffff` 覆盖。TC249/253 正式 `successes=1000,errors=0`，首轮 `old=0,status=0`、最终 `value=1000`；冷探测取消仍然失败，不计正式成功。

定向 27 项包含 TC241/242 三臂 × 2n1s/8n1s × 四线程、TC246/248 三臂 × 2n1s/2n2s × 四线程，均 200 轮，24/24 PASS；另有 TC255 三臂 legacy 首轮 R=1，3/3 PASS。TC246 Optimized 2n2s 已通过 200 轮单线程、两次 1000 轮双入口和 200 轮四线程 token。没有活锁、HA panic 或 TC249/253 首正式轮失败。

### 仍保留的失败

原 33 项的 **50 轮 TC246 2n2s，Vanilla/Optimized × LSE/LLSC，共 4 项**，严格 verifier 报 `actual initial-state coverage incomplete: G_M`。四项均执行完 50 轮、值检查正确、watchdog PASS、全部子进程正常退出；200 轮及两次 1000 轮全部覆盖并通过。没有放宽 coverage，也没有删除这四条 FAIL。

本轮没有 commit/push；原工作树的其他改动未回退。最终报告本地 `reports/r2_residual3_fix_retest_20261029.md`；远端原始完整日志保留在上述输出目录，本地摘要镜像为 `logs/r2-residual3-remote-results-20261029`。周期 Home gauge 不是统一退出快照，本报告以完成轮数/值、身份因果、无未完成调用的 watchdog 和真实退出码判定，不伪造所有周期 gauge 全零。
