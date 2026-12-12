# HA pending-ll：barrier 停点进一步定位，尚未修复

本次未达到 24×10 → 24×1000 → 205 full 启动条件。没有声称架构不可行。

## 新证据纠正原停点描述

输出 `logs/ha-pending-dual-r5-20261103/sample/runs/p1-9dda864537359cb00aab-64d23b0e59/`。
新增 `gem5/src/sim/sync_wait.cc` 的 TC254 专用 LIFECYCLE-BARRIER 日志，
记录实际 cpu/context/mask/generation/waiting/expected/tick，不改变 verifier。

node1 的压缩 gem5 证据：

- release seq8，generation8，waiting=2/expected=2，tick52037500。
- CPU0/context0 和 CPU2/context2 都到达 generation9，tick52061000，waiting=2。
- 随后的第二条 seq8 是旧 release：generation9，tick52257500。

node0 的压缩 gem5 证据：

- release seq8，generation8，waiting=2/expected=2，tick51622500。
- 第二条 seq8 到达时 generation9、waiting=0、expected=0，tick51847500。
- CPU0/context0 已到达 generation9，tick52673500，waiting=1/expected=2。
- **CPU2/context2 没有到达 generation9。**

因此不是两节点都停在 seq8 release，也不是 coordinator 缺少 seq8。
当前 barrier 在 mask15/generation9 等待 node0 CPU2；node1 两个 participant 已到齐。
CPU0 已进入下一次 barrier，说明“没有下一轮生命周期日志”不能单独证明 guest 没继续。
下一步必须追踪 node0 CPU2 的 PC/前端/状态及 guest 分支，不能再只修改 release generation。

## 尝试及处理

- r3：尝试先 suspend 再发送 arrival，排查 send 回调重入导致丢失 activate。
  legacy 2n2s 10轮仍 FAIL_LIVENESS_STALL，token 同批 STOPPED。
- r4：尝试同 tick 激活且 tickEvent 未调度时唤醒 O3；仍 legacy FAIL、token STOPPED。
- r5：加入上述详细诊断，legacy 单项仍 FAIL。
- 两个行为性尝试未解决问题，**均已撤回**；保留诊断日志。最终源码撤回后未重建，
  当前磁盘 gem5 二进制属于 r5 实验版本，后续复测前必须重新 Docker 构建。

编译和仿真全部在本地 Docker ubcc-dev:ubuntu20.04 中；30核预算、实测拓扑权重、
真实磁盘 scratch、原流式检查、watchdog 5s/120s。没有因内存/预算终止。
non-PASS 按既有执行器 zstd 归档，未提交或推送。

## 未完成

migration 未新增故障栈/页表诊断，回迁 VA0 故障仍待修复。
分布式 drain 协议未实现；没有用单进程 m5.drain 冒充分布式收据。
没有 2n2s legacy/token 10轮 PASS，没有完整24×10、24×1000或205 full 结果。
默认生命周期 BLOCKED 未解除；未运行项不记 PASS。

本地输出：`/mnt/data2/cgc/cc-ep/logs/ha-pending-dual-r{3,4,5}-20261103/`。
