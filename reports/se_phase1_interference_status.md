# Phase 1：LL/SC 干扰测试增量（阶段未完成）

## 本次实现

- TC251：100000 轮；节点0写脏后 LL，节点1读触发 recall，节点0 SC 必须失败。固定序列种子251。
- TC252：100000 轮；LL 后读四条与目标同 L1 set 的冲突行，SC 必须失败。固定序列种子252。
- TC255：100000 轮；8节点，Home=2、初始 owner/远端 writer=1、LL/SC requester=0。固定序列种子255。
- 三项均注册在 test_e2e.py，由 verify.py 调用严格校验；每节点输出结果，检查零错误/零 SC 成功及完整参与者。
- Sequencer 在真实 LL 到 SC 区间记录 eviction/invalidation 回调，每100000对输出一次因果计数。校验器拒绝缺失证据、错误地址、非全部失效、重复结果、缺节点。
- 新的计数和输出受 EP_SE_PRIMITIVES=1 控制，不改变原有锁清除语义。

## 构建与测试

全部执行在 ubcc-dev:ubuntu20.04 内：

```bash
docker run --rm -v "$PWD:$PWD" -w "$PWD" ubcc-dev:ubuntu20.04 bash -lc \
  'scons -C gem5 "$PWD/build/ARM/gem5.opt" -j16'
```

构建通过，日志 `logs/se-interference-build.log`。产物：

| 路径 | SHA256 |
|---|---|
| build/ARM/gem5.opt | 07761d431d1a4b1f28a9008c83e9c67087f5c14ff4e8b2daf8dc446f2231913a |
| build/bin/ubio（未重编） | 638a063e09cd4c5cb3de41813959d0ce9ff31a68938ca36c3e8370ce54b2123e |
| build/bin/networksim（未重编） | f0d92322bbe5819ba7db3ddbf52d4909be6e49b635621ff671ae5cc2b3c3073f |

- verifier 单测5/5通过；TC251/252/255 workload 编译通过。
- UBCC TC251 smoke：180秒超时，未完成验收；没有通过声明。
- EP_SE_PRIMITIVES=0：UBCC/HA TC2 均通过。
- 600秒预算重跑：UBCC/HA TC249、TC253 的独立 verifier 均 PASSED，均100000轮。外层汇总退出1，不能只凭容器退出码认定所有 runner 成功。
- 日志：`logs/seinter_1793078177297473034_*`（初轮），`logs/seinter_reg_1793078545124679012_*`（四项回归）。
- TC252/255 没有运行模拟。未跑完整套件；未提交/推送。

## 单 TC / 两机分片并行

每台机器同步完整工作树（含 gem5 子仓库修改）和上述产物。单 TC：

```bash
docker run --rm -v "$PWD:$PWD" -w "$PWD" ubcc-dev:ubuntu20.04 bash -lc '
  export GEM5_BIN="$PWD/build/ARM/gem5.opt" EP_SE_PRIMITIVES=1
  export EP_HA_PROFILE=ubcc TIMEOUT_SEC=21600
  export E2E_RUN_ID="se251_$(date +%s%N)_$$"
  export LOG_BASE="$PWD/logs/$E2E_RUN_ID"
  export E2E_IPC_DIR="$PWD/gem5/shared_ipc/$E2E_RUN_ID"
  bash tests/e2e/run_multi.sh --2n1s 251
'
```

HA 将 profile 改为 ha-vi；TC252 替换数字；TC255 使用 `--8n1s 255`。
并行命令在本机与远端分别执行，按机器分配修改 spec 列表；每个进程只跑一项，所有路径独立，无固定端口：

```bash
docker run --rm -v "$PWD:$PWD" -w "$PWD" ubcc-dev:ubuntu20.04 bash -lc '
  export GEM5_BIN="$PWD/build/ARM/gem5.opt" EP_SE_PRIMITIVES=1 TIMEOUT_SEC=21600
  batch="$(date +%s%N)_$$"; pids=()
  for spec in ubcc:251:2n1s ha-vi:251:2n1s; do
    (
      IFS=: read -r profile tc topo <<< "$spec"
      export EP_HA_PROFILE="$profile" E2E_RUN_ID="${batch}_${profile}_${tc}"
      export LOG_BASE="$PWD/logs/$E2E_RUN_ID"
      export E2E_IPC_DIR="$PWD/gem5/shared_ipc/$E2E_RUN_ID"
      bash tests/e2e/run_multi.sh --"$topo" "$tc"
    ) & pids+=("$!")
  done
  result=0; for pid in "${pids[@]}"; do wait "$pid" || result=1; done
  exit "$result"
'
```

## 未完成

- M1 全链路未实现：CHI→EP transport、UBCC/HA Home RMW 单点线性化、BUSY/pending 幂等仍缺；未修改两个 Home 控制器，没有原子 smoke。
- TC241–248、TC254 未新增；context switch 清 reservation 未补。
- M5 同址观察/背压队列专项测试未新增。
- TC251/252/255 只是已实现测试和证据校验，不是已通过验收。TC255 尚缺协议侧 Home/owner 身份事件交叉校验。
