# P6 candidate09：第二轮 4 路 48GiB 复现测试

## 结论

**没有复现原始的 `2n1s 64tx off 18/17` 签名。**

本批 4 个独立 run 中：

- 2 个 **PASS 64/64**：`r01`、`r04`，自然退出并完成 drain。
- 2 个出现**非 OOM 的 commit livelock**：`r02` 停在 `40/39`，`r03` 停在 `3/7`。
- 两个停滞 run 的 gem5/UBIO 进程仍为 `R`，tick/insts 继续增长，但长时间没有新提交；不是冻结，也不是 OOM。
- 在保存 3 次/5 次现场快照、进程清单和精确 PID 后，手工终止了 `r02`、`r03`。因此它们是 **manual-stop stall**，不是 harness 自然 timeout 的 FAIL，也不能伪装成 `18/17`。

这说明同一冻结 candidate09 在第二轮 4 路 48GiB 下出现了**另一类/多类活性故障**，且比首轮 4/4 PASS 更严重。原始 `18/17` 仍保留为未复现。

## 运行配置

全部 run：

- candidate09 `stage3-candidate-09`
- 2n1s、YCSB 64tx/node、`ru_combine=0`、`cross=100`
- phase-markers、drain、timeout 43200
- 每 run cap 48GiB，4 路，总 cap 206.5GiB
- cpuset 0–15 / 16–31 / 32–47 / 48–63
- 冻结 SHA：
  - gem5 `17e06989cc86b7f3d964d96a69629f4386588e523f849fe5eb078da0495cd253`
  - UBIO `4f2fc05fad59395ae3124f5c70d8c9c0da52d832ce9907f16150b22f05bdba2c`
  - guest `4bfa44e8b3e635b7ff6451cccc3c1960d0f95e28f52baea9146bcc7384314b0c`

## 结果

| label | cpuset | commits | wall秒 | no-commit秒 | 峰值GiB | 结果 |
|---|---|---|---:|---:|---:|---|
| `ua09r2-b01-r01-64off` | 0–15 | 64/64 | 10624.7 | 818 | 19.888 | PASS |
| `ua09r2-b01-r02-64off` | 16–31 | 40/39 | 10904.8 | 4501 | 10.616 | STALL，手工停止 |
| `ua09r2-b01-r03-64off` | 32–47 | 3/7 | 10904.4 | 9643 | 12.269 | STALL，手工停止 |
| `ua09r2-b01-r04-64off` | 48–63 | 64/64 | 10619.3 | 835 | 21.020 | PASS |

两个 PASS 的 `result.json` 均显示：

- `passed=true`
- 4 个模拟进程自然 exit=0
- `global_drained=true`
- `drain_once=true`
- `exact_values=true`
- 双方 `commit=64`
- 所有 UBCC responsibilities 为 0

两个停滞 run：

- `r02`：最后观测 `40/39`；`no_commit_seconds≈4501`；`no_tick_inst_seconds≈37`。
- `r03`：最后观测 `3/7`；`no_commit_seconds≈9643`；`no_tick_inst_seconds≈90`。
- 两者容器 `OOMKilled=false`，exit=247（手工 kill 后 runner 退出），不是 OOM。
- 宿主最低 `MemAvailable≈769.8GiB`，PSI some/full 最大值均为 0，未触发内存压力保护。
- 未修改/重启 gunicorn、lab-web、`user@1006`、systemd/oomd。

## 停滞现场

### r02：`40/39`

最新捕获约在 `1794996939`：

- `ubio-1`：`outstanding=1`、`resident_waiters=0`、`pending_requesters=0`
- home 1：`ordinary_pending=1`、`clear_pending=1`、`order_retained=1`、`oldest_order_age=4548510`
- 进程仍为 `R`；没有 OOM；tick 继续推进
- 看起来停在 **普通请求 + Clear/order 责任未完成** 的路径，不是原始 existing-sharer RU 的 `18/17` 形态

### r03：`3/7`

最新捕获约在 `1794995437`：

- 两个 home 都出现 `atomic_result_ack_pending=1`
- node0：`atomic_tokens=1`、`atomic_turns=1`、`atomic_continuation_credits=1`
- `outstanding=0`、`resident_waiters=0`、`pending_requesters=0`
- `order_retained=2`（node0）/`1`（node1）
- 进程仍为 `R`；没有 OOM；tick 继续推进
- 更像是 **atomic result ack / continuation credit / order retained** 路径未闭合，而非 data-bearing ReadUnique 的 existing-sharer 重试

这两个现场提示至少存在两类独立或相邻的活性问题；目前不能把它们宣称为原始 `18/17` 的同根因复现。

## 证据

远端根：

```text
/mnt/data-xfs/cgc/cc-ep-remote/p6-ru-fix-20261113/until-fail09-4way48g-r2/
```

关键文件：

```text
status.json
complete.json                 # FIRST_FAIL
first-fail.json
host-pressure.json
pressure.jsonl
ua09r2-b01-r02-64off/captures/1794993301/...  # COMMIT_LIVELOCK
ua09r2-b01-r03-64off/captures/1794988159/...  # COMMIT_LIVELOCK
ua09r2-b01-r03-64off/captures/1794995437/...  # 最后一次快照
ua09r2-b01-r0{2,3}-64off/manual-stall.ps.txt
```

两个 PASS 的真实收据：

```text
ua09r2-b01-r01-64off/build/tigon/sim-*/result.json
ua09r2-b01-r04-64off/build/tigon/sim-*/result.json
```

本地已回拷轻量现场（状态、压力、进程清单、capture 文本，不含大二进制快照）：

```text
build/tigon/existing-sharer-ru-20261113/until-fail09-4way48g-r2-receipts/
```

手工停止只使用了容器内精确 PID：

```text
10 networksim, 12/18 ubio, 24/30 gem5, 9 run_sim.py
```

未使用 `pkill -f`/`killall`，未停止其他服务的进程。

## 下一步

1. 不再把这个批次叫 `18/17` 复现；它是 **新一批非 OOM commit livelock**。
2. 先分析 `r02` 的 Clear/order ack 和 `r03` 的 atomic result ack/continuation credit，判断是否共享同一责任泄漏。
3. 用隔离诊断构建做针对性追踪；不要先扩大 cap，也不要用 PASS 数据覆盖这两个停滞现场。
4. 如果需要自然 timeout 的 `18/17` 证据，仍需单独跑满 43200s；本批是人工止损，不能替代。
