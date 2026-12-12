# TC264 八项截断证据重跑：smoke gate 已关闭

## 结论

- 指定八项全部 **PASS**，八份证据全部完整且已完成严格判定。
- smoke 总集合 **93/93 PASS**：历史 80 PASS＋已有完整证据的 5 项 streaming PASS＋本轮 8 PASS。
- 剩余非 PASS：**0**。`smoke_gate_pass=true`，`smoke_gate_closed=true`。
- 既有结果、manifest、verdict 及五项 streaming 收据 SHA256 前后相同，没有修改已有 PASS 项。
- 没有 Git commit/push，没有启动 full609。

## 运行合同

- 全部构建、自验、模拟和校验均在远端 Docker `ubcc-dev:ubuntu20.04` 内执行。
- 8 jobs、384 slots，八项同时启动；实际槽需求 82，启动时间差 0.000308 秒。
- UBCC、seed=101、1000 rounds；四个执行阶段为同一 O3 六指令 precheck、ISH、OSH、SY；三个测量 scope 各 1000 轮，总计 3000 轮。没有把 scope 数量改为四个，也没有修改冻结 workload/verifier 合同。
- watchdog 采样 5 秒、协议停滞门限 120 秒，八项全部 `PASS_WATCHDOG`。
- `/work` 和 `/ipc` 均绑定真实 XFS 磁盘 `/dev/md0`；checker/SQLite/TMPDIR scratch 全在真实磁盘，没有 tmpfs scratch。
- streaming checker 由 `scripts/build_streaming_checker.sh` 构建；`tests/e2e/verify.py` 使用默认 TC264 streaming 分支，没有使用 `--full-history`。
- streaming suite **9/9 PASS**，11.256 秒；包含 full/streaming 正负例等价与有界内存测试。

## 逐项结果

表中名称省略共同前缀 `short-tc264-` 和后缀 `-s101`。

| item | 状态 | checker 时间（秒） | checker 峰值 RSS（MiB） | 非 PASS 原因 |
|---|---|---:|---:|---|
| split-ISH-split-ISH-ordinary-2n1s-vanilla | PASS | 529.327 | 21.117 | — |
| split-ISH-split-ISH-ordinary-2n2s-vanilla | PASS | 511.506 | 22.836 | — |
| split-ISH-split-ISH-ordinary-2n2s-optimized | PASS | 544.457 | 21.938 | — |
| split-ISH-split-ISH-ordinary-8n1s-vanilla | PASS | 545.288 | 32.926 | — |
| split-ISH-split-ISH-ordinary-8n1s-optimized | PASS | 552.966 | 33.039 | — |
| wide-ISH-wide-ISH-ordinary-2n1s-vanilla | PASS | 517.275 | 20.711 | — |
| wide-ISH-wide-ISH-ordinary-2n2s-optimized | PASS | 517.531 | 22.133 | — |
| wide-ISH-wide-ISH-ordinary-8n1s-vanilla | PASS | 515.874 | 33.113 | — |

时间包含 streaming native 全量解码、SHA256/长度、fence 检查和原 Python metadata/终态验证；gzip→zstd 预处理单独记账，没有混入 checker 时间。RSS 使用前端和 native 子进程高水位的较大值。

## 证据关闭、完整性与保留策略

- 八项均走正常端点退出→pipe EOF→sink `Z_FINISH` / 原生 writer `gzclose`→watchdog 完整消费→gzip 全量解码→zstd 转换→streaming 严格判定。
- 八项全部 managed child exit code=0；最终精确进程清查无残留。
- gzip 流全部读到 CRC/ISIZE 尾标记，zstd 全部重新解码并核对 SHA256/字节数；streaming 再核对所有 archive 的 SHA256/字节数，八项 `archives_verified=true`。
- 本轮 **没有再次截断证据**。无异常 stop path，无 SIGKILL，无内存停机；常规 EXIT 清理收据的 `events=[]`、`remaining_pids=[]`。
- 容器 `tc264-r8-streaming-20261102` 正常退出：`ExitCode=0`、`OOMKilled=false`。
- PASS 每个 run 仅保留 `summary.json`、`verdict.json`，checker 统计、完整性、身份、watchdog 和严格 verdict 收据嵌入 verdict；本轮 raw/evidence、guest 输出、临时 scratch、各 run 的生成启动文件已删除。
- 本轮无非 PASS，故没有新增非 PASS 日志归档；旧截断证据和旧收据保持原样，没有修补 gzip EOF 或覆盖旧 ERROR。

## 远端输出

`cgc@10.129.163.38:/mnt/data-xfs/cgc/cc-ep-remote/remaining-design-smoke-20261101/logs/tc264-truncated-rerun-streaming-20261102/`

关键文件：

- `final-gate.json` / `summary.json`：93/93 PASS、gate closed、八项完整且已判定。
- `results.json` / `results.tsv`：完整 93 项合并账本，保留历史身份。
- `rerun-results.json` / `rerun-results.tsv`：本轮八项逐项结果。
- `closure-audit.json`：gzip/zstd 完整性、每项 retained files、正常停止路径与零残留审计。
- `prior-receipts-hashes.json`：历史收据不变性基线。
- `build.json`、`manifest.json`、`scope.json`、`run_multi.streaming.sh`：本轮身份、合同和不改 verifier 语义的运行覆盖脚本。

## SHA256

```text
1b05ad6d567e92a7ef049a6537d3ef1005173c0c0dd51f7258c77574730f30be  build/ARM/gem5.opt
3d690155935bd57a9a594c78494470e2cce622d9a2b272118f36dd4c07ba308c  build/bin/ubio
94f3e65cb2ce20257611eab1cff2b4f80d7ef70e10b1a0f5af2ec6367d401b89  build/bin/networksim
ee203c5f325fd320f328bf5e009556887f6c05619772e5bc6a071719a8bd1a13  build/bin/barrier_manager
4d190123bd6691b9ed96e799c080ecd41743e7a36c03f33211a6d3398f67fd0c  build/streaming_order_checker
eede5ebdb52316132e51265dc52231843f78c7c6d5381c550ac1c5cecc387bfe  tools/streaming_order_checker.cc
7c7458cd8aca6d28b251377cd5b89ffd7d5ada2261e2247cae46d8f1d366be84  scripts/check_streaming_order.py
ef898a3ce843661f73178b8c1ff6ee74f44a5237ecbf52e97866330488c455b4  tests/e2e/verify.py
```

本轮起始 source snapshot：`e0ce73452a0ebde470edcbce25f8c683c57ef95a76cba04d650e3a3fc5a442a2`。运行前后全部冻结构建产物 SHA256 一致。
