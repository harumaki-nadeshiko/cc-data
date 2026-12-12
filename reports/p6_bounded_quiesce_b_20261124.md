# Bounded B 实施记录：策略组件已编码，尚未集成/验收

## 续作：接线契约冲突审计（仍未完成生产集成）

本次没有产出b02或新的业务复测。具体不是编译冲突，而是尚缺两个必须实现的
跨层接口，直接接入现有策略会引入新的永久等待：

1. **业务root与wire child不是同一封口边界。** EPBackend.cc:1207–1234在miss
   发出时才创建reqId和PendingReadTxn；UBAdapter.cc:688–694随后将它绑定到已有
   ORDER父。guest exit时尚未到该层的合法尾流可能拥有已登记ORDER父，但没有
   QuiesceIdentity key。当前IdentityLedger:48会将它作为未知新root拒绝。
   必须先实现有界的父→子预登记凭证/源封口，或者在可信父凭证下接纳首次子请求；
   不能简单把所有未知reqId放行，也不能将封口推迟到全局全零再声称满足要求。
2. **Python事件循环不是service-only接口。** gem5/src/python/m5/simulate.py:
   270–271会自动resume全部drained对象；Sequencer.cc:1033/1036的drain推进monitor
   generation，1050–1066的resume也有副作用。反复drain/simulate不能未经验证就
   用作“保留MetaRNF且不恢复新root”的方案。需新增显式service-only契约，并确认
   请求生成源均封口后允许哪些controller继续运行。
3. channel seq/ACK必须由真实接收端/多跳forwarder提供，当前策略输入sent/ack
   没有生产来源。将队列空或PeerExit wall窗口映射到ack会伪造静默证明。

新增`apps/tigon/audit_quiesce_integration.py`只读核对这些源码位置并生成SHA收据，
Docker运行明确退出2（BLOCKED_NOT_INTEGRATED），**不是测试PASS**：
`build/tigon/bounded-quiesce-integration-audit-1795581494126841823/receipt.json`。
该审计不证明故障本身，只固定当前接线缺口。上述问题可经进一步编码解决，不是
证明工程上不可能，也不是Docker/权限不足。用户要求的端到端任务仍未完成。

**任务未完成，不能作为drain修复交付。** 本次实际新增C++策略代码及Docker测试，
但没有将其接入UBIO/gem5/network，没有构建可复测候选，也没有运行要求的业务矩阵。
原a06 post-exit丢Read缺陷仍存在；历史a06/YCSB PASS不能充当本次验收。

## 本次实际代码

* `protocol/BoundedQuiesce.hh`：单固定session/epoch、最多64个peer的固定数组；
  Running→Sealed→Prepared→Authorized→Closed，另有Blocked。
  prepare需要显式Work为空且sent==acknowledged；状态版本或channel水位变化撤销
  prepare；授权后新变化转blocked；全部closeAck后当前record计数退休。
* `protocol/QuiesceIdentity.hh`：有限身份账本，默认4096条，最多64个endpoint。
  精确key包含session/node/socket/kind/reqId/epoch/line；duplicate先于seal/cap
  检查；封口后未知key拒绝。terminal必须配合显式channel退休证明才能删除。
  不保存generation history、不使用TTL。
* `tools/bounded_quiesce_reference_test.cc`：错误epoch十万次、队列满、精确重放、
  epoch不同的新身份、无IO完成、未确认输出、prepare失效及closeAck去重测试。
* `apps/tigon/test_bounded_quiesce.py`：Docker构建、测试及SHA收据。

这些类目前无人调用，不能推导生产结构已受保护。`exactExisting`和channel水位
是待接线的证明输入，不是代码自行构造的证明。IdentityLedger在封口前的退休后
重传还必须经过现有stream retirement水位检查，不能独立作为完整replay账本。
Blocked保留固定peer状态，不允许新epoch复用；恢复/重试轮次接口尚未完成。

## 实际测试收据

标准Docker容器p6-tigon-20261108：
`build/tigon/bounded-quiesce-policy-1795581261448609982/`
包含command.json/build.log/test.log/receipt.json，编译及执行退出0。
**只是policy PASS，不是old-a06 fail/new integrated pass。**

|结构|cap|测试结束current/peak|拒绝覆盖|
|---|---:|---|---|
|Coordinator peer数组|64；fixture配置2|0/2（成功close实例）|100000个错误epoch、错cut、未知root|
|IdentityLedger|4096；fixture容量2|1/2|满队列、封口新root、错误epoch|
|生产UBCC/EP/HomeOrder/H64等|原有上限未更改|本次未采集|未接入新策略，不宣称完成加强|

## 具体未闭合的集成问题

1. `sim_config.py:97`当前执行m5.drain后结束进程；现有
   `Sequencer::phase1DrainArrive:2480–2492`只报告本地完成，UBIO barrier允许
   generation不同、且没有Home/IO快照或channel水位。它不是Bounded B所需的证明。
2. `ubio_main.cc:5284`现有drainBeginSent是map；不能直接沿用为无限轮次quiesce
   history。必须有固定membership/轮次上界和严格重复确认规则。
3. 先“所有本地drain完成才封口”可能依赖仍在远端产生的tail，不能先停服务。
   先“所有root封口”又必须保证split/after/IO因果后继已登记；当前消息协议没有
   统一预登记证明。本次尚未实现这段接口，不能传一个true给exactExisting假装完成。
4. H64/MetaRNF需要继续运行gem5服务事件。尚未建立DrainManager已drained对象可
   继续处理服务、而用户root不会重启的端到端证明；禁止先删gate绕过此问题。
5. transport应用层队列空不等于已交付；多跳channel cut/ACK尚未实装。

这不是Docker/机器不可用造成的外部阻塞，而是本次集成实现尚未完成。不得将其
包装成完整方案已执行，更不能据此生成假的候选SHA、回归结果或关闭许可。

## 门禁状态

|门禁|状态|
|---|---|
|有界策略组件编码/编译/测试|已执行PASS，范围仅如上|
|生产路径封口、Home持续服务、全局关闭|未实现|
|old-fail/new-pass真实Read/Clear/ORDER|未执行|
|唯一候选及UBIO/gem5/guest构建manifest|未生成|
|8n TPC-C32off原失败复测|未执行，缺陷未修复|
|TPC-C2/4/8n on/off、YCSB2/8n|未执行|
|持续故障/H64IO/背压端到端|未执行|

原18/17未复现/未证明修复。未commit/push/reset/checkout，未修改a06冻结产物、
未扩大cap、未修改指定系统服务。下一步必须完成接线与明确服务生命周期，再构建
独立候选；本次未启动任何后台campaign。
