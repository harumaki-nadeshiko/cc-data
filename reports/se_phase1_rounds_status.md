# Phase 1 轮数配置与实测（2026-10-27，部分交付）

## 参数

`EP_SE_TEST_ROUNDS`：十进制整数 1–1000000，无前导零。未设置时
TC250/251/252/255 为 5000，TC249/253 为 100000；正式运行设为 100000。
两个编译入口将参数写入 `SE_ROUNDS`，verifier 要求结果轮数严格相等。
TC250 仍要求 successes=0、errors=0；TC251/252/255 额外要求每轮因果证据。
Sequencer 证据输出周期同步读取参数，未设置时每 5000 对输出一次。
离线校验非默认轮数日志时也必须设置相同环境变量。

## 构建及验证命令

以下命令均在仓库根目录执行，仅 Docker 内构建、测试、模拟：

```bash
docker run --rm -v "$PWD:$PWD" -w "$PWD" ubcc-dev:ubuntu20.04 bash -lc '
  scons -C gem5 "$PWD/build/ARM/gem5.opt" -j16
  sha256sum build/ARM/gem5.opt
  python3 -m unittest discover -s tests/e2e -p test_se_primitives_verify.py -v
'
```

二进制 `build/ARM/gem5.opt` SHA256：
`ee53ce82d5b9582d8e7b079a8ed3c717ed44b62b25a721489479b348c66737ab`。
构建日志：`logs/se-rounds-build.log`。

单项 smoke 的实际配置如下（250/251 分别执行；5000 轮运行不设置轮数参数）：

```bash
docker run --rm -v "$PWD:$PWD" -w "$PWD" ubcc-dev:ubuntu20.04 bash -lc '
  export GEM5_BIN="$PWD/build/ARM/gem5.opt" EP_SE_PRIMITIVES=1
  export EP_SE_TEST_ROUNDS=17 TIMEOUT_SEC=180
  export E2E_RUN_ID=se_rounds_250_small
  export LOG_BASE="$PWD/logs/$E2E_RUN_ID"
  export E2E_IPC_DIR="$PWD/gem5/shared_ipc/$E2E_RUN_ID"
  bash tests/e2e/run_multi.sh --2n1s 250
'
```

回归在同样 Docker 包装内，不设置 `EP_SE_TEST_ROUNDS`：
`EP_SE_PRIMITIVES=1 bash tests/e2e/run_multi.sh --2n1s 249 253`；
flag-off：`EP_SE_PRIMITIVES=0 bash tests/e2e/run_multi.sh --2n1s 2`。
HA 增加 `EP_HA_PROFILE=ha-vi`，UBCC 不设置该变量。
两协议分别使用 `E2E_RUN_ID=se_rounds_ubcc` / `se_rounds_ha-vi`，
LOG_BASE、E2E_IPC_DIR 按上例派生；TIMEOUT_SEC=600。

## 实测

- verifier 单元测试 6/6 通过，包含默认值、覆盖、非法输入、严格轮数、错误结果及因果证据拒绝。
- TC249：UBCC/HA 均通过，分别 100000 轮。
- TC253：UBCC/HA 均通过，分别 100000 轮。
- TC2：EP_SE_PRIMITIVES=0，UBCC/HA 均通过。
- TC250：默认 5000 轮运行 600 秒超时；17 轮 smoke 通过，successes=0、errors=0。
- TC251：17 轮失败，请求者 successes=17、errors=34；远端 errors=0。
  实际证据为 cpu=1、pairs=17、invalidated=0、failed=2；尚未定位 workload 与
  Sequencer 计数差异及 requester CPU 编号问题，不能放宽 verifier 使其通过。
- TC252/255：本次未模拟。

日志：`logs/se-rounds-{ubcc,ha-vi}-{reg,off}.log`、
`logs/se-rounds-250.log`、`logs/se-rounds-{250,251}-small.log`；
详细节点结果在对应 `logs/se_rounds_*` 目录。

## 未完成

M1 未实施：UBCC Home CAS/fetch_add、CHI→EP wire 操作、单点线性化和重试幂等，
TC241/242 尚未实现或 smoke。HA parity 与 TC243–248 未开展。
TC254 context-switch/drain 测试、M5 同地址观察顺序与背压专项测试未实施。
没有提交或推送 Git；保留已有工作区修改。
