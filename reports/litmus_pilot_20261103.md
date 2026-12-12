# 100k litmus pilot（TC256–259，dmb-osh，300 核预算）

## 结论

- 24 个 run 全部未完成 100k：**0 PASS，16 FAIL，8 TIMEOUT**。
- 16 个 FAIL 是 gem5 O3 的确定性断言：`gem5/src/cpu/o3/dyn_inst.cc:85: Assertion 'cpu->instcount <= 1500' failed`。TC256 三个拓扑均在 1408 次迭代触发；TC259 2n1s/2n2s 在 1408 次、8n1s 在 1344 次触发；TC257/258 8n1s 在 10048 次触发。已逐 run 解压归档 gem5 stderr，16/16 全部命中同一断言。
- 8 个 TIMEOUT 是 TC257/258 的 2n1s/2n2s：6600 s simulation deadline 到达，观测迭代 4032–15232，未完成 100k。
- 当前 `build/ARM/gem5.opt` 带 `#ifndef NDEBUG` 断言，正式 1800-run 100k sweep 不能按现状执行。必须先修断言/换 release 构建并重新建 epoch。

## Pilot 输出

`/mnt/data-xfs/cgc/cc-ep-remote/litmus-pilot-20261103/logs/litmus-pilot-20261103-tc256-259-100k`

关键文件：`results.json`、`results.csv`、`summary.json`、`resources.json`、`pilot-identity.json`、`pilot-items.json`、`runs/<run_id>/verdict.json` 与 `*.zst` 归档。

## 逐 run 结果

| TC | topo | arm | 状态 | elapsed s | sim s | checker s | 观测迭代 | 100k 完成 | raw MB | archive MB | 保留策略 |
|---:|---|---|---|---:|---:|---:|---:|:---:|---:|---:|---|
| 256 | 2n1s | optimized | FAIL | 1033 | 981 | 未执行 | 1408 | 否 | 18.3 | 9.6 | NONPASS_LOSSLESS_ZSTD |
| 256 | 2n1s | vanilla | FAIL | 1031 | 979 | 未执行 | 1408 | 否 | 18.3 | 9.7 | NONPASS_LOSSLESS_ZSTD |
| 256 | 2n2s | optimized | FAIL | 1978 | 1925 | 未执行 | 1408 | 否 | 19.7 | 10.3 | NONPASS_LOSSLESS_ZSTD |
| 256 | 2n2s | vanilla | FAIL | 1995 | 1943 | 未执行 | 1408 | 否 | 19.7 | 10.4 | NONPASS_LOSSLESS_ZSTD |
| 256 | 8n1s | optimized | FAIL | 1469 | 1414 | 未执行 | 1408 | 否 | 31.9 | 20.9 | NONPASS_LOSSLESS_ZSTD |
| 256 | 8n1s | vanilla | FAIL | 1535 | 1482 | 未执行 | 1408 | 否 | 31.9 | 20.9 | NONPASS_LOSSLESS_ZSTD |
| 257 | 2n1s | optimized | TIMEOUT | 6603 | 6547 | 未执行 | 13824 | 否 | 137.2 | 124.0 | NONPASS_LOSSLESS_ZSTD |
| 257 | 2n1s | vanilla | TIMEOUT | 6603 | 6547 | 未执行 | 15232 | 否 | 150.1 | 136.0 | NONPASS_LOSSLESS_ZSTD |
| 257 | 2n2s | optimized | TIMEOUT | 6603 | 6548 | 未执行 | 5760 | 否 | 67.0 | 56.5 | NONPASS_LOSSLESS_ZSTD |
| 257 | 2n2s | vanilla | TIMEOUT | 6602 | 6548 | 未执行 | 8192 | 否 | 93.1 | 78.2 | NONPASS_LOSSLESS_ZSTD |
| 257 | 8n1s | optimized | FAIL | 6184 | 6130 | 未执行 | 10048 | 否 | 132.8 | 65.6 | NONPASS_LOSSLESS_ZSTD |
| 257 | 8n1s | vanilla | FAIL | 6437 | 6380 | 未执行 | 10048 | 否 | 133.1 | 66.5 | NONPASS_LOSSLESS_ZSTD |
| 258 | 2n1s | optimized | TIMEOUT | 6603 | 6549 | 未执行 | 14656 | 否 | 130.1 | 120.5 | NONPASS_LOSSLESS_ZSTD |
| 258 | 2n1s | vanilla | TIMEOUT | 6602 | 6547 | 未执行 | 13184 | 否 | 117.6 | 108.8 | NONPASS_LOSSLESS_ZSTD |
| 258 | 2n2s | optimized | TIMEOUT | 6603 | 6546 | 未执行 | 6272 | 否 | 63.7 | 56.6 | NONPASS_LOSSLESS_ZSTD |
| 258 | 2n2s | vanilla | TIMEOUT | 6603 | 6548 | 未执行 | 4032 | 否 | 43.0 | 37.6 | NONPASS_LOSSLESS_ZSTD |
| 258 | 8n1s | optimized | FAIL | 6105 | 6052 | 未执行 | 10048 | 否 | 128.2 | 65.5 | NONPASS_LOSSLESS_ZSTD |
| 258 | 8n1s | vanilla | FAIL | 6366 | 6313 | 未执行 | 10048 | 否 | 128.7 | 65.5 | NONPASS_LOSSLESS_ZSTD |
| 259 | 2n1s | optimized | FAIL | 803 | 749 | 未执行 | 1408 | 否 | 18.2 | 9.8 | NONPASS_LOSSLESS_ZSTD |
| 259 | 2n1s | vanilla | FAIL | 773 | 721 | 未执行 | 1408 | 否 | 18.2 | 9.8 | NONPASS_LOSSLESS_ZSTD |
| 259 | 2n2s | optimized | FAIL | 2175 | 2119 | 未执行 | 1408 | 否 | 19.5 | 10.2 | NONPASS_LOSSLESS_ZSTD |
| 259 | 2n2s | vanilla | FAIL | 2199 | 2145 | 未执行 | 1408 | 否 | 19.5 | 10.2 | NONPASS_LOSSLESS_ZSTD |
| 259 | 8n1s | optimized | FAIL | 1714 | 1661 | 未执行 | 1344 | 否 | 35.5 | 22.7 | NONPASS_LOSSLESS_ZSTD |
| 259 | 8n1s | vanilla | FAIL | 1702 | 1647 | 未执行 | 1344 | 否 | 35.5 | 22.7 | NONPASS_LOSSLESS_ZSTD |

checker 时间：没有 PASS，严格 verifier 未执行；pilot 前置 1000 轮 TC256 2n1s smoke 为 PASS，checker 3.57 s，sim 289.6 s，raw 15.4 MB，PASS 后裁剪为 0。

## 总时间与磁盘

- Pilot wall：6699.9 s = 1.861 h（含 24 个 run 的 sim/超时与 94 s 归档）。
- 24 个 run 的 raw 证据合计 1,610.6 MB；归档后 1,148.5 MB；`*.oev.gz` 原始 evidence 1,332.0 MB。
- 远端 `/mnt/data-xfs` free：开始 242,687,143,936 B（226.0 GiB），结束 241,493,348,352 B（224.9 GiB），净用 1,193,795,584 B（1.11 GiB）。
- 监控峰值：busy cores 301.18；running_weight 187.28；active jobs 24；peak output 1,620,588,814 B（1.51 GiB）。cgroup 300 核 cap 下累计 `nr_throttled=16426`，起始阶段 `throttled_frac` 最高 63%，说明给定权重（4.20/5.69/13.52，合计 187.28）低于实际 busy cores（实测 per-run 2n1s 5.7–9.7、2n2s 13.7–15.1、8n1s 22–33.8）。

## 正式 1800-run 100k sweep 投影

**按现状不可执行**：24 个 pilot run 中 16 个被 gem5 断言终止，8 个 6600 s simulation 超时；0 个完成 100k。不能给出“按现状可完成”的时间。

若先修复 gem5 断言并延长 deadline，按 pilot 实测做假设投影：

- 假设：100k 与观测迭代线性；正式 = 40 配置 × 3 拓扑 × 3 arm × 5 seed = 1800 run；每个 run 100k；按给定权重 4.20/5.69/13.52、300 核、90% packing；checker/归档 CPU 与 I/O 不计入 wall；per-run 磁盘按迭代线性。
- 仅用活到 6600 s 的 TC257/258 2n1s/2n2s 与 8n1s 失败前速率（survivor-only）：
  - 2n1s：0.4602 s/iter → 12.8 h/run
  - 2n2s：1.0902 s/iter → 30.3 h/run
  - 8n1s：0.6192 s/iter → 17.2 h/run
  - 正式 wall：1019 h ≈ **42.5 天**
- 用全部 24 个 run 的 per-topo 中位数（pilot `summary.json` 的算法）：2n1s 0.5043、2n2s 1.3734、8n1s 0.8197 s/iter；正式 wall **1298 h ≈ 54.1 天**。
- 用 pilot 聚合吞吐（138,112 iterations / 1,565,932 busy-core-seconds = 0.0882 iter/core-s）：180M / 0.0882 / 300 ≈ 6.80M s ≈ **78.7 天**。
- 磁盘：survivor 中位 bytes/iter → 2n1s 0.94 GB/run、2n2s 1.10 GB/run、8n1s 1.30 GB/run；300 核下单一拓扑最大并发峰值约 **67 GB**（2n1s 71×0.94 GB）。若 1800 个全部非 PASS 归档，总量约 **2.0 TB**，超过远端当前 228 GB 可用空间；PASS 会裁剪为 summary+verdict，需靠 PASS 比例或边跑边清。

## 卡住位置

- 断言：`gem5/src/cpu/o3/dyn_inst.cc:85`，`cpu->instcount <= 1500`。
- 代表日志（归档后）：
  - TC259 2n1s vanilla：`.../runs/p1-8b4d64d38f494b0d9f6e-517416022f/gem5_tc259_node0/stderr.log.oev.zst`，tick 15110807500，iteration 1408。
  - TC258 8n1s vanilla：`.../runs/p1-150b5a58669f68ce3c8c-840f6e5bf4/gem5_tc258_node0/stderr.log.oev.zst`，tick 148226067500，iteration 10048。
- 8 个 TIMEOUT 的 `reason=SIMULATION_TIMEOUT`，卡在 6600 s simulation budget，非协议 watchdog stall；watchdog 状态仍为 RUNNING。
- `failure_metadata` 只扫描 raw `stderr.log`，未扫描 `.oev.gz`；因此 result 的 `fatal_message` 为空。本次是人工解压归档 `.oev.zst` 后定位到上述断言。

## 脚本适配（均在 scripts/，未改 Phase-1 测试）

- `scripts/run_litmus_pilot.py`：新增 TC group + 100k + 权重核预算 admission；固定权重 4.20/5.69/13.52；cgroup cap；逐 run deadline；复用 matrix executor 的严格 verifier/watchdog/real-disk scratch；PASS summary+verdict、非 PASS zstd。
- `scripts/archive_run_logs.py`：对 TIMEOUT 的未闭合 gzip member 增加 fallback，保留原始 gzip 字节并用 zstd 归档；否则 8 个 TIMEOUT 的 1.1 GB 证据无法归档。
- `scripts/finalize_litmus_pilot.py`：补做未完成 retention，刷新 summary/csv。

## 前置 smoke

TC256 2n1s 1000 轮（deadline 1800 s）：PASS，elapsed 349.7 s，sim 289.6 s，checker 3.57 s，观测 1000，raw 15.4 MB，PASS 后裁剪为 0。说明 runner/verifier/retention 链路可用；100k 的失败来自长跑中的 gem5 O3 断言，不是 1000 轮 smoke 的链路问题。
