# 闭合证据 checker 与 36/609 重测

## 最终统计

```json
{
  "total": 609,
  "counts": {
    "PASS": 295,
    "FAIL": 36,
    "TIMEOUT": 6,
    "ERROR": 22,
    "BLOCKED": 250
  },
  "raw_counts": {
    "PASS": 295,
    "FAIL": 41,
    "TIMEOUT": 6,
    "ERROR": 17,
    "BLOCKED": 250
  },
  "sample_counts": {
    "PASS": 36
  },
  "sample_max_checker_sec": 771.9186274004169,
  "sample_max_checker_rss_kib": 378544,
  "strict_replay_counts": {
    "PASS": 10,
    "ERROR": 12
  },
  "strict_replay_max_sec": 775.7993062050082,
  "strict_replay_max_rss_kib": 369160,
  "unit_tests": {
    "total": 148,
    "passed": 148,
    "memory_records": 500000,
    "memory_dag_vertices": 100000,
    "memory_address_space_mib": 192,
    "memory_peak_rss_kib": 59180
  },
  "post_retest_tooling_fixes": [
    "SQLite actual VM-work progress",
    "retired temporary directory stat race",
    "reader backlog -> ERROR(tooling)",
    "queue running depth and external store round counts"
  ]
}
```

原始全量收据保持不变；5 项 reader backlog 从原始 FAIL 规范分类为 ERROR(tooling)。
原始 17 ERROR 及 5 项 backlog 的严格闭合日志复核单列，不伪装新仿真，不静默提升整条流水线状态。
独立复核状态见表；此前Docker临时overlay磁盘不足的复核单列保留，磁盘索引最终放在挂载输出目录。
工具修复发生在完整重测封存之后，仅做单测与原始闭合日志复核，没有冒充修复后再次完成全量仿真。
gem5与workload复用前次TC260已构建产物；本次Docker构建framework/UBIO一次成功。没有声称本次重新编译gem5。
609 项保留原 item_id；359 项 UBCC 执行，250 BLOCKED（原有234 + UBCC范围外HA回归16）。
watchdog=5s/120s；样本峰值292槽，全量峰值384槽。

## 构建哈希

```text
ca400c45962f0d7eed9f3557112a997b191b445e4d888296e7861ca4a060465e  build/ARM/gem5.opt
c62edfed4f6eaa0dd924c1fa32fa59e555789002f87a900b01ae19cb7c4e3702  build/bin/ubio
94f3e65cb2ce20257611eab1cff2b4f80d7ef70e10b1a0f5af2ec6367d401b89  build/bin/networksim
ee203c5f325fd320f328bf5e009556887f6c05619772e5bc6a071719a8bd1a13  build/bin/barrier_manager
```

## 样本逐项

|item_id|状态|checker秒|checker峰值KiB|
|---|---|---:|---:|
|negative-tc251-token|PASS|0.000|0|
|negative-tc250-token|PASS|0.000|0|
|negative-tc252-token|PASS|0.000|0|
|regression-regression-2n1s-tc253-vanilla-llsc-legacy-s101-t1|PASS|0.000|0|
|regression-regression-2n1s-tc253-optimized-llsc-legacy-s101-t1|PASS|0.000|0|
|short-tc261-store-order-split-ISH-ordinary-8n1s-optimized-s101|PASS|2.810|24576|
|short-tc261-store-order-split-ISH-ordinary-8n1s-vanilla-s101|PASS|3.048|24576|
|regression-regression-2n1s-tc249-optimized-llsc-token-s101-t1|PASS|0.000|0|
|regression-regression-2n1s-tc249-vanilla-llsc-token-s101-t1|PASS|0.000|0|
|regression-regression-2n1s-tc242-optimized-llsc-s101-t1|PASS|0.000|0|
|regression-regression-2n1s-tc242-vanilla-llsc-s101-t1|PASS|0.000|0|
|regression-regression-2n1s-tc241-optimized-llsc-s101-t1|PASS|0.000|0|
|regression-regression-2n1s-tc241-vanilla-llsc-s101-t1|PASS|0.000|0|
|short-tc259-relaxed-split-ISH-ordinary-2n1s-optimized-s101|PASS|5.905|44820|
|short-tc256-relaxed-split-ISH-ordinary-2n1s-optimized-s101|PASS|5.884|48928|
|short-tc257-relaxed-split-ISH-ordinary-2n1s-optimized-s101|PASS|5.544|51544|
|short-tc262-queue-capacity-split-ISH-ordinary-2n1s-optimized-s101|PASS|43.854|53576|
|short-tc263-acquire-rmw-relay-split-ISH-ordinary-2n1s-optimized-s101|PASS|9.227|16384|
|short-tc257-dmb-osh-split-ISH-ordinary-8n1s-optimized-s101|PASS|5.073|52128|
|short-tc256-dmb-osh-split-ISH-ordinary-8n1s-optimized-s101|PASS|5.855|51580|
|short-tc259-dmb-osh-split-ISH-ordinary-8n1s-optimized-s101|PASS|5.403|52560|
|short-tc257-dsb-ish-split-ISH-ordinary-2n2s-optimized-s101|PASS|3.952|53164|
|short-tc256-dsb-ish-split-ISH-ordinary-2n2s-optimized-s101|PASS|3.970|52348|
|regression-regression-2n1s-tc246-optimized-llsc-s101-t1|PASS|0.000|0|
|regression-regression-2n1s-tc246-vanilla-llsc-s101-t1|PASS|0.000|0|
|short-tc259-dsb-ish-split-ISH-ordinary-2n2s-optimized-s101|PASS|3.779|53044|
|short-tc262-queue-capacity-split-ISH-ordinary-8n1s-optimized-s101|PASS|32.932|47600|
|short-tc263-acquire-rmw-relay-split-ISH-ordinary-2n2s-optimized-s101|PASS|8.704|20480|
|short-tc262-queue-capacity-split-ISH-ordinary-2n2s-optimized-s101|PASS|34.268|48112|
|short-tc260-dmb-ish-split-ISH-ordinary-2n1s-vanilla-s101|PASS|681.473|352500|
|short-tc260-dmb-ish-split-ISH-ordinary-2n1s-optimized-s101|PASS|684.928|362716|
|short-tc260-dmb-ish-split-ISH-ordinary-8n1s-optimized-s101|PASS|771.919|374180|
|short-tc263-acquire-rmw-relay-split-ISH-ordinary-8n1s-optimized-s101|PASS|15.176|24576|
|short-tc260-dmb-ish-split-ISH-ordinary-2n2s-vanilla-s101|PASS|708.467|369496|
|short-tc260-dmb-ish-split-ISH-ordinary-2n2s-optimized-s101|PASS|709.681|378544|
|short-tc260-dsb-ish-split-ISH-ordinary-2n2s-vanilla-s101|PASS|712.527|374572|

表内回归/负例 checker=0 表示旧 verifier 未采集独立 checker 资源，不表示没有执行检查。

## 全量失败、超时、工具错误集合

|item_id|状态|原因|
|---|---|---|
|short-tc260-dsb-sy-split-ISH-ordinary-8n1s-optimized-s101|FAIL|exit=1; watchdog=FAIL_LIVENESS_STALL: ROI unfinished; no new logical return/round for 120s (tick/RETRY/REPLAY/LL/failed-SC ignored); workload-hash=True; launch-contract=True|
|short-tc260-dmb-osh-split-ISH-ordinary-8n1s-vanilla-s101|FAIL|exit=1; watchdog=FAIL_LIVENESS_STALL: ROI unfinished; no new logical return/round for 120s (tick/RETRY/REPLAY/LL/failed-SC ignored); workload-hash=True; launch-contract=True|
|short-tc260-dmb-osh-split-ISH-ordinary-8n1s-optimized-s101|FAIL|exit=1; watchdog=FAIL_LIVENESS_STALL: ROI unfinished; no new logical return/round for 120s (tick/RETRY/REPLAY/LL/failed-SC ignored); workload-hash=True; launch-contract=True|
|short-tc260-dsb-osh-split-ISH-ordinary-8n1s-vanilla-s101|FAIL|exit=1; watchdog=FAIL_LIVENESS_STALL: ROI unfinished; no new logical return/round for 120s (tick/RETRY/REPLAY/LL/failed-SC ignored); workload-hash=True; launch-contract=True|
|short-tc260-dsb-sy-split-ISH-ordinary-8n1s-vanilla-s101|FAIL|exit=1; watchdog=FAIL_LIVENESS_STALL: ROI unfinished; no new logical return/round for 120s (tick/RETRY/REPLAY/LL/failed-SC ignored); workload-hash=True; launch-contract=True|
|short-tc260-dsb-osh-split-ISH-ordinary-8n1s-optimized-s101|FAIL|exit=1; watchdog=FAIL_LIVENESS_STALL: ROI unfinished; no new logical return/round for 120s (tick/RETRY/REPLAY/LL/failed-SC ignored); workload-hash=True; launch-contract=True|
|short-tc260-dsb-osh-split-ISH-ordinary-2n1s-vanilla-s101|FAIL|exit=1; watchdog=FAIL_LIVENESS_STALL: ROI unfinished; no new logical return/round for 120s (tick/RETRY/REPLAY/LL/failed-SC ignored); workload-hash=True; launch-contract=True|
|short-tc260-dmb-sy-split-ISH-ordinary-8n1s-vanilla-s101|FAIL|exit=1; watchdog=FAIL_LIVENESS_STALL: ROI unfinished; no new logical return/round for 120s (tick/RETRY/REPLAY/LL/failed-SC ignored); workload-hash=True; launch-contract=True|
|short-tc260-dmb-sy-split-ISH-ordinary-2n2s-vanilla-s101|FAIL|exit=1; watchdog=FAIL_LIVENESS_STALL: ROI unfinished; no new logical return/round for 120s (tick/RETRY/REPLAY/LL/failed-SC ignored); workload-hash=True; launch-contract=True|
|short-tc260-dmb-sy-split-ISH-ordinary-8n1s-optimized-s101|FAIL|exit=1; watchdog=FAIL_LIVENESS_STALL: ROI unfinished; no new logical return/round for 120s (tick/RETRY/REPLAY/LL/failed-SC ignored); workload-hash=True; launch-contract=True|
|short-tc260-dmb-sy-split-ISH-ordinary-2n2s-optimized-s101|FAIL|exit=1; watchdog=FAIL_LIVENESS_STALL: ROI unfinished; no new logical return/round for 120s (tick/RETRY/REPLAY/LL/failed-SC ignored); workload-hash=True; launch-contract=True|
|short-tc260-dsb-sy-split-ISH-ordinary-2n2s-vanilla-s101|FAIL|exit=1; watchdog=FAIL_LIVENESS_STALL: ROI unfinished; no new logical return/round for 120s (tick/RETRY/REPLAY/LL/failed-SC ignored); workload-hash=True; launch-contract=True|
|short-tc260-dmb-osh-split-ISH-ordinary-2n2s-vanilla-s101|FAIL|exit=1; watchdog=FAIL_LIVENESS_STALL: ROI unfinished; no new logical return/round for 120s (tick/RETRY/REPLAY/LL/failed-SC ignored); workload-hash=True; launch-contract=True|
|short-tc260-dsb-sy-split-ISH-ordinary-2n2s-optimized-s101|FAIL|exit=1; watchdog=FAIL_LIVENESS_STALL: ROI unfinished; no new logical return/round for 120s (tick/RETRY/REPLAY/LL/failed-SC ignored); workload-hash=True; launch-contract=True|
|short-tc260-dmb-osh-split-ISH-ordinary-2n2s-optimized-s101|FAIL|exit=1; watchdog=FAIL_LIVENESS_STALL: ROI unfinished; no new logical return/round for 120s (tick/RETRY/REPLAY/LL/failed-SC ignored); workload-hash=True; launch-contract=True|
|short-tc260-dsb-osh-split-ISH-ordinary-2n2s-vanilla-s101|FAIL|exit=1; watchdog=FAIL_LIVENESS_STALL: ROI unfinished; no new logical return/round for 120s (tick/RETRY/REPLAY/LL/failed-SC ignored); workload-hash=True; launch-contract=True|
|short-tc260-dsb-osh-split-ISH-ordinary-2n1s-optimized-s101|FAIL|exit=1; watchdog=FAIL_LIVENESS_STALL: ROI unfinished; no new logical return/round for 120s (tick/RETRY/REPLAY/LL/failed-SC ignored); workload-hash=True; launch-contract=True|
|short-tc260-dsb-osh-split-ISH-ordinary-2n2s-optimized-s101|FAIL|exit=1; watchdog=FAIL_LIVENESS_STALL: ROI unfinished; no new logical return/round for 120s (tick/RETRY/REPLAY/LL/failed-SC ignored); workload-hash=True; launch-contract=True|
|short-tc260-dmb-sy-split-ISH-ordinary-2n1s-vanilla-s101|FAIL|exit=1; watchdog=FAIL_LIVENESS_STALL: ROI unfinished; no new logical return/round for 120s (tick/RETRY/REPLAY/LL/failed-SC ignored); workload-hash=True; launch-contract=True|
|short-tc260-dmb-sy-split-ISH-ordinary-2n1s-optimized-s101|FAIL|exit=1; watchdog=FAIL_LIVENESS_STALL: ROI unfinished; no new logical return/round for 120s (tick/RETRY/REPLAY/LL/failed-SC ignored); workload-hash=True; launch-contract=True|
|short-tc260-dmb-osh-split-ISH-ordinary-2n1s-vanilla-s101|FAIL|exit=1; watchdog=FAIL_LIVENESS_STALL: ROI unfinished; no new logical return/round for 120s (tick/RETRY/REPLAY/LL/failed-SC ignored); workload-hash=True; launch-contract=True|
|short-tc260-dsb-sy-split-ISH-ordinary-2n1s-vanilla-s101|FAIL|exit=1; watchdog=FAIL_LIVENESS_STALL: ROI unfinished; no new logical return/round for 120s (tick/RETRY/REPLAY/LL/failed-SC ignored); workload-hash=True; launch-contract=True|
|short-tc260-dmb-osh-split-ISH-ordinary-2n1s-optimized-s101|FAIL|exit=1; watchdog=FAIL_LIVENESS_STALL: ROI unfinished; no new logical return/round for 120s (tick/RETRY/REPLAY/LL/failed-SC ignored); workload-hash=True; launch-contract=True|
|short-tc260-dsb-sy-split-ISH-ordinary-2n1s-optimized-s101|FAIL|exit=1; watchdog=FAIL_LIVENESS_STALL: ROI unfinished; no new logical return/round for 120s (tick/RETRY/REPLAY/LL/failed-SC ignored); workload-hash=True; launch-contract=True|
|short-tc259-dmb-sy-split-ISH-ordinary-2n1s-optimized-s101|ERROR|FileNotFoundError: [Errno 2] No such file or directory: '/work/logs/full-continuation/full609/runs/p1-cfb23c6a0fe49ccd6ced-da354b0ad7/order-check-x7xcrb76'|
|short-tc260-dmb-ish-split-ISH-ordinary-2n1s-vanilla-s101|ERROR|ERROR(tooling): checker stalled/crashed; inconclusive|
|short-tc260-dmb-ish-split-ISH-ordinary-8n1s-vanilla-s101|ERROR|ERROR(tooling): checker stalled/crashed; inconclusive|
|short-tc262-data-reorder-split-ISH-ordinary-2n1s-vanilla-s101|FAIL|MISMATCH: store data reorder injection missing|
|short-tc260-dmb-ish-split-ISH-ordinary-2n1s-optimized-s101|ERROR|ERROR(tooling): checker stalled/crashed; inconclusive|
|short-tc260-dmb-ish-split-ISH-ordinary-8n1s-optimized-s101|ERROR|ERROR(tooling): checker stalled/crashed; inconclusive|
|short-tc262-data-reorder-split-ISH-ordinary-2n1s-optimized-s101|FAIL|MISMATCH: store data reorder injection missing|
|short-tc260-dsb-ish-split-ISH-ordinary-8n1s-vanilla-s101|ERROR|ERROR(tooling): checker stalled/crashed; inconclusive|
|short-tc260-dsb-ish-split-ISH-ordinary-2n1s-vanilla-s101|ERROR|ERROR(tooling): checker stalled/crashed; inconclusive|
|short-tc260-dsb-ish-split-ISH-ordinary-2n1s-optimized-s101|ERROR|ERROR(tooling): checker stalled/crashed; inconclusive|
|short-tc262-ack-loss-split-ISH-ordinary-2n1s-vanilla-s101|FAIL|MISMATCH: late/lost/duplicate ACK injection missing|
|short-tc262-ack-loss-split-ISH-ordinary-8n1s-vanilla-s101|FAIL|MISMATCH: late/lost/duplicate ACK injection missing|
|short-tc264-wide-ISH-wide-ISH-ordinary-2n2s-optimized-s101|ERROR|ERROR(tooling): evidence reader backlog; inconclusive|
|short-tc264-split-ISH-split-ISH-ordinary-2n1s-optimized-s101|ERROR|ERROR(tooling): evidence reader backlog; inconclusive|
|short-tc262-ack-loss-split-ISH-ordinary-2n1s-optimized-s101|FAIL|MISMATCH: late/lost/duplicate ACK injection missing|
|short-tc260-dsb-ish-split-ISH-ordinary-8n1s-optimized-s101|ERROR|ERROR(tooling): checker stalled/crashed; inconclusive|
|short-tc262-ack-loss-split-ISH-ordinary-8n1s-optimized-s101|FAIL|MISMATCH: late/lost/duplicate ACK injection missing|
|short-tc264-wide-ISH-wide-ISH-ordinary-8n1s-vanilla-s101|ERROR|ERROR(tooling): evidence reader backlog; inconclusive|
|short-tc264-wide-ISH-wide-ISH-ordinary-2n1s-vanilla-s101|ERROR|ERROR(tooling): evidence reader backlog; inconclusive|
|short-tc262-data-reorder-split-ISH-ordinary-2n2s-optimized-s101|FAIL|MISMATCH: store data reorder injection missing|
|short-tc262-ack-loss-split-ISH-ordinary-2n2s-vanilla-s101|FAIL|MISMATCH: late/lost/duplicate ACK injection missing|
|short-tc262-ack-loss-split-ISH-ordinary-2n2s-optimized-s101|FAIL|MISMATCH: late/lost/duplicate ACK injection missing|
|short-tc262-data-reorder-split-ISH-ordinary-2n2s-vanilla-s101|FAIL|MISMATCH: store data reorder injection missing|
|short-tc262-data-reorder-split-ISH-ordinary-8n1s-vanilla-s101|FAIL|MISMATCH: store data reorder injection missing|
|short-tc262-data-reorder-split-ISH-ordinary-8n1s-optimized-s101|FAIL|MISMATCH: store data reorder injection missing|
|short-tc260-dmb-ish-split-ISH-ordinary-2n2s-vanilla-s101|TIMEOUT|SIMULATION_TIMEOUT|
|short-tc260-dmb-ish-split-ISH-ordinary-2n2s-optimized-s101|TIMEOUT|SIMULATION_TIMEOUT|
|short-tc260-dsb-ish-split-ISH-ordinary-2n2s-vanilla-s101|TIMEOUT|SIMULATION_TIMEOUT|
|short-tc260-dsb-ish-split-ISH-ordinary-2n2s-optimized-s101|TIMEOUT|SIMULATION_TIMEOUT|
|short-tc264-split-ISH-split-ISH-ordinary-8n1s-optimized-s101|ERROR|ERROR(tooling): evidence reader backlog; inconclusive|
|short-tc264-split-ISH-split-ISH-ordinary-2n1s-vanilla-s101|ERROR|ERROR(tooling): checker stalled/crashed; inconclusive|
|short-tc264-wide-ISH-wide-ISH-ordinary-2n2s-vanilla-s101|ERROR|ERROR(tooling): checker stalled/crashed; inconclusive|
|short-tc264-split-ISH-split-ISH-ordinary-2n2s-vanilla-s101|ERROR|ERROR(tooling): checker stalled/crashed; inconclusive|
|short-tc257-dmb-ish-split-ISH-ordinary-2n2s-optimized-s101|ERROR|FileNotFoundError: [Errno 2] No such file or directory: '/work/logs/full-continuation/full609/runs/p1-f47af9eb6b011e38d328-7298e27ae7/order-check-763vvzdi'|
|short-tc264-split-ISH-split-ISH-ordinary-2n2s-optimized-s101|ERROR|ERROR(tooling): checker stalled/crashed; inconclusive|
|short-tc264-wide-ISH-wide-ISH-ordinary-2n1s-optimized-s101|ERROR|ERROR(tooling): checker stalled/crashed; inconclusive|
|short-tc264-split-ISH-split-ISH-ordinary-8n1s-vanilla-s101|ERROR|ERROR(tooling): checker stalled/crashed; inconclusive|
|short-tc264-wide-ISH-wide-ISH-ordinary-8n1s-optimized-s101|ERROR|ERROR(tooling): checker stalled/crashed; inconclusive|
|short-tc263-acquire-rmw-relay-split-ISH-ordinary-8n1s-vanilla-s101|TIMEOUT|SIMULATION_TIMEOUT|
|short-tc263-acquire-rmw-relay-split-ISH-ordinary-8n1s-optimized-s101|TIMEOUT|SIMULATION_TIMEOUT|

## 独立严格闭合日志复核

|item_id|原状态|复核|秒|
|---|---|---|---:|
|short-tc259-dmb-sy-split-ISH-ordinary-2n1s-optimized-s101|ERROR|PASS|3.572|
|short-tc260-dmb-ish-split-ISH-ordinary-2n1s-vanilla-s101|ERROR|PASS|676.529|
|short-tc260-dmb-ish-split-ISH-ordinary-8n1s-vanilla-s101|ERROR|PASS|771.856|
|short-tc260-dmb-ish-split-ISH-ordinary-2n1s-optimized-s101|ERROR|PASS|675.242|
|short-tc260-dmb-ish-split-ISH-ordinary-8n1s-optimized-s101|ERROR|PASS|775.202|
|short-tc260-dsb-ish-split-ISH-ordinary-8n1s-vanilla-s101|ERROR|PASS|768.991|
|short-tc260-dsb-ish-split-ISH-ordinary-2n1s-vanilla-s101|ERROR|PASS|668.543|
|short-tc260-dsb-ish-split-ISH-ordinary-2n1s-optimized-s101|ERROR|PASS|670.546|
|short-tc264-wide-ISH-wide-ISH-ordinary-2n2s-optimized-s101|FAIL|ERROR|116.374|
|short-tc264-split-ISH-split-ISH-ordinary-2n1s-optimized-s101|FAIL|ERROR|113.276|
|short-tc260-dsb-ish-split-ISH-ordinary-8n1s-optimized-s101|ERROR|PASS|775.857|
|short-tc264-wide-ISH-wide-ISH-ordinary-8n1s-vanilla-s101|FAIL|ERROR|133.071|
|short-tc264-wide-ISH-wide-ISH-ordinary-2n1s-vanilla-s101|FAIL|ERROR|117.004|
|short-tc264-split-ISH-split-ISH-ordinary-8n1s-optimized-s101|FAIL|ERROR|139.598|
|short-tc257-dmb-ish-split-ISH-ordinary-2n2s-optimized-s101|ERROR|PASS|3.573|
|short-tc264-split-ISH-split-ISH-ordinary-2n1s-vanilla-s101|ERROR|ERROR|422.172|
|short-tc264-wide-ISH-wide-ISH-ordinary-2n2s-vanilla-s101|ERROR|ERROR|422.159|
|short-tc264-split-ISH-split-ISH-ordinary-2n2s-vanilla-s101|ERROR|ERROR|422.152|
|short-tc264-split-ISH-split-ISH-ordinary-2n2s-optimized-s101|ERROR|ERROR|421.832|
|short-tc264-wide-ISH-wide-ISH-ordinary-2n1s-optimized-s101|ERROR|ERROR|421.901|
|short-tc264-split-ISH-split-ISH-ordinary-8n1s-vanilla-s101|ERROR|ERROR|422.160|
|short-tc264-wide-ISH-wide-ISH-ordinary-8n1s-optimized-s101|ERROR|ERROR|421.892|
