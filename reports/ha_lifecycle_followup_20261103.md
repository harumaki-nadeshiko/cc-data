# HA 生命周期续测（2026-11-03）：未达到 full 启动条件

## 结论

本次未完成用户要求的三个生命周期闭环。pending-ll legacy 2n1s 的 10 轮定向测试
新增 PASS；token 仍发生实际错误写入。migration 已执行目的 CPU 的旧 SC 失败、
fresh LL/SC 成功，但回迁随后发生虚拟地址 0 页表故障。分布式两阶段 drain 尚未实现。
24×10 完整门禁、24×1000 和 205 项 HA full 均未运行。默认生命周期 BLOCKED 未解除。
原报告 TC261 8n1s 1000 轮 PASS 没有被本次重复测试。

## 已修改代码

- `gem5/src/cpu/base.cc:805`：真实迁移后调用 `phase1ContextMigrated`，绑定目的 Sequencer。
- `gem5/src/cpu/o3/cpu.cc:916`、`cpu.hh`：新增迁移后 frontend 重绑定；在实际 drained
  状态下更新 BAC/Fetch 的 PC，防止继续执行目的 spare 的 op11。
- `tests/e2e/test_e2e.py:4359`：恢复 drain 临时激活的 spare 的 suspended 状态；
  不再将迁移后腾空的源 CPU 当作普通 sibling 激活；4464/4479 更新实际 spare 集合。
- `gem5/src/mem/ruby/system/Sequencer.cc:997`：DRAIN_BEGIN 只来自有真实 LL K 的数据 Sequencer，
  排除原 instruction Sequencer 的空身份重复事件。
- `Sequencer.hh:352`、`Sequencer.cc:2549,2568`：保存 LL 的源 CPU/socket；旧 SC 保留该身份，
  同时输出实际 executionCpu/executionSocket。
- `Sequencer.cc:2689`：LL_PENDING 使用与 ISSUE/CLEAR 一致的完整事务身份，明确 installed=0。
- `tests/e2e/memory_order_verify.py:752,845`：按唯一 LL_PENDING 的身份关联逐轮事务，
  要求 ISSUE < PENDING <= CONTROL < CLEAR < LATE_RETURN < OLD_SC，迟到返回必须 installed=0。
  控制前额外 LL 不能直接丢弃：必须具有同身份 ISSUE→RETURN 且在 PENDING 前已安装；
  缺返回、重复 pending、身份错误均拒绝。保留原 release ACK、old/fresh SC、轮数及值检查。
- `tests/e2e/protocol_watchdog.py:545,622`：保存逐轮 check_monitor 拒绝原因；不放松业务进展门禁。
- `scripts/run_ha_full.py:180`：新增 `--lifecycle-gate` 运行完整 24 配置，不做拓扑抽样。
  154 行修正摘要：单项 smoke PASS 不能设置 ha_full_green；必须 full 目录、205 项、正式轮数全通过。
- `tests/e2e/test_memory_order_verify.py`：新增完整 PENDING 及前置 LL 正反例。

## 本地 Docker 构建和单测

全部使用 `ubcc-dev:ubuntu20.04`。gem5 四轮构建成功，日志
`logs/ha-lifecycle-build{,2,3,4}-20261103.log`。最新单测：

- memory_order_verify 37/37 PASS。
- protocol_watchdog 41/41 PASS。
- ha_full 4/4 PASS。

未修改 TEST-ONLY 开关，未执行 commit/push。

## 定向测试结果

全部 2n1s、10 轮；使用历史实测拓扑权重、核预算调度、真实磁盘 scratch、原流式检查配置、
5 秒采样/120 秒停滞门禁。未因内存或预算强杀。PASS 仅摘要/判定；非 PASS 保留 zstd。

|输出目录（logs/ 下）|配置|PASS|FAIL|墙钟秒|
|---|---|---:|---:|---:|
|ha-pending-r1-20261103|pending-ll legacy|1|0|100.247|
|ha-pending-token-r1-20261103|pending-ll token|0|1|96.171|
|ha-migration-r1-20261103|migration legacy|0|1|96.160|
|ha-migration-r2-20261103|migration legacy|0|1|96.171|
|ha-migration-r3-20261103|migration legacy|0|1|96.160|
|ha-migration-r4-20261103|migration legacy|0|1|95.160|
|ha-migration-r5-20261103|migration legacy|0|1|94.158|

累计尝试 PASS=1、FAIL=6、TIMEOUT=0、ERROR=0；这不是完整门禁计数。
每个定向调度峰值并发 1，实测忙核峰值范围 5.101–5.292。
早期两个定向容器曾并行，Docker 配额分别 10 核；本机 32 核。所有本次容器已退出。
这些尝试跨源码版本，不将早期 PASS 当作最终源码的全矩阵资格。

### 当前失败集

1. pending-ll token：round0 LL_PENDING K8/token2 → CLEAR → LATE_LL_RETURN installed=0 → RELEASE_ACK，
   随后实际重新发出 LL K17/token3，OLD_SC_RETURN success=1，写入 65536。
   watchdog 正确拒绝 guest errors。尚未修复重新执行 LL 的执行路径。
2. migration legacy 最新 r5：round0 源 CPU0→目的 CPU3，RESUME；旧 SC 在 CPU3 执行失败，
   fresh LL/SC 在 CPU3 成功写入 1；随后 CPU3→CPU0 回迁触发
   `src/sim/faults.cc:103 Page table fault when accessing virtual address 0`。
   无下一轮 PASS，也未验证 token 或其它拓扑。
3. drain：本次未实施分布式 quiesce/全参与者 DRAIN_END 协议，不能声明已修复。
   原 8n1s round1 后停滞仍是已知阻塞，不能用单进程 drain 收据代替。

## 输出及后续

本地根目录 `/mnt/data2/cgc/cc-ep/logs/`，各目录内
`sample/{manifest,results,summary,scheduler,resources,core-weights}.json`。
注意早期 `ha-pending-r1-20261103` 摘要原版本错误地写 ha_full_green=true，
它仅有 total=1 的 smoke PASS；该汇总逻辑现已修正，历史原文件未改写。

仍需：实现真正分布式 drain；定位 pending-token 的 LL 重执行；修复迁移回程 CPU/上下文状态；
然后跑 24×10 → 24×1000 → 205 full。未启动项没有记成 PASS。
