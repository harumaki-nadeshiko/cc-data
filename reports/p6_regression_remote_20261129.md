# P6 remote regression (matrix09b)

## 结论

远端 `node-6` 上以 `stage3-candidate-09` 重跑了 P6 YCSB matrix09 十格。

- 首轮：**8 PASS / 2 FAIL**
- 两个失败格换 cpuset 独立重跑：**2/2 PASS**
- 有效结果：**10/10 PASS**，但其中两格需要重跑，原始失败保留，不能伪称首轮十格全过。

失败的两格都不是新的 barrier 路径：

- `m09b-2n1s-64tx-on1`：首轮 43204.7s，commits 84（42/42），超时未完成。
- `m09b-8n1s-32tx-on0`：首轮 43209.6s，commits 19，明显资源 starving。

重跑：

- `m09b-rerun-2n1s-64tx-on1`：PASS，9904.3s，128 commits。
- `m09b-rerun-8n1s-32tx-on0`：PASS，21310.9s，256 commits。

首轮失败更像远端 cpuset 争用/慢节点，而不是稳定的协议失败；但要按“重跑通过”记录，不抹掉原始 FAIL。

## 十格结果

|label|首轮|wall s|commits|重跑|
|---|---|---:|---:|---|
|2n1s-64tx-on0|PASS|12922.1|128|—|
|2n1s-64tx-on1|FAIL|43204.7|84|PASS 9904.3s /128|
|2n1s-128tx-on0|PASS|21007.9|256|—|
|2n1s-128tx-on1|PASS|20739.3|256|—|
|2n2s-32tx-on0|PASS|19349.6|64|—|
|2n2s-32tx-on1|PASS|18391.1|64|—|
|4n1s-32tx-on0|PASS|11401.2|128|—|
|4n1s-32tx-on1|PASS|11188.7|128|—|
|8n1s-32tx-on0|FAIL|43209.6|19|PASS 21310.9s /256|
|8n1s-32tx-on1|PASS|19332.2|256|—|

所有 PASS 格的 checks 中：

- `exit_zero`、`ubio_exit`、`node_final`、`global_drained` 为 true；
- `order_drained`、`ubcc_responsibilities_zero`、`queue_empty` 为 true；
- `no_guest_error`、`no_fatal`、`coordinator_exit` 为 true；
- 各节点 commits 达到预期（64/128/32 每节点）。

## 范围

- 使用的是现有 `stage3-candidate-09`（P6 matrix09 输入），不是新的 A barrier 候选。
- 本轮目的：P6 协议/业务回归，不重复验证 A end-barrier；A barrier 的 P0/P1 已单独完成。
- 远端工作目录：
  `/mnt/data-xfs/cgc/cc-ep-remote/p6-ru-fix-20261113/matrix09b-20261129/`
- 原始首轮失败目录保留；重跑使用 `m09b-rerun-*` 新目录。
- 远端 cpuset：
  - 首轮 256–511（8n1s 用 0–31 / 32–63）
  - 重跑 2n64-on1 用 96–127，8n-on0 用 64–95
- 没有修改协议、runner 或 guest；没有 commit。

## 证据

- 本地汇总：`build/tigon/p6_remote_20261129/summary.json`
- 远端首轮：`matrix09b-20261129/jobs/m09b-*`
- 远端重跑：`matrix09b-20261129/jobs/m09b-rerun-*`
