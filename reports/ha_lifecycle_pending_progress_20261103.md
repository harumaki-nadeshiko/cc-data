# HA 生命周期继续：pending token 错误写修复，完整门禁仍失败

## 本次修改

`gem5/src/cpu/o3/dyn_inst.cc:427`：outer-order 启用时，LLSC load 使用现有
STRICT_ORDER/non-speculative LSQ 路径。reservation 是架构状态，不允许 LL
越过尚未退休的控制 syscall 获取 Home token，再在 generation 已改变后重新执行。
保留实际 Home reservation、迟到响应不安装、generation、snoop 和 verifier 检查。
没有基于 TC254 round 或预期值强制 SC 失败，没有放宽 TEST-ONLY 开关。

## 结果

- Docker gem5 编译成功：`logs/ha-pending-strict-build-20261103.log`。
- pending-ll token 2n1s，10 轮：**PASS**，101.491 秒。
  输出 `logs/ha-pending-token-r2-20261103/`。
  原旧 SC 写入 65536 的定向复现已通过严格 checker。
- migration legacy 2n1s，10 轮重测：**FAIL**，仍为回迁后虚拟地址 0 页表故障。
  输出 `logs/ha-migration-r6-20261103/`。未进行 migration 修复或宣称通过。
- pending-ll legacy/token × 三拓扑，10 轮，首失败停止：
  **PASS=2、FAIL=2、STOPPED=2、TIMEOUT=0、ERROR=0、BLOCKED=0**。
  输出 `logs/ha-pending-six-20261103/`。
  - legacy 8n1s PASS。
  - token 8n1s PASS。
  - legacy/token 2n2s 均 FAIL_LIVENESS_STALL；business=51，round1 检查原因
    `missing/duplicate causal phase OLD_SC_RETURN`，endpoint exit snapshots 未齐。
  - legacy/token 2n1s 被首失败门禁停止，不记为 PASS 或独立协议 FAIL。
  - 墙钟 383.211 秒；实测忙核峰值 30.029，峰值 5 个并发、28 权重槽。
  - 30 核预算，权重来自先前实测 core-weights.json，不用固定作业数控制准入。

## 单测与约束

本地 Docker `ubcc-dev:ubuntu20.04`：memory-order 37/37、watchdog 41/41、
HA runner 4/4 PASS。真实磁盘 scratch，原 streaming 配置，watchdog 5s/120s。
未因内存/预算终止；PASS 保留 summary/verdict，non-PASS zstd。
没有 commit/push。没有远端运行。

## 未完成

pending-ll 仍有 2n2s 多轮停滞，不能声称第一 blocker 已全拓扑闭环。
migration 回迁故障仍存在。分布式两阶段 drain 尚未实现，未以单进程 drain 冒充。
完整 24×10、24×1000、205 HA full 均未启动，无对应执行计数；默认生命周期 BLOCKED 未解除。
TC256–263 未取得本次 full 通过证据。所有未执行项不记为 PASS。
