# Phase 1 续作：提交顺序与 TC250（未完成整阶段）

## 本次改动

- `gem5/src/mem/ruby/protocol/chi/ep/EPBackend.hh`：增加 Home 地址提交队列接口及状态。
- `gem5/src/mem/ruby/protocol/chi/ep/EPBackend.cc`：按 `(homeNode, homeSocket, homePa)` 串行化；事务身份包含 source socket；重复入队、非队首完成报错；RubyEP 下记录 STORE-ORDER。
- `gem5/src/mem/ruby/protocol/chi/ep/EPSNFController.cc`：请求接收即登记，数据乱序不改变顺序；UBCC/HA 共用队首门控；持久化完成及 completion 发出后释放。内部 recall publication 不入队，避免阻塞队首所需的 recall。
- `tests/e2e/workloads/e2e_tc250_llsc_remote_write.c`：固定种子序列 250，100000 轮，独立控制行握手建立 LL→远端写→SC，exclusive 区间不调用 syscall。
- `tests/e2e/test_e2e.py`：注册 TC250。
- `tests/e2e/se_primitives_verify.py`：TC250 要求全部 SC 失败，值检查错误数为零。
- `tests/e2e/test_se_primitives_verify.py`：增加错误成功次数/错误值拒绝测试。
- `tests/e2e/verify.py`：记录 TC250 共享校验入口契约。

队列保证 EPBackend 接收顺序，不定义多个 requester 之间的 CPU 全局程序顺序。
尚无乱序数据/背压专项测试证明；不能把 TC249 回归算作 M5 专项验收。

## 构建与产物

所有执行均在 `ubcc-dev:ubuntu20.04`。

```bash
docker run --rm -v "$PWD:$PWD" -w "$PWD" ubcc-dev:ubuntu20.04 bash -lc \
  'scons -C gem5 "$PWD/build/ARM/gem5.opt" -j16'
```

构建日志：`logs/se-phase1-store-order-build.log`，成功。

| 路径 | SHA256 |
|---|---|
| `build/ARM/gem5.opt` | `7153f031987aa11455d87cbe502c4d94497e00c9693fa8fe1fbd6e2c945cc06f` |
| `build/bin/ubio`（原有，未重编） | `638a063e09cd4c5cb3de41813959d0ce9ff31a68938ca36c3e8370ce54b2123e` |
| `build/bin/networksim`（原有，未重编） | `f0d92322bbe5819ba7db3ddbf52d4909be6e49b635621ff671ae5cc2b3c3073f` |

跨机器复用需同步这些产物及当前工作树（含 gem5 子模块内的未提交修改），使用相同镜像和兼容 CPU 架构；仅同步父仓库 Git HEAD 不包含本次修改。上表不是 M1 完成版产物。

## 独立与并行运行

单 TC（HA 添加 `EP_HA_PROFILE=ha-vi`；UBCC 不设置该变量）：

```bash
docker run --rm -v "$PWD:$PWD" -w "$PWD" ubcc-dev:ubuntu20.04 bash -lc '
  export GEM5_BIN="$PWD/build/ARM/gem5.opt" EP_SE_PRIMITIVES=1
  export E2E_RUN_ID="se250_$(date +%s%N)_$$"
  export LOG_BASE="$PWD/logs/$E2E_RUN_ID"
  export E2E_IPC_DIR="$PWD/gem5/shared_ipc/$E2E_RUN_ID"
  TIMEOUT_SEC=600 bash tests/e2e/run_multi.sh --2n1s 250
'
```

两协议独立进程并行，每进程只运行一个 TC；命令可分别在两台机器运行，不指定端口：

```bash
docker run --rm -v "$PWD:$PWD" -w "$PWD" ubcc-dev:ubuntu20.04 bash -lc '
  export GEM5_BIN="$PWD/build/ARM/gem5.opt" EP_SE_PRIMITIVES=1 TIMEOUT_SEC=600
  batch="$(date +%s%N)_$$"
  pids=()
  for profile in ubcc ha-vi; do
    (
      export E2E_RUN_ID="${batch}_${profile}_tc250"
      export LOG_BASE="$PWD/logs/$E2E_RUN_ID"
      export E2E_IPC_DIR="$PWD/gem5/shared_ipc/$E2E_RUN_ID"
      unset EP_HA_PROFILE
      if [ "$profile" = ha-vi ]; then export EP_HA_PROFILE=ha-vi; fi
      bash tests/e2e/run_multi.sh --2n1s 250
    ) &
    pids+=("$!")
  done
  result=0
  for pid in "${pids[@]}"; do wait "$pid" || result=1; done
  exit "$result"
'
```

运行目录均由唯一 run ID 隔离。TC250 在 HA 尚未运行，上述命令是复现入口，不是通过声明。

## 实测

- verifier 单元测试：3/3 通过。
- UBCC TC249：100000 轮通过，`logs/se-order-ub249.log`。
- HA TC249：100000 轮通过，`logs/se-order-ha249.log`。两项同时运行。
- UBCC TC250：90 秒超时，`logs/se-phase1-tc250-runner.log`。没有完整结果，不能证明远端写使 SC 失败；尚未定位是进度慢还是协议停滞。
- 未运行完整套件；未 commit/push。

## 剩余缺口

- M1 未实现：CHI atomic、EP opcode、UBCC/HA Home RMW、幂等重试仍缺失；TC241–248 未注册。未运行 M1 smoke。
- M2 未完成：TC250 缺通过结果及独立因果 trace 校验；TC251/252/254/255 未注册；context switch 清 reservation 未补齐。TC249/253 是上一阶段已有测试。
- M5 已补提交队列，但尚缺专项并发、数据乱序、背压及同地址顺序验证。
- 本次没有修改 UBCCController、HAController 或 HA seam 的原子语义。
