# P6 a06 TPC-C 脚本接口与矩阵复测

## 结论

- 已补齐 TPC-C 的 a06 guest 构建接口和 `ru_campaign.py` 的 TPC-C 参数接口。
- 构建出 **a06 TPC-C guest**，SHA：
  ```text
  de79c696e5eb4971bcb767b298ef047aadf7fc83fad07647fba1b0894720978c
  ```
- TPC-C 矩阵 **7 PASS / 1 STALL**；不能宣称 TPC-C 全矩阵通过。
- 唯一失败是 `8n1s 32tx off`：业务提交已完成、guest 全部 exit，但 **drain 阶段卡在 node3 的 RU recovery**。
- 这不是原始 `18/17`；也不是 YCSB 的 commit livelock。

## 接口改动

### `apps/tigon/build_retry_guest.py`

新增：

```text
--workload {ycsb,tpcc}
--name <输出目录名>
```

保留原来的 a06 构建方式：同一份 patched `Executor.h`、同一份 `RetryBackoff.hh`、同一组
`common/core/protocol` 源和 `aarch64-linux-gnu-g++` 静态构建参数。  
TPC-C 输出：

```text
build/tigon/retry-guest-a06-tpcc/bench_tpcc.elf
```

YCSB 旧输出 `build/tigon/retry-guest-a06/bench_ycsb.elf` 未覆盖。

### `apps/tigon/ru_campaign.py`

新增：

```text
--workload {ycsb,tpcc}
--binary <guest ELF>
--timeout <seconds>
--cross-ratio <0..100>
--tpcc-neworder-dist <int>
--tpcc-payment-dist <int>
```

YCSB 默认行为保持：
`workload=ycsb`、`cross-ratio=100`、`timeout=43200`。  
TPC-C 示例：

```bash
python3 apps/tigon/ru_campaign.py \
  --label a06t-2n1s-32off \
  --nodes 2 --sockets 1 --transactions 32 --combine 0 \
  --candidate systematic-liveness-20261123-a06 \
  --workload tpcc --binary build/tigon/bench_tpcc.elf
```

`run_sim.py` 本身已支持 `--workload tpcc` 和 `--binary`；本次只补 campaign 入口，不改仿真器行为。

## TPC-C guest 构建

Docker 内命令：

```bash
python3 apps/tigon/build_retry_guest.py \
  --workload tpcc \
  --name retry-guest-a06-tpcc
```

产物：

```text
build/tigon/retry-guest-a06-tpcc/
  bench_tpcc.elf
  command.json
  build.log
  manifest.json
```

`manifest.json` 记录 patched `Executor.h`、`RetryBackoff.hh` 和 TPC-C ELF 的 SHA。

## 测试矩阵

远端根：

```text
/mnt/data-xfs/cgc/cc-ep-remote/p6-ru-fix-20261113/p6-a06-tpcc-matrix-20261124/
```

配置：

- a06 UBIO/gem5；
- TPC-C tiny 数据集；
- 32 tx/node；
- cross-partition `neworder_dist=10`、`payment_dist=15`；
- phase markers、drain、timeout 43200；
- 每 job 64GiB cap，独立容器/目录/IPC；
- cpuset 0–31、32–63、64–95、96–127、128–159、160–191、192–223、224–255。

| label | commits | wall 秒 | 结果 |
|---|---:|---:|---|
| a06t-2n1s-32off | 32/32 | 2158.1 | PASS |
| a06t-2n1s-32on | 32/32 | 1969.0 | PASS |
| a06t-2n2s-32off | 32/32 | 2561.4 | PASS |
| a06t-2n2s-32on | 32/32 | 2649.4 | PASS |
| a06t-4n1s-32off | 32×4 | 3041.0 | PASS |
| a06t-4n1s-32on | 32×4 | 3066.1 | PASS |
| a06t-8n1s-32on | 32×8 | 4860.3 | PASS |
| a06t-8n1s-32off | 32×8 | **no result** | **STALL** |

7 个 PASS 的 `result.json` 均含：

- `passed=true`
- `consistency_twice=true`
- `global_drained=true`
- gem5/UBIO exits 0
- `order_drained`、`clear_proof`、`fence`、`ru_config_effective`
- `fsync`、`wal_nonempty`、`queue_empty`、`ring_credit_drained`
- `markers.valid`

## 8n1s 32off 失败现场

业务侧 8 个节点都已完成：

```text
P6 PHASE ... phase=exit commits=32
P6 RING_FINAL ... count=0 ready=0
P6 QUEUE ... remaining=0
```

容器未 OOM，约 1.24GiB / 64GiB；但 `run_sim` 进入 drain 后不结束。

最后 live 状态：

```text
gem5-3 tick=53700020010
ORDER-STATE ordinary_pending=15 order_children=1
RU-RECOVERY-BLOCKED node=3 phase=read retry_same_identity=1
pa=0x100214c0
reqId=216172782113784493
```

其他 gem5 已退出；UBIO node3 `outstanding=0`、`pending_requesters=0`、`tombstones=0`。  
所以不是 TPC-C 事务提交死锁，而是**退出/drain 阶段的 RU recovery 阻塞**。

现场已保存：

```text
a06t-8n1s-32off/manual-stall.ps.txt
a06t-8n1s-32off/manual-stall-live.txt
a06t-8n1s-32off/manual-stall.stats
```

在保存现场后，按容器内精确 PID 停止：

```text
8 networksim, 10/28/36/40/46/52/58/64 ubio, 80 gem5-3, 7 run_sim.py
```

未使用 `pkill -f`/`killall`；`OOMKilled=false`。

## 8n1s 32off 的第二次独立复现（2026-11-24 下午）

为确认不是单次偶发，又用同一 TPC-C/a06 输入单独跑了
`a06t-8n1s-32off-r2`。结果再次停在 drain，没有 `result.json`。

业务阶段全部完成：

```text
8 个 node 均 P6 PHASE exit commits=32
P6 RING_FINAL count=0 ready=0
P6 QUEUE remaining=0
```

失败现场：

```text
gem5-4  ORDER-STATE ordinary_pending=1 order_children=1
        RU-RECOVERY-BLOCKED node=4 phase=read retry_same_identity=1
        pa=0x10020cc0
        reqId=288230376151712610
```

关键时钟：

```text
node4 UBIO tick ≈ 53.2e9
home0 UBIO tick ≈ 22.7e9
```

即 node4 已跑到 home0 前面约 **30e9 ticks**；home0 的
`HOME-ORDER-STATE`、`outstanding`、`pending_requesters` 全为 0。
`ubio-0` 主线程停在 `framework::ReceiveMessage` 的 ZMQ
轮询，`networksim` 主线程停在 `NetworkSim::run` 的 `sched_yield`。
无 OOM，容器约 1.2GiB / 64GiB。

这不是 TPC-C 事务 DO/undo 或 commit 失败，也不是原始 18/17；
更像是 **退出阶段跨节点 drain 的 safe-time / 全局锁步问题**：
node4 的 split RU recovery read 等 home0 响应，而 home0 的
gem5/UBIO 已进入退出/停止推进，node4 反复用同一 reqId 重试，
没有全局 drain barrier 保证所有 home 在其它节点的 recovery
完成前仍可推进。

第二次现场：

```text
a06t-8n1s-32off-r2/manual-stall.ps.txt
a06t-8n1s-32off-r2/manual-stall-live.txt
a06t-8n1s-32off-r2/manual-stall.stats
```

精确停止 PID：``8,10,28,34,41,46,52,58,64,71,76,78,80,82,84,86,88,7``；
未使用 `pkill -f`，`OOMKilled=false`。

## 边界

- 这是 TPC-C tiny/上游一致性检查，不是完整 TPC-C 合规基准。
- 7/8 PASS 不能写成 8/8；8n off 的 drain stall 需要单独修复/复测。
- 原始 `18/17` 仍未复现；本 TPC-C 结果不能替代它的修复证明。
- 没有 commit/push/reset/checkout；未修改 gunicorn/lab-web/user@1006/systemd-oomd。
