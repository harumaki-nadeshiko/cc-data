# P6 existing-sharer ReadUnique 停滞：协议定位与修改方案审阅

日期：2026-11-13。**仅诊断与设计，本文伪代码未应用。无协议/运行配置修改，无commit，无新仿真。**

## 0. 最终定位与原run终态（追加复核）

**本次持续停滞的唯一根因：home把合法的data-bearing existing-sharer ReadUnique拒绝为“应走Upgrade”，却没有创建Upgrade责任或发出转换通知；EPSNF仍持有原ReadReq完成责任，双方的完成契约断开。** 具体缺陷是`UBCCController::processOuterRequest()` G_S existing-sharer分支的无推进责任BUSY，经过`ubio_main::handleUbccMessage()`变成无响应，再由UBAdapter/EPSNF永久重试。不是已建立UPGRADE_PENDING之后的丢唤醒。

本轮实际追加执行了只读Docker证据核验：
- 原容器已由既有runner的43200s上限清理，`result.json passed=false`，wall **43205.157779674s**，最终commit仍**48/42**。两个gem5清理前退出码均null，`no_fatal=true`，global_drained=false。容器exited/1。未由本诊断kill或重启，原RUNNING历史保留，当前终态为**TIMEOUT/FAIL**。
- 完整单步记录的已完成调用路径走到`processOuterRequest+21647`的existing-sharer拒绝，随后返回`0xffffffff`；没有执行该函数中的`createOutstanding`或`fanoutInvalidateTargets`路径。原日志含先前有界单步前缀和后一条完整执行，完整执行以`RETURN 0x8648c 4294967295`结尾。
- 独立home快照曾显示目标未占据outstanding，resident_waiters/pending_requesters/tombstones均0；另一次瞬时outstanding属于**0x1001b400**，不能冒充目标0x1001b2c0的推进责任。
- 实际gem5断点的caller是`EPSNFController::wakeup`，参数仍为0x1001b2c0/Unique/writeIntent/socket0；与home实参及EP pending身份相符。
- 最终receipt中的gem5/UBIO/guest SHA与原运行一致。未注入日志、未替换源码或二进制，故无诊断patch需要回退；没有把接手时已有脏工作树宣称为全仓干净。

**修改责任归属明确**：优先由home在接纳data-bearing RU时创建INVALIDATE并拥有fanout，完成后进入GRANT_HANDSHAKE并拥有grant重放；独立permission-only Upgrade仍由`processOuterUpgradeReq()`创建UPGRADE_PENDING。候选A/B/C及验证门禁见第7、9节。最后副本驱逐轨迹用于确定最小触发条件与缩减repro，不改变上述已由实际执行路径证明的停滞根因。

## 1. 最关键结论

1. **直接原因已证明：数据获取请求被当成“应由另一条升级请求接手”的请求拒绝，但没有交接。** home0在G_S分支看见requester0仍是sharer，`ruCombineEnabled=false`，返回内部BUSY；没有为此请求创建INVALIDATE、GRANT_HANDSHAKE或UPGRADE_PENDING。EPSNF继续用原Unique/writeIntent参数重试。
2. **纠正上一轮报告的一个重要细节：BUSY并未作为ReadResp送回EP。** `ubio_main.cc:3952–3954`在负grant时直接返回；实际二进制反汇编也确认 `0x86492 test eax; 0x86494 js` 跳过响应构造。因此当前循环主要是 **home静默拒绝 → UBAdapter等不到响应 → deadline重传 → EPSNF轮询原pending**。不能写成“每次EP收到负grant并清outerTxnPending”。`EPBackend.cc:1383–1388`存在负grant处理，但本分支不证明它被执行。
3. **“deferring to UPGRADE_PENDING”是日志措辞，不是状态迁移。** 真正创建UPGRADE_PENDING的是独立的`processOuterUpgradeReq()`。既没有自动ReadReq→UpgradeReq转换，也没有通知HNF选择shared-data fallback。
4. 本次已证明的故障边界是 **EPSNF/EP→UBCC的data-bearing RU准入与完成契约不闭合**；最初HNF为何选择普通Unique下行、是否因最后数据副本/EP-RNF目录记录丢失而绕过fallback，尚缺精确TBE/驱逐链。不能把“全局sharer”直接等同于“本地一定有数据”。
5. **首选候选A：让home对已有sharer的data-bearing RU走已有INVALIDATE→GRANT_HANDSHAKE→Clear路径**，保持permission-only Upgrade独立。它对本次失败条件的覆盖最直接，代码影响最小；但仍需验证数据权威性、重传、Clear和多socket身份，不应只改一个条件后宣称完成。候选B修复/扩展HNF两阶段fallback，须先证实本次绕过原因；候选C加入显式Redirect和跨层子事务，侵入性最大。

## 2. 输入、源码口径与现场状态

远端：`cgc@10.129.163.38`，容器`p6-markers-2n1s-64tx`。
运行目录：`/mnt/data-xfs/cgc/cc-ep-remote/p6-markers-20261113/jobs/2n1s-64tx/build/tigon/sim-2n1s-1794516966285036848/`。

- gem5 SHA：`25ceda152e41e2f167760e090c2d8be6da35bc9ce367f35487a02be1bf1efaff`。
- UBIO SHA：`b1db838f0cf51ffbb46066fa7cbc5bb758f0d7bbf4c23379c60c8a8222f26fe5`。
- guest SHA：`4bfa44e8b3e635b7ff6451cccc3c1960d0f95e28f52baea9146bcc7384314b0c`。
- config.json实际HNF：`enable_DMT=false`、`ubcc_ru_combine=false`、`is_HN=true`、`epRnfMachineVersion=3`、`alloc_on_readunique=true`。EPSNF `retry_cycles=20000`。
- 本轮只读检查时仍running，无`result.json`。namespace PID：network8、UBIO10/16、gem522/28、runner7。未改原timeout，未kill；采样后五个PID均running且TracerPid=0。

下文gem5文件均以 **`build/tigon/isolated/gem5/src/mem/ruby/`** 为根，简称`G/`；CHI文件简称`C/ = G/protocol/chi/`，EP文件简称`E/ = C/ep/`。home文件使用当前工作区`modules/ubiomodule/`。行号是此次只读检视版本的定位，**不是声称完整源码树与旧binary逐文件一致**；关键home拒绝分支、wire静默返回、EPSNF调用链已有运行binary的ABI/反汇编交叉证据。freeze清单只证明产物身份，不足以证明所有当前源文件均是该产物的构建输入。

## 3. 统一身份与证据强度

### 3.1 已闭合的身份链

```text
architectural parent: session1794516966285211882,
  CPU3/context3/generation38105/seq13986, store
localLinePa = homePa = 0x1001b2c0 (home0的本地地址视图)
home=0:0, sourceAdapter/socket=0, requester=0:0
outer reqId=16805(0x41a5), request/base epoch=16805
neededPerm=1, writeIntent=true, outerStartTick=77102046500
```

|证据|观测|可证明范围|
|---|---|---|
|node0 PC sidecar + guest ELF反汇编|CPU3 PC0x417328=`strb w1,[x3]`，insts31138038长期不变；最后commit48|worker在事务写回停退休，不是sleep/barrier|
|EP `_pendingReadTxns` / `_orderChildren` / `_outerOrder`多次快照|上述身份相同，retryCount 207362606→208719201；Grant child id16805未完成；水位13985|架构store和外层pending关联；fast/opt类型限制见下|
|实际UBIO条件断点ABI|line0x1001b2c0、Unique、writeIntent、requester0:0、stack epoch/reqId均0x41a5|与EP重试一致的外层事务确实抵达home|
|实际UBIO分支单步|进入existing-sharer拒绝；mask3、otherMask2、combine=false；返回-1|阻塞分支和准入缺口直接证明|
|实际UBIO caller反汇编|负值跳过ReadResp构造|BUSY是内部结果，没有重定向通知|
|**本轮新增实际gem5条件断点**|`EPSNFController::wakeup → EPBackend::handleRemoteMiss`；line0x1001b2c0、perm1、write1、socket0；EP this=0x64501aca2000|进一步证明请求由EPSNF retry路径推动，而非臆测由另一条CPU直连调用产生|

新增日志：远端job根目录`stall64-ru-review-caller.log`；上轮同目录`stall64-home-reject-identity.log`、`stall64-home-path.log`、`stall64-home-return-path.log`及`stall64-node22-*.gdb.log`。

**不要混淆epoch：**16805是此次请求的identity/base epoch，不自动等于home committed directory epoch或最终grantEpoch。目录采样中的其他原始数字未经类型验证不命名为owner/epoch。

### 3.2 仍未闭合，不能补造的字段

- home执行G_S分支和sharer mask已证实；G_S按协议不应有独占dirty owner，但**本次owner字段未独立转储**。不能把推导写成现场`owner=-1`实测。
- HNF/L2/L1D的精确活动TBE、txnId、reqType、state、owner/sharers和最后copyback/eviction链未可靠采全。上轮用opt DWARF解释fast内存时，CPU/deque出现布局不一致；辅助“空TBE表”不能作为排除hazard的依据。
- **外层reqId16805不等于CHI txnId。** 完整闭环还需EPSNF RetryEntry中的hnReq/fwdReq/order/sideband，与HNF/L2 TBE的addr/requestor/outer_order_*及请求时间共同关联；仅同PA不足以区分叠加hazard。
- node1持续metadata访问、abort和backoff，表明其不是同样的外层grant停滞。尚未取得锁owner及read/write set，不能断言其正在争用的0xffffe801b400就是目标数据line的metadata。

因此目前证明的是**维持故障的同一外层事务循环**，不是已证明每一步初始CHI状态。128tx PASS只排除固定配额边界假说，不替代这些缺失现场；历史32tx panic不参与本次因果。

## 4. 应有完整状态序列：必须按“有没有数据”分三路

### 4.1 数据仍在本地：permission-only Upgrade

1. CPU store命中共享数据，需要unique；L2的RU升级动作先收齐上游数据，再发`CleanUnique`（`C/CHI-cache-actions.sm:872–899`）。HNF局部转换还需通过EP-RNF代理sharer的snoop落实全局权限。
2. EP-RNF收到普通DSM demand的`SnpCleanInvalid`，或`SnpUnique`转入同一处理（`E/EPRNFController.cc:835–966,980–991`）。**先**保存`_upgradePending`中的HN目的地、sourceSocket、ORDER，再调用`completeHeldUpgrade()`；暂不发SnpResp_I。
3. `E/EPBackend.cc:3127–3242`分配/复用独立Upgrade身份，先注册`_pendingUpgradeTxns`再发`UpgradeReq`，避免同步回调丢上下文。
4. home `processOuterUpgradeReq()`检查committed sharer、同身份重放、冲突/atomic gate；创建`UPGRADE_PENDING`。home自己发InvalidateReq，冻结effective targetMask和ack债务（`UBCCController.cc:4123–4239`）。当前例应目标node1。
5. `WAITING_ALL_ACKS → WAITING_LOCAL_DONE`仅在全部有效ack后发生；`accepted=true`，发UpgradeResp/AckNotify（`:3078–3104`及后续）。这是许可消息，**不是64B数据**。
6. EP-RNF `receiveUpgradeAck()`用`ackReceived`去重，可靠发送一次`SnpResp_I`；发送成功回调再发`UpgradeDone`（`E/EPRNFController.cc:2075–2168`）。home核对tuple和barrier，commit intended owner，退休Upgrade责任（`UBCCController.cc:4295–4373`）。
7. HNF据本地数据及完成的snoop继续CleanUnique的`Comp`或RU的`CompData`，L2/CPU安装、store完成；ORDER还须local publication等责任真实完成。

**这里禁止用UpgradeAck代替数据。** `UPGRADE_PENDING`的完成是UpgradeDone，不是ReadReq的Clear；两条生命周期不能直接互换。

### 4.2 全局仍是sharer，但本地缺数据：现有shared-data→Upgrade fallback

触发条件很窄：`Initiate_ReadUnique_HitUpstream`且`is_HN && !dataValid && !dir_ownerExists && dir_sharers.count()==1 && sole_sharer==EP-RNF`（`C/CHI-cache-actions.sm:913–959`）。

```text
HNF RU（本地仅EP代理记录）
 → BUSY_BLKD，标记epReadUniqueFallback，禁DMT，移除本地代理sharer
 → SendReadNoSnpSharedData / BUSY_INTR
 → EPSNF 发 outer RS(neededPerm=0,writeIntent=false)，获得干净数据及Shared grant
 → 当前ack profile：ReadResp/data → Clear/ClearAck → EPSNF CompData_SC
 → HNF收完整数据，通过shared_hint恢复EP-RNF代理sharer
 → SendSnpCleanInvalid → EP-RNF持有snoop → 上述permission-only Upgrade
 → SnpResp_I成功：CompleteEPRNFReadUniqueUpgrade设置dataUnique
 → 给原RU请求者CompData（有完整数据），CompAck/Final/ORDER完成
```

关键实现：
- `Send_ReadNoSnpSharedData`：`actions.sm:2050–2074`，强制Shared/无写意图，expected data=SC，加RespSepData责任；**不能照搬Unique的sideband**。
- `RegisterEPRNF_OnSharedHint`：`:3044–3047`；对应CompData接收`transitions.sm:1573–1581`。
- `Send_SnpCleanInvalid`：`actions.sm:2363–2382`，fallback必须完整clean数据、无owner且仅EP sharer。
- `CompleteEPRNFReadUniqueUpgrade`：`:2385–2411`。若升级输掉竞争而stale，清除过期snapshot有效性，再发普通Unique获取赢家数据；不能继续使用旧shared数据。
- 发送SharedData的transition：`transitions.sm:1335–1338`；完成fallback：`:1511–1514`。

**当前请求不是这个SharedData子步骤：它在EPSNF retry中仍是Unique/writeIntent=true。** 不能仅从这一事实证明最初HNF一定处于I；也可能经历了其他fallback/stale重发路径，必须查起点trace。

### 4.3 data-bearing RU由home直接完成（已有opt-in combined路径）

```text
CPU/L2 RU → HNF SendReadNoSnp(Unique/writeIntent) → EPSNF/EP ReadReq
 → home G_S，排除requester自身，创建INVALIDATE/WAITING_ALL_ACKS
 → otherSharers全ack → GRANT_HANDSHAKE/WAITING_CLEAR
 → ReadResp（真实数据+grant身份）
 → EP PendingRead转PendingGrant，保存payload；Clear/ClearAck提交home intended G_M/E
 → EPSNF CompData_UC → HNF/L2 CompData/CompAck/Final → local store完成
```

home现有实现：`UBCCController.cc:2091–2196`，all-ack后`:3220–3250`转换grant；zero-effective-target必须立即进入grant，不等待不存在的ack（`:2142–2169`）。Clear检查stage/tuple后提交并记录终态（`:4655–4722`）。

当前P6采用ack/ORDER合同：`E/EPBackend.cc:123–124`禁用oneway；`:1413–1443`转PendingGrant，`:1460–1500`要求真实payload，`:1516–1542`等待ClearAck后返回成功。`publish_on_data`标记不能被误解释为当前运行启用了oneway Clear。

CHI `CompData_UC` 与UBCC最终G_M不矛盾：前者可携带写前clean base line，后续CPU store才产生新dirty字节；不能把新store数据假装已在home。跨层permission epoch和每次store的既有发布门禁必须保留。

## 5. 当前为什么闭环失败

|层|具体定位|当前行为|
|---|---|---|
|CHI普通miss|`C/CHI-cache-transitions.sm:282–288`；`actions.sm:838–864`|I态RU走普通miss；HNF非DMT发ReadNoSnp，等CompData；没有自动shared-data→upgrade|
|sideband|`C/CHI-cache-funcs.sm:800–823`|RU通常编码Unique/writeIntent=true；重发保存sideband（`:845,885`）|
|EPSNF admission|`E/EPSNFController.cc:504–570`|负结果保存RetryEntry，保持perm/write/ORDER/HN目的地|
|EPSNF retry|同文件`:132–224`|重试同参数；只有成功后takeGrantData和CompData；不会变成Upgrade|
|EP身份|`E/EPBackend.cc:898–924,1207–1220,1282–1293`|复用pendingRead reqId；`retryCount`是handleRemoteMiss轮询次数，**不是网络发送次数**|
|UBAdapter|`E/UBAdapter.cc:691–751`；`.hh:380–382`|缓存响应优先，否则等inflight deadline；超时才重传同reqId；没有响应时返回-2|
|home admission|`UBCCController.cc:2097–2101`|existing sharer且combine关闭，直接返回-1，未创建后续op|
|UBIO wire|`ubio_main.cc:3952–3954`|负grant不发送ReadResp；不发送Upgrade、CHI RetryAck或redirect|
|真正Upgrade入口|`UBCCController.cc:4183–4239`|仅收到独立UpgradeReq才创建责任/发fanout；本条ReadReq没有走到这里|

故障是**等待者有责任、拒绝者无推进动作、双方没有可触发转换的事件**。正常BUSY可以由已有冲突事务释放资源推动；本次目标line却没有这一类home outstanding。tick和重试次数增长不能代替责任完成。

`handleRemoteDemandMiss():1648–1669`可把本地requester bookkeeping改R_I，以防本地miss复用旧grant；它不等于向home撤销sharer，也不证明全局记录错误。候选修复必须区分“保守保留全局sharer但需数据”与“真正丢失全局目录一致性”。

## 6. 必须保持的不变量与诊断字段

1. **数据/权限分离**：Shared payload不授予write；Upgrade只授permission，不制造payload。对原RU发CompData_UC前必须有完整权威数据和唯一权限证明。不能对data-bearing RU只发无数据Comp。
2. **单一责任所有者**：谁创建INVALIDATE/UPGRADE_PENDING谁发fanout、保留失败发送的重试；每个accepted请求必须有live责任或可重放terminal。允许无责任BUSY必须有明确外部冲突/背压依据，不能永久指望未创建的另一条请求。
3. **身份不变/子事务显式**：`{session,node,socket,homePA,reqId,baseEpoch,opKind}`及ORDER父身份；重传不换reqId。若RS和Upgrade是两个子事务，显式映射父RU，不能让旧ReadResp满足新Upgrade。
4. **ack守恒**：`remaining=popcount(effectiveTargetMask & ~ackMask)`，duplicate ack不重复递减；不能包含self；zero-target立即推进；epoch/node/socket校验必须保留。
5. **唯一提交点**：ReadReq用GRANT_HANDSHAKE/ClearAck，Upgrade用UPGRADE_PENDING/UpgradeDone；同一阶段不同时承担两种退休合同。home目录只在合法barrier后commit intended结果。
6. **CHI expected债务守恒**：req/data/snoop分别计数，冻结demand不能消费别的snoop响应；TBE不能在仍持有expected debt或尚未可靠发送响应时退休。沿用hazard routing/validation，不加万能BUSY_INTR transition。
7. **ORDER守恒**：Grant child、local publication和字节store都真实完成后才能推进13985水位；超时不清pending，不凭home计数0伪造完成。
8. **注册早于发送**：保存pending/回调上下文后发送可能同步回调的消息；response只被消费一次，payload/response使用可靠队列；stage超时重发同身份，不能用“再收到一次snoop”作为唯一唤醒源。

建议新增只读/断言字段：`parent_ru_id, data_leg_id, upgrade_leg_id, phase, first_tick, last_progress_tick, poll_count, wire_retry_count, busy_reason, has_progress_owner, mask/ackMask, data_valid/full/source, grant/Clear/Done tuple, completion_count`。fast的NDEBUG会去掉普通assert；关键责任检查用现有fatal_if式运行时不变量或外部checker，不宣称fast覆盖了debug断言。

## 7. 修改候选（仅草案，按风险/改动排序）

### A — home接纳existing-sharer的data-bearing RU，复用combined生命周期【优先评审】

**范围**：`UBCCController.cc::processOuterRequest` G_S分支及其重放/数据响应测试；必要时`ubio_main.cc`仅为区分请求语义增加验证，不改变permission-only Upgrade。不需要新增CHI transition。

该功能已有opt-in主体。最小草案不是返回成功，而是进入已存在的责任路径：

```diff
 // 审阅伪diff：不能直接应用；须确认本函数所有调用者均为data-bearing Read语义。
- if (isExistingSharer && !ruCombineEnabled()) {
-     log("deferring to UPGRADE_PENDING");
-     return Busy;
- }
+ // GlobalReadUnique 是取数据+权限；UpgradeReq在独立入口处理。
+ if (isExistingSharer && reqType == GlobalReadUnique) {
+     require_data_read_semantics_and_valid_identity();
+     // 不改reqType/opKind为Upgrade，不清requester bit，不制造data。
+ }
  // 原有 otherSharers / effectiveMask 逻辑
  // allocate INVALIDATE before fanout; all ACK -> GRANT_HANDSHAKE
  // no targets -> GRANT_HANDSHAKE immediately
```

消息/责任：
- 容量/原子/同址冲突真实存在时可BUSY/排队；接受RU并需要invalidate时也可先内部BUSY，但已有home outstanding负责后续push grant。
- home在ack齐后发含真实数据的ReadResp；EP按原ClearAck流程确认；EPSNF发CompData_UC。**不创建UpgradeReq/UpgradeDone，不发纯Comp替代数据，不额外发CHI RetryAck。**
- duplicate ReadReq定位同一outstanding，等待或重放grant；不能创建第二套fanout/第二次Clear提交。push失败由现有`tryPushGrant/retryPendingGrantPushes`负责；重复ReadResp由pending/terminal身份去重。

必须检查：G_S数据确实由权威home/backstore提供，脏owner场景仍走RECALL，不自排除一个仍持有未回写dirty副本的真实owner；zero-mask、并发另一RU/atomic、迟到Clear及accepted duplicate都不能丢责任。针对ReadReq和UpgradeReq并存保留互斥仲裁。

**兼容性**：wire ABI可不变，正常Upgrade路径不变，但改变全局existing-sharer RU默认语义，影响所有legacy UBCC调用者。`UBCC_RU_COMBINE=1`可作为获准后的隔离对照，不能偷偷改变本run；还要核对HNF配置传播，不能只改home环境而假定两端一致。HA profile路径独立，不借此混用legacy与HA合同。

**风险**：最小代码≠已证明安全；需要覆盖冷数据+其他sharer、数据持久化延迟、home与CHI同址并发。推荐优先验证，因为它不依赖本次尚未证明的HNF进入状态。

### B — 修复/扩展HNF数据恢复后再升级的fallback【条件性推荐】

**前提**：补trace证明本次是HNF I态/EP代理记录缺失，或fallback条件遗漏，而不是home应支持的合法直接RU。改`CHI-cache-actions.sm::Initiate_ReadUnique_Miss/HitUpstream`及必要的`CHI-cache-funcs.sm`代理目录维护；复用现有SharedData、SnpCleanInvalid、CompleteEPRNFReadUniqueUpgrade事件。优先不新增transition。

```text
on ordinary DSM RU needing data at HNF, DMT disabled:
    if selected_split_recovery_path:
        ensure no local dirty owner or conflicting unpublished data
        epReadUniqueFallback = true
        enqueue SendReadNoSnpSharedData       // outer RS, writeIntent=false
        enqueue SendSnpCleanInvalid            // only AFTER full SC data+hint
        enqueue CompleteEPRNFReadUniqueUpgrade
        enqueue WaitCompAck, SendCompData, CheckCacheFill, TagArrayWrite
    else:
        existing path
```

可以选“仅修复遗漏的EP代理记录”或“统一DSM cold RU走split”，但不能用尚未证明的`isExistingGlobalSharer()`假接口做本地判断——HNF没有全局目录同步oracle。后者无需这一判断但会增加所有cold RU的RS+Upgrade往返，范围更大。

消息/责任：
- data阶段真实BUSY由RS pending保留；成功只发CompData_SC到HNF内部，**不能提前向原CPU RU宣告unique**。
- SC完整接收/代理hint建立后才发SnpCleanInvalid；EP-RNF建立held context并发UpgradeReq；home创建UPGRADE_PENDING并fanout。
- accepted pending继续持有snoop；ack齐发送一次SnpResp_I，UpgradeDone独立可靠退休；HNF再给RU请求者CompData。
- Upgrade not-sharer/stale竞争：丢弃过期shared snapshot有效性，沿原stale路径重新取数据；临时拒绝保留或重新仲裁受控子事务，不重用过期权限。普通CHI RetryAck/PCrdGrant只按已有信用机制处理，不能将UBCC Busy冒充这两个消息。

断言：SC数据full且clean；shared_hint恢复且仅代理sharer的条件真实满足；snoop expected只能由该held-upgrade完成；最早快照后任何撤销都必须stale/redrive；每个data leg和upgrade leg有独立完成证据，原ORDER父不能提前完成。

**风险/兼容性**：多一次数据/权限阶段和两个不同外层生命周期；增加竞争窗口，可能出现“shared grant Clear尚未结束而Upgrade先到”的自阻塞，必须遵守ack顺序。需要限定NoProxyOp、非HA、非DMT；RecallUnique/原子及跨socket不能误入。只有证实HNF目录维护遗漏才适合称为最小修复。

### C — 显式拒绝原因 + EP分阶段RU恢复【最高侵入性】

**范围**：`protocol/CoherenceMessage.hh`与所有冻结/复制ABI定义、`ubio_main.cc`、`UBCCController.cc`、`UBAdapter`、`EPBackend`、`EPSNFController`；若由HNF接收重定向还需新SLICC事件，优先避免。

```text
home: ReadUnique(existing-sharer, split required)
  -> ReadResp(status=NeedsDataThenUpgrade, no grant, no fake payload)
EP: parent RU WAIT_READ -> DATA_RECOVERY
  -> fresh linked RS child; exact old RU terminal/redirect record retained
  -> real data + Shared ClearAck -> UPGRADE_WAIT (register before send)
  -> linked UpgradeReq, home invalidate/WAITING_LOCAL_DONE
  -> permission ready -> LOCAL_COMPLETION
  -> deliver original RU CompData_UC exactly once
  -> explicit local-publication callback -> UpgradeDone/DoneAck
  -> retire parent only when all children and local completion are true
```

这不是把-1改成普通ReadResp负grant。必须有独立status/reason、能力协商与版本检查，避免旧接收端把redirect当grant。EPSNF不能只修改`neededPerm`后沿原成功分支发UC：其`:150–154`按原neededPerm选CompData类型，若没有完成Upgrade会错误授权。

消息/责任：home仅在**未接受旧ReadReq**时redirect，保存幂等redirect终态；已创建outstanding的请求只能返回其真实阶段。RS子事务和Upgrade子事务身份分开但关联同ORDER父；迟到旧ReadResp/重复redirect不能完成新阶段。数据和permission同时就绪才发原RU CompData；UpgradeDone不能在未经定义的本地发布点提前发送，需新增明确观察者，不可伪造一个不存在的SnpResp_I。

**风险**：wire兼容、取消/重放、两个子事务、权限撤销与本地发布时序均需新设计；三者中改动最大。只在必须保留home原准入策略且无法可靠使用HNF fallback时考虑。

### 7.4 明确禁止的“修复”

- 不增加`BUSY_INTR + 任意SnpResp/CompData`宽松transition。
- 不吞BUSY、伪造grant/Comp/CompData、将Shared data冒充Unique、返回零填充数据。
- 不清`_pendingReadTxns`/ORDER children或扩容量来使计数归零。
- 不盲目ReadReq→UpgradeReq：升级无数据，旧read的expected data及Clear身份仍需完成。
- 不将有界重试阈值触发丢请求；阈值只能报诊断FAIL并保存责任现场。
- 不把retryCount数值当wire发包数，不把UBCC全0当全局drain，不用128tx PASS覆盖64tx停滞。

## 8. 补齐最初触发链的最小采集

当前run不改debug flag、不插入guest操作、不强制驱逐、不改配置。允许的只读attach已完成目标EPSNF调用栈，且detach。其余采用独立诊断构建/新定向实验计划，**本轮未执行**。

捕获窗口：tick约76–78e9，目标0x1001b2c0；另按对象关系抓实际metadata，不凭地址邻近推断。

1. **最后data副本**：L1/L2/HNF `Local_Eviction/WriteBackFull/WriteEvictFull/Evict`、dataValid/Dirty/Unique、copyback应答、backstore持久化完成、EP-RNF代理是否保留/重注册。
2. **需求创建**：L1/L2/HNF TBE alloc、reqType/state/txnId/requestor/epProxyOp/outer_order_*；创建时stable状态及dir_owner/sharers；是否执行Miss、HitUpstream或stale重发。
3. **EPSNF retry绑定**：RetryEntry `{order,linePa,neededPerm,writeIntent,ingressSocket,hnReq,fwdReq,dataToFwdReq,publishOnData}`；EPSNF本身是C++控制器，不能用CHI Cache_Controller类型误转。
4. **各层目录独立输出**：UBCC `G_S/owner/mask/committedEpoch`；EP requester R_*、outerTxnPending、held upgrade；HNF局部cache owner/sharers。三者不是同一目录。
5. **完成所有权**：每次BUSY reason及冲突owner ID；该line是否已有有效UPGRADE_PENDING/INVALIDATE/GRANT；wire ReadReq/ReadResp实际次数、最后grant/Clear/UpgradeDone身份。
6. **锁和队列**：node0当前transaction ID、write set/metadata锁；node1失败锁的key/owner；network/UBIO按该tuple的入队/出队/响应，不仅总队列长度。

精确TBE采样必须用匹配fast/NDEBUG布局的DWARF或经该binary指令验证的偏移；同源opt类型只能作为线索。若重新生成debug信息需在Docker隔离构建，不能替换当前可执行文件或凭名称套用地址。

## 9. 验证计划与通过条件（均待批准实施）

### 9.1 两节点/单line最小repro

单个目标home0数据line；控制barrier放其他line。先只测coherence，不引入Tigon锁。

1. 初始化确定64B模式；node0/node1都读，**观测并断言**home G_S/mask3、无dirty owner。
2. 通过真实访问压力/合法eviction使node0的所有实际data副本退出，同时观察全局sharer仍在。必须分开记录“HNF只剩EP代理”与“HNF I/代理缺失”两种状态。若自然访问无法保留该状态，可在独立单元级受控fixture构造一致的请求/目录输入，但必须标注非E2E，不能patch线上目录冒充驱逐。
3. node0 byte store，node1保持协议服务；记录原始版本是否形成相同line、Unique/writeIntent、existing-sharer拒绝循环。失败条件基于固定责任身份和有界无状态变化，不基于tick。
4. 获准候选后，**同样前置状态**验证：store完成、其他sharer已失效、最终数据除目标byte外原样、node1重读新值；每条request恰好一次逻辑完成，所有责任真实排空。
5. 只扩关键定向边界：zero-other-sharer；两个RU竞争；invalidate/ReadResp/Clear/UpgradeDone各自重复或延迟；output背压；dirty owner走Recall；SharedData→Upgrade之间发生撤销。不得靠删断言通过。

### 9.2 业务复验顺序

|阶段|输入/要求|门禁|
|---|---|---|
|64tx原配置|2n1s、cross100、16keys、相同marker ELF及其余二进制；只替换已审阅修复产物，独立目录|每节点精确1..64，run_end/exit/drain；不再有同tuple无进展；数据/责任门禁均真|
|128tx|同原PASS配置，一次|1..128、值/门禁/退出；不能仅对比wall|
|2n2s 32tx|原配置，一次|所有socket identity、home/socket映射、逐plane责任零|
|4n1s 32tx|原配置，一次|每节点32、全局退出/drain、无持久pending|
|8n1s 32tx|原配置，一次|同上，检查多sharer ack集合完整|

失败即保留该次结果并诊断，不自动换seed重跑刷PASS；不做5-seed。正式YCSB原checker主要是提交序列，不能升级为全表值oracle；最小repro必须另有精确字节值检查。业务总门禁包含：自然gem5/UBIO退出、无panic、WAL/fsync、ring empty、ORDER八项/UBCC四项终态、真实global drain、无遗留子责任。任何缺失均NONPASS/证据不足。

### 9.3 交付与状态保存

保存原64tx的RUNNING→既有runner终态时间线、原始receipt、只读快照；修复实验另建目录和构建manifest。新产物记录完整SHA及变更清单，原gem5/UBIO不覆盖。

本轮只新增本审阅报告及远端只读gdb证据。未运行候选A/B/C，未启动回归，未改当前RUNNING run；不能据本文判修复PASS。
