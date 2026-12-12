# Session B 接替审计（2026-11-03）

## 基线与结论

审计先于代码修改。主仓库 HEAD `c7253b21f5`，45 个 tracked 文件有差异，
gem5 子仓库 63 个 tracked 文件有差异；另有大量历史 untracked 文件。
这些差异混合了多轮 atomic/order/UBCC/交付物工作，不能全部归属 Session B，
也不能整文件 reset。未 commit/push。

已阅读四份指定报告及 `ha_lifecycle_pending_progress_20261103.md`。
指定报告早于最后实验：`logs/ha-24x10-20261103/summary.tsv` 有 9 个 PASS，
停在 migration legacy 2n2s。migration token 2n1s 的 verify_tc254.log 为严格 PASS，
watchdog 确认 0–9 轮、无 lifecycle_rejections、终态责任清零。
`logs/ha-quick-pending-ll-token-2n2s-20261103/` 也已有 10 轮严格 PASS。
它们是历史定向证据，不是当前统一构建 epoch 的完整门禁。

## keep / revert / rework

|范围|决定|理由|
|---|---|---|
|dyn_inst 的非推测 LL、迟到返回 generation 校验|keep|防止旧 LL 跨控制 syscall 重执行并重装 monitor；实际值/SC 检查保留|
|ThreadContext 生命周期 clear 的 noSquashFromTC|keep|清 monitor 不应重放被持有的 LL|
|Sequencer LL_PENDING 身份、在途 Packet 去重释放、old/fresh 分类|keep|Request 地址复用已有重复 OLD_SC 证据|
|BaseCPU 同模型 drained migration、独立端口、上下文/Sequencer/PC 重绑定|keep，复测|最新 legacy/token 2n1s 已越过历史回迁 VA0|
|O3 suspend/activate 的无条件 BAC/Fetch 状态改写|rework 候选，先复现当前版本|影响所有 barrier；不能只按旧报告推断当前仍失败|
|migration spare 直接清 ROB 后 halt|rework|需真实 drain 后正常清理，不能靠容器清空替代完整流水线退出|
|halted CPU BAC/Fetch/IEW 空队列终态|keep|保留真实空队列断言，解决 cold drain|
|sync_wait mask/代数/诊断|keep|不能以修改 release generation 掩盖未到场 worker|
|分布式 drain 实验执行路径|revert 到显式 local scope|只有 gem5 plane arrival，缺外部 Home/EP/transport 一致 quiesce；本地 DRAIN_END 不代表全局|
|HA publication 重检查、queued owner Home-memory fallback|keep，参考测试复查|TC261 1000 轮历史 PASS；fallback 依赖 persist-before-grant|
|真实 workload、严格 causal/round/value/endpoint verifier|keep|不放宽门禁|
|run_ha_full 24 配置、磁盘 scratch、实测 core-budget、full-green|keep / rework|明确 local scope 和完整阶段资格|
|其余历史 atomic/order/UBCC、文档与交付物|keep|没有依据进行整文件回滚|

## barrier 新定位

`logs/ha-pending-debug-r6-20261103/gem5_tc254_node0/stderr.log:10435–10517`
显示 CPU2 在 generation8 release 后继续执行并在 tick51775500 halt，
CPU0 此时只完成 round6，随后进入 generation9。不是纯 fetch 未唤醒。
旧版本 cold drain 会临时激活 barrier waiter；应检查临时激活/恢复状态和
post-SVC drain 边界，而不是再修改 barrier release generation。

## 远端 26 项 TEST-ONLY 修复方案

1. TC260：同一注入 epoch 的 target-selected、fence-wait、observer-return、
   release/consume 构成成功条件，删除内部墙钟 deadline 判失败。外部 watchdog
   仍按业务/责任状态识别停滞，tick 增长不算进展。
2. TC262 ack-loss：HA 必须从真实已完成事务缓存完整 Clear 请求/响应身份；
   重放走原传输和终态回执，不造成功 receipt。
3. TC262 queue/data：将真实 admission/reject/retry/maxDepth/独立行完成事件
   接入 HA 路径与 SUMMARY；维持 TEST-ONLY 门控和严格 verifier。

## 执行约束

Docker `ubcc-dev:ubuntu20.04`；真实磁盘 scratch；核预算只控制准入；
不因内存/预算强杀。停进程先枚举 ps，再按精确 PID 操作并复查。
顺序为定向定位、24×10、24×1000、HA full；未运行不能计 PASS。

## 当前基线复测

Docker 重建日志 `logs/ha-audit-build-20261103.log`。
`logs/ha-audit-pending-20261103/`：pending-ll legacy/token 2n2s 各 10 轮 PASS。
`logs/ha-audit-24x10-20261103/`：24/24 PASS、无 FAIL/ERROR/TIMEOUT，
1125.75 秒，peak_slots=30，真实磁盘 checker scratch，clean shutdown。
这证明后续 Session B 修改已覆盖旧 gen9/VA0 失败；通用 O3 前端行为本次不再
做未经复现支持的修改。原 ROB 清空式 spare halt 仍是需独立重构的技术债，
不能把此审计建议描述成已实施。24×10 使用注入补丁前冻结二进制，
最终 TEST-ONLY 补丁后需要重新过门禁。

## TEST-ONLY 第一轮实现与证据

- 删除 EP/Home delivery 内部墙钟 deadline；保留 epoch、cut、observer-return、
  实际本地 delay 和 terminal consume 门槛，外部协议 watchdog 仍负责停滞判定。
- HA InvalidateReq 发出时绑定真实 Home 内部 fanout ID；permission response
  仅在实际 invalidation 完成后给 requester 对应因果子责任的完成证明。
- 显式 TEST-ONLY Clear 子责任在 HA permission admission 时注册，真实 InstallAck
  被 Home 接收后缓存精确 receipt；requester 收到 install confirmation 才发 Clear。
  Clear 只确认已完成 install，不授权、不写数据。Home receipt 按 line/src/socket/reqId
  有界保存，迟到重传经过真实端口且检查 epoch/session/generation/orderSeq。
- HA 每次 store 都有 permission，故不错误调用 UBCC-only cached-store replay。
  queue publication hold 改为等真实满队列拒绝；TEST-ONLY TC262 ledger 留足
  独立请求余量，实际 ADMIT/DATA/APPLY/COMPLETE 和 SUMMARY 仍由原 verifier 检查。
- 构建：`logs/ha-audit-injection-build-20261103.log`、
  `logs/ha-audit-injection-ubio-20261103.log` 成功。
- 单测 50/50 PASS（Docker 中 taskset 单核）。多核 mold 在 verifier 设置的
  RLIMIT_AS 继承下报 bad_alloc；这是链接器工具失败，未停仿真、未放宽 verifier。
- `logs/ha-audit-injection-smoke-20261103/`：TC260 dsb-sy 与 TC262 三变体，
  2n1s 各 2 轮，4/4 严格 PASS。该轮 telemetry 曾因 PASS 删除目录竞态退出，
  `smoke_resources.py` 已修复目录遍历；不将该轮 telemetry 当完整资源证明。
- `logs/ha-audit-injection-matrix-20261103/` 正在跑全部 TC260/262 的 27 配置。
