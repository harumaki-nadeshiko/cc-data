# pending-ll 2n2s 身份问题定位与复测

本次未完成三项 blocker；24×10、24×1000、205 full 均未启动。

## 原日志明确证明：重复，而非未返回

历史 `logs/ha-pending-six-20261103/sample/runs/`：

- token：`p1-1a70db947e7b7e30e04d-d5279cdaa3`，round1，
  node0/socket0/cpu0/context0/generation23/llK25/line537133056。
  eventSeq34 OLD_SC_RETURN success=0 old=1 new=1；
  eventSeq41 第二条 OLD_SC_RETURN success=1 old=1 new=2。
  中间 fresh LL 被标成 LL_RETURN，沿用 llK25。
- legacy：`p1-85e9e87b9a9e7d73c8de-0d9c13e641`，round1，
  node0/socket0/cpu0/context0/generation24/llK36，同一 line。
  eventSeq42 OLD_SC_RETURN success=0 old=1 new=1；
  eventSeq49 第二条 OLD_SC_RETURN success=1 old=1 new=2。

期望是一个失败 OLD_SC_RETURN 和另一个新 LL K 的成功 FRESH_SC_RETURN。
上述原始证据在 gem5 节点 `.oev.zst` 中，保持原归档未修改。

## 根因与修复

`gem5/src/mem/packet.hh:878` 将 Request 地址作为默认 Packet::id。
`gem5/src/mem/ruby/system/Sequencer.cc:2559` 的 tracePhase1LlIssue
用这个地址做去重，但上一个 LL 返回后没有解除去重记录。Request 分配地址复用时，
新 fresh LL 跳过 llK/generation/fresh 初始化，随后成功 fresh SC 被错标 OLD_SC_RETURN。
此错误不是多 socket 协议独有，但在本次 2n2s 实际出现。

修改 `tracePhase1LlReturn`：返回证据完成后将 `control.llInvoked=0`，
仅对在途 LL 做 Packet 地址去重。未放宽 verifier、未伪造 SC 值或结果。

## 新复测

Docker `ubcc-dev:ubuntu20.04` 构建成功，
`logs/ha-ll-identity-build-20261103.log`。
执行 legacy/token 2n2s ×10 轮、首失败停止：

- legacy FAIL_LIVENESS_STALL。
- token STOPPED（同批首失败停止，不计协议 FAIL 或 PASS）。
- PASS=0、FAIL=1、TIMEOUT=0、ERROR=0、STOPPED=1。

legacy 新 run：`p1-1ac0388b56e4912db7ad-24b1f80ab0`。
watchdog 已严格确认 rounds 0–6，`lifecycle_rejections={}`，business=52。
round6 OLD_SC_RETURN seq117 为失败未写，FRESH_LL_RETURN K119、FRESH_SC_RETURN seq125
成功提交 6→7。原 round1 重复分类已消失，但 7–9 轮未执行完成。
两个节点均有 barrier RELEASE seq8，之后无下一轮生命周期事件；退出快照不齐。
因此不能将证据分类修复说成完整活性修复。

输出 `/mnt/data2/cgc/cc-ep/logs/ha-pending-dual-r2-20261103/`。
仍使用实测核权重、30 核准入、流式配置、5s/120s watchdog、真实磁盘 scratch。
non-PASS 已 zstd；未因内存或预算强杀。单测 memory-order 37/37、watchdog 41/41 PASS。

## 未完成

migration 本次未新增故障栈/页表状态诊断或修复，既有回迁 VA0 故障仍在。
分布式两阶段 drain 尚未实现。默认 24 生命周期 BLOCKED 未解除。
没有 24×10 全绿、24×1000 或 205 full 执行计数；未跑项不记 PASS。
没有 commit/push，没有远端运行。
