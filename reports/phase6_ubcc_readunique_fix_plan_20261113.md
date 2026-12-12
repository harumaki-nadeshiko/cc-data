# P6 existing-sharer RU 修复与可靠恢复计划（修订审阅稿）

仅设计，不实施、不commit。撤销旧稿的TerminalReject→进程FAIL方案；可恢复RU始终保留父责任并推进恢复。

## 1. 修复目标

使existing-sharer缺数据RU在rucomb开/关、驱逐交错及消息故障下，保持原事务并最终完成，且任何恢复都不依赖进程退出或重启。

## 2. 可靠性不变量

- **At-most-once commit**：完整身份`K={session,homeNode,homeSocket,requesterNode,sourceSocket,line,opKind,reqId,baseEpoch}`不变；同K重传只重放阶段/结果，不重复目录提交、WAL提交或CPU完成。
- **父责任守恒**：原ORDER、CHI请求、应用锁及事务状态在RU恢复期间保留；子请求结束不等于父请求结束。只有数据、权限、本地发布和必要ack均完成才退休父责任。
- **数据/权限分离**：Shared snapshot不是write许可；UpgradeAck不是数据；数据版本被撤销后必须重新取数。
- **明确所有者**：home创建waiter/invalidate就负责登记、fanout、ack、状态改变唤醒和可靠输出；EP负责父子映射、重试与本地完成。
- **依赖守恒**：dirty数据可见与ownership交回先于后继RU准入；未知after不当作完成。
- **重复/迟到隔离**：响应按K、父ID、phaseGeneration、阶段匹配；旧阶段回复只能查询/重放对应终态，不能满足新阶段。
- **超时不取消责任**：有限重试预算耗尽进入可恢复阻塞态、报告身份并降频查询；不得清pending、丢锁、丢WAL或停止run。
- **版本兼容**：能力不匹配走双方已有的legacy split或等待兼容路径；不能把未知状态码当成功。
- clean shared可静默丢弃；clean owner必须交回/转移ownership；dirty必须交回数据和ownership。sharer bit不是data-present证明。

## 3. 状态机与责任归属

### 3.1 父RU状态机

```text
NEW
 ├─有同PA前驱───────────────> WAIT_AFTER
 └─无前驱───────────────────> WAIT_ADMISSION
WAIT_AFTER --前驱完成证明----> WAIT_ADMISSION
WAIT_ADMISSION
 ├─combined接受─────────────> WAIT_COMBINED
 ├─SplitRequired/legacy选择─> SPLIT_DATA
 └─RetryLater───────────────> WAIT_HOME（home waiter + 定时状态查询）
WAIT_COMBINED --完整grant---> WAIT_CLEAR --ClearAck--> READY_LOCAL
SPLIT_DATA --RS数据/ClearAck-> SPLIT_UPGRADE
SPLIT_UPGRADE --有效许可-----> READY_LOCAL
SPLIT_UPGRADE --stale-------> REVALIDATE -> SPLIT_DATA或正常RU重新获取
READY_LOCAL --可靠CompData--> WAIT_LOCAL_PUBLICATION
WAIT_LOCAL_PUBLICATION --发布/所需DoneAck完成--> COMPLETE
任一等待态 --恢复预算耗尽--> RECOVERY_BLOCKED
RECOVERY_BLOCKED --查询/前驱/兼容路径恢复--> 原阶段或受控legacy split
```

`RECOVERY_BLOCKED`不是终止：保留阶段、payload、lock/ORDER、响应缓存与身份；其他line/事务继续服务。对共享line上的冲突事务维持正确背压，不承诺绕过持锁者。

### 3.2 home状态与唤醒

- `RU_WAIT{K,parent,reason,after,phaseGeneration}`：先登记后返回`SplitRequired/WAIT_AFTER/RetryLater`；同K查询重放当前阶段。
- combined：`INVALIDATE/WAITING_ALL_ACKS → GRANT_HANDSHAKE/WAITING_CLEAR → COMMITTED_REPLAY`。
- split：父`RU_WAIT`允许其关联RS和Upgrade子请求通过，**不能占住阻塞自身子请求的exclusive slot**。RS仍走自己的grant/Clear，Upgrade仍走自己的UPGRADE_PENDING/UpgradeDone。
- home在前驱完成、冲突责任退休、ack齐、数据可见时唤醒；通知丢失由同K `StatusQuery`补偿。唤醒发送失败进入可靠队列，不能只打印日志。
- `COMMITTED_REPLAY`保存结果、数据版本/摘要、提交证明；收到接收方确认及退休水位后才能回收。不能按固定短TTL删除仍有恢复者依赖的终态。缓存满时背压新请求，不驱逐活跃重放记录。

### 3.3 重试预算与恢复规则

拟定初始参数：**8次主动重发**，模拟时间间隔`1us×2^attempt`、上限128us；随后进入`RECOVERY_BLOCKED`，每1ms模拟时间查询一次，指数退避上限100ms；参数写manifest并按实验校准。定时器不更改协议值，不把tick增长当完成。

- 重传保持K；query不分配新业务reqId。phaseGeneration仅在得到旧阶段终态/取消确认后递增。
- 未接受combined时可直接选legacy split；**已接受combined时先查询或完成/取消旧责任**，禁止并行开启第二套RS/Upgrade。
- home处理超时只重发invalidate、grant或完成证明，不撤销已提交状态。前驱writeback卡住由前驱owner恢复，后继保持WAIT_AFTER。
- 超预算输出结构化`RecoveryBlocked{K,phase,reason,attempts,lastProgress,owner,dependencies}` receipt；故障消除后自动恢复。不启动退出/drain来冒充恢复。

## 4. Stage 1：on合并＋off SplitRequired/waiter恢复

`G/`指`build/tigon/isolated/gem5/src/mem/ruby/protocol/chi/`；行号为2026-11-13审阅版本。每Stage独立patch、隔离构建、manifest和回退版本，不覆盖既有产物。

|位置|修改与责任|
|---|---|
|`modules/ubiomodule/UBCCController.cc::processOuterRequest:2091–2196`|on复用existing-sharer RU的INVALIDATE→GRANT_HANDSHAKE；off将`:2097–2101`无声BUSY改为登记RU_WAIT并可靠返回SplitRequired。home负责后续唤醒|
|`modules/ubiomodule/ubio_main.cc:3930–4004`|将内部结果分成Success、PendingOwned、SplitRequired、WAIT_AFTER、RetryLater；替换`:3952–3954`无原因静默返回；不伪造grant|
|`protocol/CoherenceMessage.hh`及所有ABI副本|版本化控制响应与StatusQuery/StatusReply，显式父子关联；保留旧ReadResp成功含义|
|`G/ep/UBAdapter.cc:691–751`、`.hh:380–390`|稳定K重发、可靠控制响应、去重和查询；接收能力缺失时不发送新类型|
|`G/ep/EPBackend.cc:898–924,1207–1220,1282–1293`及`.hh`|新增RURecovery上下文；绑定原ORDER、RS child、Upgrade child、payload版本和completion observer；旧PendingRead合法移交而非清除|
|`G/ep/EPSNFController.cc:132–224,504–570`|保持原RU CompData债务；RS数据只存内部恢复buffer；收到有效升级许可后才完成原RU CompData_UC；可靠输出一次逻辑交付|
|`G/ep/EPRNFController.cc:933–965,2075–2168`、`EPBackend.cc:3127–3242`|复用升级仲裁和完成；区分真实held-snoop来源与EPSNF recovery来源。后者用显式本地publication observer发UpgradeDone，不伪造SnpResp_I|
|`UBCCController.cc:4183–4239,3078–3104,4295–4373`|home持有UPGRADE_PENDING、发fanout、收ack、重放Upgrade结果；UpgradeDone只提交一次并唤醒父waiter|
|配置`CHI_ubcc_framework.py:458–460`、`apps/tigon/run_sim.py`|显式profile/rucomb/capabilities/恢复参数；记录requested与effective值，校验每HNF实际参数|

**on生命周期**：等待前驱→RU→home失效其他sharer→完整数据grant→Clear/ClearAck→CompData_UC→本地发布→ORDER退休。

**off生命周期**：home父waiter→SplitRequired→EP RS获取完整数据并完成Shared Clear→关联Upgrade→home失效及许可→原RU CompData_UC→本地发布、UpgradeDone/确认→父退休。

复用`G/CHI-cache-actions.sm:2050–2074,2385–2411`的shared-data/stale规则；若选择HNF执行legacy split，扩展`:838–959`的合法入口。新增的是有名的恢复阶段和completion observer，不增加万能BUSY_INTR转移。

阶段门禁：Stage 1交付必须on/off都通过单line完成性和丢单响应恢复，不能先发布off终止出口。回退只切换新实验版本；有live责任时不热切能力。

## 5. Stage 2：eviction、per-PA predecessor与after

|类型|EP/CHI实现|home实现|
|---|---|---|
|clean shared|实际数据可静默丢；可选DropSharedHint非可靠必需消息|保守sharer记录不拒绝data-bearing RU；hint不授予unique|
|clean owner/exclusive|ownership-return发出前登记稳定前驱，完成前保留责任|校验owner/epoch，交回或转移后发可重放确认|
|dirty|保存payload/mask及writeback身份，持有到权威数据与ownership确认|持久化/可见性与ownership提交后才完成前驱，唤醒后继|

代码：`G/CHI-cache-actions.sm` copyback/eviction分类；`G/ep/EPSNFController::processPendingWrites/completePendingWrite`；`EPBackend.cc` writeback发送`:2574,2724,2751`、`handleEvict:2769–2842`、RU admission`:1642–1672`；`UBAdapter::sendWritebackReq/sendEvictReq`；home `processEvict/processWritebackWithData/reserveWritebackPersistence/releaseWritebackPersistence`。

EP维护per-homeLine predecessor队列，跨本节点socket共享关联；home验证after并登记WAIT_AFTER。修正`handleEvict`的adapter0选择与pending/complete混用：传真实sourceSocket，pending表示接纳，只有完成回调释放前驱。

```text
capabilities, wireVersion
K = {session,requesterNode,sourceSocket,homeNode,homeSocket,
     homeLinePa,opKind,reqId,baseEpoch}
evictKind = SharedDropHint | CleanOwnerReturn | DirtyOwnerReturn
after = optional{predecessorK}
parent = optional{parentRuK,phaseGeneration}
status = Success | PendingOwned | SplitRequired | WAIT_AFTER | RetryLater
```

未知after：查询前驱、重放前驱请求/确认；不得默认为完成。卡住的writeback重发同payload摘要和K；dirty buffer不释放。容量不足只背压新责任，保留已接纳责任的恢复credit。

## 6. Stage 3：故障恢复、幂等、超时与能力回退

### 6.1 故障→恢复动作

|故障|恢复状态机与责任|
|---|---|
|丢ReadResp|EP同K查询/重发；home重放同grant及其payload/数据版本，不能再次失效或commit|
|丢ClearAck|EP停WAIT_CLEAR、重发同Clear；home committed record重放ClearAck，不再次改变epoch或owner|
|丢UpgradeResp/AckNotify|EP同Upgrade K查询；home重放WAITING_ALL_ACKS或WAITING_LOCAL_DONE；不能分配新Upgrade绕过旧责任|
|重复响应|阶段消费位/beat mask去重；收到已消费响应只确认，不重复CompData逻辑交付或ORDER退休|
|迟到响应|匹配旧K/phaseGeneration终态，返回确认；不得污染当前payload/权限。旧身份终态不可在对方仍能重传时回收|
|after乱序|home登记WAIT_AFTER；前驱完成唤醒；通知丢失由StatusQuery恢复|
|home BUSY超时|查询busy owner/waiter；home重驱其责任，EP退避并保留原父；未接纳时可选择legacy split|
|前驱writeback卡住|后继维持WAIT_AFTER；前驱owner重放写回/持久化确认；恢复credit独立预留；超预算RECOVERY_BLOCKED，故障移除后继续|
|Upgrade stale|废弃过期snapshot的可用标记但保留父；确认旧Upgrade终态，再取新数据/许可；不能用旧数据拼新权限|
|版本/能力不匹配|admission前交换受支持能力；选择双方旧协议支持的HNF RS→Upgrade；不向旧端发送新status/after。EP本地序列化前驱，使用旧消息的真实完成ack|

Stage 3把Stage 1/2已有基本恢复扩展为完整故障矩阵和受限缓存验证，不把幂等/丢消息恢复推迟到最后才具备。

### 6.2 能力回退约束

- 不要求旧节点支持新Redirect；协商缺失直接选旧wire格式和预先安排的HNF legacy split。由新的请求者HNF从SharedData开始，避免先发送会被旧home永久拒绝的直接RU。
- 若已经发送直接RU，先查询/仲裁旧K是否被接受；没有旧阶段终态证明时保留RECOVERY_BLOCKED，不并发换reqId。管理面报告不影响无关line处理。
- 不支持任何共同路径时保留可恢复阻塞状态，等待兼容节点/配置就绪；不关闭节点，不清责任。
- home进程崩溃恢复不靠丢失内存表后重启当成功：本计划故障注入限消息/处理延迟；若纳入home crash，必须另行增加持久化接受/提交日志及session恢复协议后测试。

### 6.3 事务级abort/recovery接口

**一次RU失败不触发abort。** 可恢复故障均按上述状态机继续；仅检测到不可恢复的身份冲突、payload完整性损坏且无法从可靠副本恢复等情况，转入`TXN_RECOVERY_REQUIRED`，不调用进程fatal/exit。

事务级流程需单独实现并审阅：
1. 通过guest可见的内存故障恢复upcall/事务运行时接口报告`txnId,K,reason`；不能从C++ backend直接伪造guest store成功。
2. 冻结该事务新访问；登记取消/补偿子责任，保留原pending、锁和WAL。查询每个已发子请求的accepted/committed状态。
3. 尚未提交的操作得到取消确认；已完成的局部写按**事务before-image/undo记录**恢复；WAL COMMIT已持久化的事务走roll-forward而非abort。
4. 数据恢复及取消/补偿全部完成后，写入事务abort/恢复终态；按原协议释放锁、回收资源、退休父责任。对其他事务报告retryable abort，由应用重试整个事务。
5. 恢复本身超预算仍保留可恢复状态和receipt，继续退避查询，不提前释放锁或WAL。

执行前置工作：审查Tigon提交点、写回前before-image覆盖及SE upcall支持；对缺失接口新增**独立事务恢复patch**和故障测试。接口及undo未通过前，不启用该abort分支，使用RECOVERY_BLOCKED等待修复。协议恢复不得把没有undo的字节store失败直接转成应用abort。

## 7. 修改方案排序

1. **推荐：完整三Stage方案。** Stage 1同时交付on完成和off split/waiter恢复；Stage 2补驱逐依赖；Stage 3完成故障矩阵与能力回退。全程无进程shutdown恢复。
2. **最小wire改动：HNF统一legacy split作为off恢复。** 扩展普通DSM RU miss至SharedData→Upgrade，EP串行化前驱；home仍提供已协商的waiter/status。增加一次RS/Upgrade开销，但复用已有CHI事件。
3. **EP完整split编排。** EP保存数据、获取权限，再完成原CompData；减少对HNF选择条件的依赖，增加父子映射与本地发布观察者。采用本稿Stage 1状态机，不允许半完成上线。

## 8. 测试矩阵与通过条件

Docker-only，独立目录/manifest，不跑5-seed，不用shutdown＋重启冒充恢复。

|测试|覆盖|通过条件|
|---|---|---|
|2-node/1-line原版|G_S/mask3，丢本地clean shared数据后RU；HNF I与仅EP代理两入口|保存原版相同身份停滞FAIL和触发链|
|2-node/1-line修复on/off|clean shared、clean owner、dirty；zero/one其他sharer；并发RU|原RU完成，64B字节oracle、unique与责任守恒成立；其他line照常推进|
|丢ReadResp、丢ClearAck、丢UpgradeResp|分别在关键阶段丢一次、连续丢至主动重试预算外，再恢复交付|同父RU自动完成；commit恰好一次，锁/WAL不丢，进程不退出|
|重复、迟到、乱序响应|重复grant/ClearAck/UpgradeAck及跨phase迟到；数据beat重排|旧响应不完成新阶段，最终值正确，无双重grant/退休|
|乱序after|RU先于前驱抵达home；完成通知再丢一次|WAIT_AFTER持有，query恢复，RU准入晚于前驱完成|
|home BUSY超时|延迟冲突owner，超过预算后解除|进入RECOVERY_BLOCKED有receipt，解除后原RU完成；无关事务继续|
|前驱writeback卡住|延迟数据可见/ownership确认，超过预算后解除|dirty buffer和父责任保留，恢复后数据/owner顺序正确|
|Upgrade stale|RS与Upgrade间注入合法撤销/竞争赢家|旧snapshot不被使用，重新取数后原RU完成|
|版本不匹配|新旧能力组合、无新Redirect支持|自动legacy split并完成；无共同能力时保留恢复态，兼容路径恢复后完成|
|事务abort接口专项|未COMMIT时不可恢复payload损坏；已COMMIT后确认丢失|前者完成undo/取消并事务级abort；后者roll-forward；无丢锁/WAL，无进程退出。核对原txn提交至多一次|
|2n1s 64tx、128tx|原guest/参数，on/off各一次|精确提交序列、ring空、WAL/fsync、自然业务完成、global drain、ORDER/UBCC责任零；若启用事务abort，重试计数另列且成功序列仍精确|
|2n2s/4n1s/8n1s 32tx|on/off各一次|同业务门禁；跨socket after、有效ack集合和逐plane责任正确|

每种有限故障必须在解除后完成原RU或经已验证事务恢复接口完成事务级abort；持续故障则验证可恢复阻塞及无关事务进展，解除后再验终态。保留注入、重试、恢复全过程及父子身份，不只保留最终PASS。

## 9. 上线顺序与公平对标

1. 原64tx `sim-2n1s-1794516966285036848`永久保留：timeout43205.158s、48/42、passed=false；原SHA不覆盖。
2. Stage 1先通过on/off单line、单响应丢失与legacy恢复，再灰度新2n1s 64tx on/off。禁止发布off shutdown出口。
3. Stage 2通过三类驱逐/after，再64/128 on/off；Stage 3完成故障预算外恢复、能力回退及多拓扑回归。每步独立patch/产物；回退新实验到上一已验证恢复版本，live事务先正常完成或显式移交，禁止热清状态。
4. manifest记录profile、requested/effective rucomb、每HNF配置、能力/恢复参数、binary/patch SHA、guest、seed、拓扑、cpuset、延迟、clear/ORDER和计时窗。
5. `UBCC_RU_COMBINE`是历史优化，消除缺数据existing-sharer RU先RS再Upgrade的往返。给定历史TC230 **2373.8→2036.0ns/op，延迟降低14.23%**；相对HA-VI **+25.8%**，历史**195/195 PASS**。默认off是临时回退策略；原P6 off暴露活锁，不是公平性能基线。
6. 公平对标：UBCC臂显式rucomb=1，HA-VI臂原生`HAPermissionReq/HAController`合并事务且CHI `ubcc_ru_combine=false`。用实际事务计数及manifest核对，不靠同名开关比较。TC230同参数单次功能/性能哨兵先行；历史结果不计作本修复PASS。

本修订稿仅更新设计文件；无协议、应用、状态机或二进制修改，无commit。
