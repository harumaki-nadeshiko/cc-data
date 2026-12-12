# P6 liveness 系统审查（2026-11-22，进行中）

## 最终复测收据：a03 4 PASS；a05 3 PASS / 1 非 OOM STALL

**不能验收为全面修好。** 两轮各4个 run 均已结束，无仍运行的业务 run。
最终源码对应 a05；a03 的 PASS 不替代 a05 失败。

|label|commits|wall 秒|采样峰值 GiB|状态|
|---|---|---:|---:|---|
|sysa03-b01-r01-64off|64/64|10036.198|20.819|PASS|
|sysa03-b01-r02-64off|64/64|9875.310|19.228|PASS|
|sysa03-b01-r03-64off|64/64|10206.440|19.315|PASS|
|sysa03-b01-r04-64off|64/64|9794.739|18.579|PASS|
|sysa05-b01-r01-64off|36/26|30898.749|35.174|非 OOM STALL，留证后手工停止|
|sysa05-b01-r02-64off|64/64|10073.315|21.931|PASS|
|sysa05-b01-r03-64off|64/64|9440.294|17.683|PASS|
|sysa05-b01-r04-64off|64/64|9997.009|20.227|PASS|

峰值为 controller 采样最大 current，不冒充内核精确 peak；15秒 attribution 原始
序列及 memory.peak 另行保留。两组最低 MemAvailable 分别909992247296、
920980627456 bytes；PSI some/full avg10 最大均0。7个 PASS 的 result 检查均真，
含自然退出、global drain、ORDER/UBCC、WAL/fsync、ring empty。checker 的
exact_values 仍按既有业务 oracle 解读，不升级为全表字节值证明。

### a05 失败现场及阻塞边界

* r01 commits 在约4761s后不再增加，最后 no_commit≈26112s；不是自然43200s
  timeout，也**不是原18/17**。监控等待调用期间持续自动留证，但没有及时止损，
  实际比所需停滞观察窗口长；该事实不隐瞒、不当作更强的 timeout 证据。
* 最新 home0/1 都有 outstanding=0、atomic_active=0、atomic_waiters=0、
  tokens/turns/continuation credits=0；home order ordinary/clear 均0。
  home0 LL/SC=58328/57309（success57309）、home1=50240/50240，底层操作继续完成。
  gem5 ordinary_pending=24/40，但 order_children/pending_clear 均0。
* 因此这次并非已证实的 claimed orphan、WAITING_CLEAR 或 PDES tick 冻结。
  guest snapshot node0 worker PC0x4ca4ec解析为 `dsm::platform::cas`，LR0x4ca714
  为 `TwoPLPashaMetadataShared::lock`。已定位至业务 metadata latch 重试线索，
  **未证明谁持有 latch、是否遗失 unlock、或何种一致性路径使 CAS 重试**。
  擅自清 latch/释放未知 owner 会破坏数据安全，不能据线索直接改应用锁。
* 已保存15轮capture；最后1795386296。最终补全network/两UBIO/两gem5线程栈
  后枚举精确PID10/12/18/24/30并kill -9，随后ps验证；容器退出，OOMKilled=false。
  未使用pkill/killall，未修改任何禁止操作的系统服务。
* 下一步的具体证据缺口是：从同一冻结snapshot解码两端业务线程栈、metadata字
  与迁移状态，形成唯一 latch owner/等待边及最后写者链。现有home状态不能替代
  该业务因果链，故未追加凭猜测的协议/应用patch。

### 封存

远端：`/mnt/data-xfs/cgc/cc-ep-remote/p6-ru-fix-20261113/systematic-sealed-1795386483/`

已完整回拷轻量封存至：
`build/tigon/existing-sharer-ru-20261113/systematic-sealed-1795386483/`

732个文件SHA在Docker内全部核验通过。封存含逐run result/config/live/PC、
attribution序列、pressure/progress、capture文本/寄存器、停止前后ps/BT；大型
原始memory snapshot仍在远端capture，不删除。逐label权威摘要为 summary.json。
单测/源码增量收据另见 systematic-review-20261122-receipts 与
systematic-tests-1795345959。原 candidate09 与既有 FAIL/PASS 均保留。

以下“运行中/待收据”文字保留为过程记录，由本节最终结果覆盖。

## 续作实际执行（优先于后文早期状态）

### 实现

* Read/Upgrade 的 kind=1/2 ticket 现在绑定 `_fairRequests` 完整描述符。
  `serviceFairRequests` 按 eligible FIFO 主动 replay；请求者重传只去重，
  不抢走已排队 ticket 的调度权。每行每次最多一次 admission，递归调用受 guard
  限制。Upgrade 失去 sharer 时产生 terminal response 并清理 ticket。
  Read split 使用保存的原 wire descriptor，不能把数据请求误当 Upgrade。
* atomic admission/release 消息入口亦执行精确模拟时间 expiry；主循环同 tick
  每 10ms wall 最多运行一次 maintenance，不改变 tick，不按 wall 过期 lease。
* claimed turn 在 wakeup 检查 owner context，发现孤儿明确报
  `ATOMIC-TURN-ORPHAN`，不静默清表。cancel tombstone 有容量限制，ACK retirement
  只回收已退休 cancellation，**不**回收仍活着的 LL reservation。
* grant push retry 覆盖所有 WAITING_CLEAR（包括未 armed 的首次 push），不提交目录；
  response 重试周期仍由模拟时间控制。sender 同步 Clear 后不再访问已失效引用，
  retry 扫描按入口 line 快照避免 callback 使 iterator 失效。
* replayPendingRequesters 使用有限预算；EPBackend fence service 使用入口预算；
  DsmDataStore 保留上一轮的预算和重入保护。

### 确定性收据

`apps/tigon/test_systematic_liveness.sh` 在 Docker 内运行完成，最终收据：
`build/tigon/existing-sharer-ru-20261113/systematic-tests-1795345959/`。

|测试|旧源码|新源码|
|---|---|---|
|ordinary Read 不重传，LL turn 结束后主动生成 grant|candidate09 快照断言 abort 134，精确匹配 grant reqId77 断言|PASS|
|生产 DsmDataStore 同 tick callback 重入/追加|candidate09 快照抛 UNBOUNDED_SAME_TICK_DRAIN，abort134|PASS，一次仅一个 callback|
|Upgrade 排队后失去 sharer 主动拒绝|未独立构造 old-fail|PASS（fixture 显式目录变化，非 E2E）|
|过期非 continuation SC、真实 revoke ACK、duplicate SC|未独立构造 old-fail|PASS；按消息 type 查 AtomicResp|
|cancel/重复 release、LL ACK 后迟到 SC|未独立构造 old-fail|PASS|
|WAITING_CLEAR 不响应|未独立构造 old-fail|PASS，重发且 epoch 不提交|
|双端同 tick 空闲 Port（link10/sync100）|现有 transport 本来就可推进|PASS safe tick1010/1000；不冒充 transport old-fail|
|atomic liveness/RMW、outer order、wire ABI、RU combine/recovery|既有 reference|PASS|

framework `make test` 亦 PASS；其 death-test 子进程的 assertion 输出是预期负例。
新测试 v4 曾错误读取最后一条消息的 union，因它可能是 ReadResp；v5 起改为
校验消息 type、reqId，并先完成真实 Clear/invalidate 才验证 SC。该早期 PASS
不能作为 SC 完成证明，最终脚本使用修正后版本。

### 冻结候选与运行

所有构建均使用指定 build_ru_candidate.py --jobs 4；a01 编译失败（缺 algorithm
头文件）保留。a02/a03/a04/a05 均独立目录，未覆盖 candidate09。

最终 a05 SHA：
* UBIO `e67b384a7c3b62ca6f9ef3bc5a681a22570c4a6b2a9760233501374118781672`
* gem5 `e1e695c6a261b2d25ef79c694305a7b6d57ed14a351dd6cc36c9f445286293b8`

a05 manifest 增列 atomic policy/controller header/framework archive 输入。

a03 4x48G 已实际启动，独立目录/容器/IPC，cpuset0–63分四组，off64/cross100/
phase markers/drain/43200s。约720秒实际 commits 分别 3/1、1/3、2/1、2/2；
**这些不是最终结果**。a03 UBIO SHA为
`12ba55daff5c4fa0d010f2f9b66784e749053477a6f1a7c4482b21060a063fe2`，
gem5为 `ddf3ff06bc8207630dcab385e1c3c685e7a43db00d5fe8d41dbd5b1826bdd8ae`。

最终 a05 已上传并由 `p6-systematic-a05-controller` 等待 a03 终态后启动，
不替换在跑输入、不叠加第二组 4 路。远端 campaign：
`systematic-a03-4way48g-20261122/`、`systematic-a05-4way48g-20261122/`。
每组持续写 status/progress/pressure，run attribution 每15秒写 memory/phase。
首次 controller 因默认 UID 无目录写权限启动失败，保留失败容器，改为显式
root 的新 controller 后四个 run 实际成功启动，不把环境失败计作协议失败。

### 仍需验证

目前没有完成 4x48G 最终收据，不能验收；原18/17未复现。完整 SC claimed-invalid
old-fail、stream retirement 的全部交错以及跨层同步 callback 仍需检查。
framework Port 已有 positive-lookahead 空闲重发机制，本次未伪造其源码缺陷；
UBAdapter 保守等待仍可能被真实 transport/跨层阻塞卡住，需由运行栈证据判断。

## 状态与证据边界

这是新任务的审查记录，不是修复验收。candidate09、原 18/17 和 r2/r3
FAIL 证据均不得覆盖；当前尚未产生新候选或新 4x48GiB 收据。
已阅读任务指定的六份报告，并核对 controller、atomic policy、UBIO drain、
framework Port、isolated gem5 UBAdapter/EPBackend 的相关实现。

## 必须纠正的推断

* `baseEpoch` 在 Read 握手中可能是请求身份；目录提交验证使用 reservedEpoch。
  21780 与 5442 不相等本身不是协议错误（此前诊断报告已明确此区别）。
* `tryPushGrant` 在调用 sender **之前**写 respTick；非零只表示尝试时间，
  不表示数据已交付。零值也可能是 tick=0，不能独立证明丢包位置。
* kind=1 Read **有**消费语句：同身份重传通过 eligible 后调用 begin。
  真正缺口是没有 home-owned 描述符/主动回放保证，而不是绝对没有消费者。
  Upgrade 的 kind=2 存在同类问题，且 not-sharer 终止可能绕过队列清理。
* `AtomicReservation::consume` 删除 lease 后，expiry 不再能回收该 token。
  turn 的所有权不能仅由 ValidatedClaim（是否可成功写入）表达。
* LL 结果 ACK/retire 不等于 LL reservation 结束；不能在 ACK 时无条件释放
  continuation credit，否则正常 LL→SC 的预留能力被破坏。

## 设计约束

1. continuation 接纳时显式记下其所拥有的 turn identity；终止时按精确
   identity 释放，不因 claim invalid 漏释放，也不释放别的 monitor 的 turn。
2. Read、Upgrade、atomic 的 FIFO ticket 与请求 payload owner 分离；每个
   ticket 必须有可执行回放或明确终止清理，不能靠删除 gate 换取假公平。
3. WAITING_CLEAR 的重试保留原 tuple 和数据权威性；不以超时提交或取消。
4. 同 tick maintenance 只能处理已到期/已就绪工作，不能把 wall time
   当 simulated lease elapsed，不能 ++tick 绕过 PDES safe bound。
5. drain/replay 单次调用采用入口快照预算并抑制重入；剩余工作保持原 owner。
6. 先确定性 controller/policy/transport 回归，再新名字构建与独立 4x48G。

## 尚未完成

## 本次已落地的局部改动（尚非完整修复）

* AtomicContext 增加 ownsTurn/ownedTurn，在 continuation 接纳时记录；SC
  commit 按该身份结束 turn，与 claim.valid 分离。仍需完整审计 claimed
  turn 被 expiry 提前释放、其他取消路径及非 continuation 的交错。
* DsmDataStore::drain 增加重入保护、入口 pendingCount 预算和 sequence
  上界；callback 新增工作留给下一次主循环，不丢弃 callback。
* 新增 tools/atomic_turn_owner_test.cc：controller 级过期 SC、不写数据、
  revoke ACK、重复 SC 测试。**该测试中 wakeup expiry 也会释放 turn，
  因此它不是能证明本补丁必要性的 old-fail/new-pass 反例**；不能据此
  宣称已复现或消除 r3 的 17 个 orphan。

Docker `p6-tigon-20261108` 中实际执行：

|项目|结果|容器内收据|
|---|---|---|
|新 controller 测试|最终 PASS|/tmp/atomic_turn_owner_test.log|
|run_ru_combine_test.sh（含 recovery）|退出 0|/tmp/p6-liveness-ru-tests-20261122.log|
|atomic_liveness_reference_test|PASS|工具调用 stdout|
|outer_order_reference_test|PASS|工具调用 stdout|

新测试最初两次失败分别为 fixture 未设置 atomic version=2，以及 fixture
未应答真实 revoke；均修正 fixture，未删除 success/didWrite/数据断言。

尚未完成普通 Read/Upgrade FIFO owner 修复、Clear 生命周期闭合、PDES
跨组件进展证明、drain 定向测试与 UBIO 整体编译。未启动 build_ru_candidate，
未生成新 SHA，未启动 4x48G，也未复现原 18/17。此交付只能算部分工作，
不能作为用户要求的完整修复或验收。
