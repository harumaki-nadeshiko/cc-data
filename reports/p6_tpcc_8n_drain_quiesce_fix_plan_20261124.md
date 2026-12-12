# P6 TPC-C 8n drain：生命周期与 quiesce 修复方案（审阅稿）

**仅方案，未实施、未构建、未跑仿真。a06及已有工作树实现保持不变。**
行号为本次只读审查版本，后续实施需重新定位。依据：
`reports/p6_a06_tpcc_8n_off_drain_diagnosis_20261124.md`及其289文件封存。

## 1. 目标、边界与推荐

已证明的直接缺陷是Home在本地gem5退出后丢弃远端Read，而非已证明的split恢复
故障。目标是让退出尾流仍拥有真实数据、执行、响应、确认与退休责任，最终关闭
服务；不是让状态计数被清零。

**推荐B：显式、分阶段的全局quiesce；先以A的受限P6版本验证生命周期，再作为B的
第一步交付。** A也必须延迟实际gem5 endpoint销毁，保持H64/MetaRNF服务，不能只
删除drop gate。若审阅要求支持“gem5进程已消失后仍能提供完整Home服务”，需另外
实现服务分离/移交；A不承诺此能力，B默认也通过保留服务端点而非复制数据来实现。

不承诺覆盖原18/17或a05 36/26：它们是业务无提交问题，本方案针对退出/排空。
a06 guest已变更，历史a05失败继续保留，不以新drain PASS追认旧失败已解决。

## 2. 必须保持的不变量

1. accepted请求永远有live owner或可重放terminal；对新请求的拒绝有明确原因和
   受控重试/终态，不允许静默丢失。重传不再执行逻辑提交。
2. guest的phase=exit、最后用户线程退出、本地DrainManager完成、Home排空、
   network静默是五种不同证据，不能互相替代。
3. directory/dirty数据交接、IO可见性、Clear/Done/atomic结果ack顺序保持原合同。
4. Quiesce消息不占被其等待的普通ORDER父槽，不产生用户访存；reserve控制credit。
5. quiesce必须含generation和明确参与者全集（node×socket），重复/迟到不改变新轮。
6. 退出通知不能自动删除peer的dirty owner、turn、grant、ORDER等责任；只有具体
   协议完成或精确取消凭证才可退休。
7. timeout只产生诊断和恢复状态；没有权限把未提交操作转为成功或把永久故障转为PASS。

## 3. 生命周期：保留服务端点，先停止产生新业务

建议不要再用一个gem5Done控制所有模块。字段/状态均为拟议接口，不是现成API：

* `guestDone`：真实最后用户线程退出，停止新业务发起；不是guest marker。
* `requesterSealed(g,cut)`：进程清理、已发访问、产生后继子请求的源均已封口；
  cut涵盖所有流/路由，尚存的completion仍允许。
* `localCacheQuiescent`：本地cache demand/eviction/publication/snoop债务已稳定排空。
* `localCacheDone`：cache endpoint可撤销/实际撤销的事实。正常路径应晚于全局许可；
  它不等于homeDone。非正常提前消失必须标记dependency unavailable。
* `homeQuiescent(g,version)`：在封口cut及一致快照下，本Home与IO不再有活责任。
* `transportCloseAuthorized(g)`：全体封口、全部Home稳定静默、网络在途确认完成。
* `transportClosed`：close handshake实际完成。

|状态|业务发起|Home服务、completion|cache/MetaRNF|transport|
|---|---|---|---|---|
|RUNNING|允许|允许|保留|开放|
|LOCAL_RETIRING|停止新用户事务，允许已有清理/尾流|全部正常服务|必须保留|开放|
|REQUESTERS_SEALED|禁止cut外新根请求，cut内重传/后继继续|处理所有合法尾流|保留必要snoop/metadata服务|开放|
|HOME_DRAINING|同上|可靠回放、IO、确认、精确撤销/退休|需要时继续服务|开放|
|PREPARED(g,v)|禁止新根；迟到消息需验证|duplicate terminal与控制；新责任使prepare失效|尚不销毁|开放|
|CLOSE_COMMITTED|已有cut已完成；只接收关闭/重复terminal|不得开启新用户操作|获得销毁许可|可靠close握手|
|CLOSED|禁止|不再承诺收包|已销毁|关闭|
|RECOVERY_BLOCKED|不接纳需不可用依赖的新操作|保留既有责任、查询/重试|不伪造服务|不发成功关闭|

`PREPARED`不是不可逆状态。任一新接受工作、输出、IO或counter generation变化，
撤销当前prepare，重新汇报；不能用“两次轮询全零”替代分布式静默证明。

正常关闭的伪代码：
```
on realGuestExit:
    guestDone = true
    keepEndpointAndServicePumpAlive()
    finishLocalCleanupAndSealRequestSources(g)

on allRequesterSeals(g):
    continueHomesAndCacheService()
    drainAcceptedWorkAndCausallyGeneratedChildren()
    proveChannelCutsReceivedAndTerminalAcknowledged(g)
    if localStablePredicate(g): sendPrepared(g, stateVersion)

on globalCloseCommit(g, preparedVersions):
    requireNoVersionChangeAndNoUncoveredTraffic()
    finishFinalRetirementAndCloseHandshake()
    releaseCacheMetadataEndpoint(); closeTransport()
```

`keepEndpointAndServicePumpAlive`不能简单在已drained gem5内无条件m5.simulate()：
需实现/复用明确的服务事件模式，核实哪些对象可以继续接受snoop/MetaRNF。若必须
drainResume，只恢复服务相关活动、不能重启已退出用户线程，且最终再次验证排空。
现有drain_once指标须明确“业务drain一次”与“服务quiesce rounds”，不得删门禁凑PASS。

## 4. 消息分类：按角色和身份，不按本地进程存活

以下适用于transport仍开放的所有退出状态。数据消息须先识别是本节点作为Home、
requester还是snoop target，禁止将同type一概放行/丢弃。

|消息族|退出尾流要求|可拒绝/忽略的边界|
|ReadReq（RS/RU、split data）|Home正常准入/排队、真实数据/grant、Clear责任|cut外新根返回版本化Quiescing/ProtocolError；cut内不能因localCacheDone拒绝|
|AtomicReq/AtomicResp/AtomicAck|保留K、replay、reservation/continuation、结果ack|重复结果重放；retired身份返回既有stale语义；不能ACK即删除LL lease|
|ClearReq/Resp|精确tuple提交或terminal重放；不能被新准入gate挡住|不匹配返回现有明确拒绝；不消费其它epoch|
|WritebackReq/Resp、Evict、owner return|保持payload/byte mask/after，等数据可见与owner交接|dirty不允许按“peer退出”清除；重复只重放原结果|
|UpgradeReq/Resp/notify/Done|permission独立生命周期；保存关联父、stale处理|NotSharer返回可重放终态；不能无数据替代Read|
|ReservationRelease/Resp/revoke/ack|按session/monitor/token/generation取消或撤销，保护claimed context|重复幂等应答；未知身份不删除别的token|
|Recall/Invalidate及响应|存活cache服务继续，必要时合法dirty writeback|cache已撤销时必须有“数据已交回+目录成员已移除”凭证；不能伪造干净RecallResp|
|OuterFence/ORDER retirement|持续服务，完成依赖后响应，压缩terminal|cut/计数不匹配明确拒绝/等待，不能用当地empty证明全局完成|
|H64/MetaRNF/DSM IO消息|完成已发IO，处理合法服务尾流与重试|目标服务不可用时标记blocked，不发送到已销毁endpoint|
|PeerExit/NetworkExit/Quiesce|专用控制credit，可靠幂等，版本/轮次校验|旧轮可重放关闭凭证；未知轮不得推进本轮|

安全drop只限：已被精确终态/退休水位证明且不再需要响应的重复ACK；非协议的
无效报文需记录错误计数。可能有对端等待的请求一律不得静默drop。
Quiescing拒绝需要协商wire版本；旧peer不得把未知状态码当grant。已接纳请求不走
“拒绝新请求”分支。容器crash后的可靠重放不属于现有内存账本自动保证范围。

## 5. Home quiesce判据与全局闭环

增加类型化`HomeDrainSnapshot`，不要解析字符串responsibilitySnapshot做决策。
至少覆盖以下**分离的live/terminal**字段：

* 所有outstanding（Recall/Invalidate/Grant/Upgrade）、pending requesters、resident
  waiters、H64 persistence waiters、fairRequests及其ticket、递归replay队列；
* atomic active/waiting/revokes、lease/token/turn、reservation与continuation credit、
  replay inflight、未确认结果、cancel记录；claimed turn与精确active owner双向校验；
* HomeOrder活责任、pending fences/response、split父责任、after/predecessor未退休
  凭证、数据响应缓存/replay；
* DSM待read/write/callback、write reservation、延迟publication、backstore fills/acks、
  H64未完成事务/重试、MetaRNF deferred、pending grant reads/response；
* 应用层可靠output、故障注入延迟消息、network FIFO、框架pending future、channel
  send/receive/ack水位；输出被ZMQ接受不等于对端已消费。

**tombstones/已完成replay/已完成ORDER不是live工作。** 不能硬等它们TTL全零形成
自死锁，也不能未经确认清掉：进入PREPARED时允许保留、计数单列；收到所有相关
stream/cut退休确认并越过channel迟到边界后受控回收。若验收要求最终计数零，应
通过该确认回收实现，不能用定时清空替代。After多后继依赖同理。

全局证明推荐分两层：
1. **源封口**：每个requester在真实guest退出/清理完成后声明业务根请求cut；所有
   endpoint保持服务。跨socket按实际流列cut，不能按reqId数值推断不同流完成。
2. **责任完成与信道封口**：cut内父请求和其因果后继到达/完成；对每条有序路由
   发marker并确认收齐此前消息。forwarder/多个发送者/独立response队列必须分别
   纳入，不能仅假定单个ZMQ连接FIFO覆盖整个多跳系统。可用显式seq watermark与
   outstanding责任账本；若现有wire无sequence，B新增可靠控制描述符。

全部requester sealed、全部Home live零、所有channel cuts确认、无输出/IO、
prepare版本仍匹配，leader才发close commit。leader来自固定membership的节点，
不是“最先本地退出者自行决定”。控制消息保持幂等，不等待自身构造的业务ORDER。

Requester先退出的两种情形：
* 正常：仅停止CPU demand，EP/transport与callback继续，仍能收grant、Clear、
  atomic结果及revoke；待自身责任完成再sealed。
* 非正常进程消失：没有受控交接就不能假定Clear/Done/数据已发布。Home保留
  RECOVERY_BLOCKED并输出身份/依赖；必须原session恢复或经设计的取消/数据交回
  协议。不能因为PeerExit到达而让Home替它ack。

避免互等的关键：**requester可以先封根请求，但不能停止响应服务；Home可以报告
零责任，但不能先关闭输入。** 准入仍允许cut内因果后继，不能“sealed后禁止所有
消息”挡住自己的Clear、after、split/upgrade等收尾。

## 6. 时间与事件推进

现有问题入口：ubio_main.cc:6159的dataPlaneActive以及:6207、:6244等条件。
改为按实际依赖分别决定：`homeServiceAlive`、`cacheEndpointAlive`、
`transportOpen`、`localDemandEnabled`，禁止仅把前者等同`!gem5Done`。

Home服务存活期间应继续：controller wakeup、精确lease expiry、tombstone管理、
Recall/Invalidate/grant retry、fair/resident replay、H64 retry/coverage/必要fill、
MetaRNF deferred、DSM read/write callback、pendingGrantReads、after wake、可靠输出。
后台扫描等可选维护可以停，但已接纳操作依赖的扫描不能无主遗留。

PDES继续从**全部仍活着的服务端点**取SafeTimestamp；只有明确通道关闭和在途
工作已交接后才移除对应bound。已无CPU不代表不用gem5端口（MetaRNF仍可能存在）。
保持positive lookahead心跳；不能用++tick越过safe bound或无限跳UINT64_MAX。
空闲时有入口预算的同tick maintenance仅处理已就绪/已到期工作；wall clock仅限
流重试/诊断，不能变成模拟lease时钟。每轮限制callback数量、禁止重入扩张；
HomeOrder与IO回调产生后继时留到下一轮，并撤销本轮prepare。

诊断分开记录`no_safe_time`、`no_protocol_state_change`、`no_business_commit`：
退出期间不再提交是正常现象，判stall应依未完成责任及其年龄/重试而不是commit。

## 7. 失败与恢复，不以shutdown当恢复

* 有界资源、有限每轮工作量，**不等于重试N次就丢责任**。指数退避/预算后转
  RECOVERY_BLOCKED，保留身份、payload和依赖，定期状态查询；peer恢复可继续。
* ACK/prepare/close丢失或重复：同generation/nonce重传、幂等回复；错误轮次不动
  live状态。短wall quiesce窗口只用于重发机会，不能证明数据静默。
* IO永久失败：冻结依赖它的事务与quiesce，输出错误及buffer owner；若可重试用
  原payload重试，不返回零数据。成功但ack丢失通过终态查询，禁止重复持久化提交。
* peer不可达/永久故障：安全与有界结束不能同时凭空保证。没有crash recovery或
  已验证事务undo时，正确结果是drain BLOCKED/NONPASS，不是协议自动杀进程。
  harness停止预算外实验属于外部失败收集，不能记作协议完成。
* 事务abort由guest运行时/已定义恢复接口决定。必须区分未提交undo、已WAL commit
  roll-forward、已发送但结果未知；本计划不新增未验证abort机制。成功业务退出后
  的cache/ORDER尾流仍需真实完成，不能“abort已经结束的事务”绕开drain。

## 8. 两级代码改动与兼容性

### A：受限P6最小安全修复（不是一行gate修复）

保持所有gem5服务端点到全体guest真正退出/清理且全局服务静默；由P6 runner/配置
协调关闭许可，复用现有drain/control路径，不改变coherence成功语义。

* `apps/tigon/sim_config.py:87–115`：当前真实guest exit后m5.drain并结束；新增
  endpoint hold/服务模式及全局许可后结束，核实DrainManager服务事件兼容。
* `apps/tigon/run_sim.py:235–334`：编排epoch/cut/ack收据及最终门禁，不能靠睡眠
  或仅“所有guest.log含exit”给出许可。
* `UBAdapter.cc:2355–2399`及EPBackend::serviceOuterOrder：服务模式保持心跳、
  response/retry/ORDER；guest停止不销毁EP。新增只读typed drain snapshot。
* `ubio_main.cc:5113,5471–5499,5552–5568,6120–6253`：拆状态/gate，延迟
  PeerExit启动；所有依赖H64的服务不提前停止，输出和IO纳入关闭许可。
* `PeerExitCoordinator.hh:31,60–69` / `.cc:134–145`：保留现有可靠notify/ack，
  start/finalize外加真实关闭授权前置条件；**不重定义PeerExit v1为全局证明**。
* networksim_main.cc:438–471、484–505：现有all-NetworkExit+FIFO空仅作末级
  transport条件，不当作Home静默证明；在它之前必须有上层关闭授权。

A适用受控无crash单campaign、固定membership。若服务模式不能用现有接口安全
实现，停止A并转B，绝不回退到“gem5已死但忽略H64”的伪最小方案。
估计生产改动400–800行、测试/收据500–900行，8–12文件，3–6工程日加实测时间。
估算不是承诺；gem5 drain服务语义是主要不确定项。

### B：显式quiesce协调器（推荐最终方案）

在A基础上新增独立`ServiceQuiesceCoordinator`及类型化消息/账本，避免在ubio_main
继续堆布尔值。实现membership generation、root seals、channel cuts、可撤销
prepare、close commit/ack、blocked原因及HomeDrainSnapshot。

具体范围：新增coordinator .hh/.cc；protocol/CoherenceMessage.hh及gem5镜像
（版本化能力、消息ABI测试）；UBIO/UBCCController.hh/.cc/ubio_types.hh的责任
快照；H64/BackstoreHostH64/MetaRNF与DSM store的pending查询；UBAdapter/EPBackend
与sim_config的service mode；network forwarding关闭屏障与测试。
预计生产新增/改动1200–2400行、测试1000–1800行、15–25文件，约1–2周加矩阵。
不包含Home服务进程化或crash持久化恢复；若加入后二者需单独架构设计/估算。

兼容性：
* a06冻结不动，新candidate、新SHA；无live热切协议版本，配置显式记录effective。
* YCSB/UBCC沿原数据/权限/ORDER合同，改变的是退出许可，不修改业务事务顺序。
* PeerExit v1可靠关闭机制继续用于最后阶段，新语义独立版本，旧peer组合在启动
  时明确禁用新模式或拒绝配置；不在退出阶段临时猜测能力。
* H64是硬依赖，不可旁路metadata读取或把host缓存当权威替代；测试必须覆盖cold fill。
* HA使用同一生命周期协调框架，但snapshot必须来自HAController/HA adapter自身
  责任（permission/publication/ack），不能复用UBCC计数假定等价。
* 多socket不能由socket0零责任代表其它plane；coordinator必须聚合所有参与plane。

回滚：只换下一次实验的候选/配置，原a06与新失败收据永久保留；关闭运行前记录
源patch与manifest。禁止运行中关闭quiesce或切回旧binary去抹平live责任。

## 9. 测试与验收矩阵（实施后全部Docker-only）

|层级|用例|关键判据|
|---|---|---|
|old-fail/new-pass|两node：home本地PE先完成，远端退出清理再RS读|旧版命中post-exit丢弃；新版真实payload/Clear/ORDER完成，原身份不变|
|确定性|迟到RU、Atomic LL/SC、Upgrade/Done、WB/owner return、Release|每类有唯一owner；重复不双commit；禁止cut外新根但允许尾流|
|H64/DSM|迟到请求需要cold fill、pending write、MetaRNF、dirty recall|端点继续服务，值oracle正确，callback/IO零责任后才关闭|
|quiesce reference|prepare后迟到消息、跨socket、重复/错轮cut|prepare撤销/重做，不提前close；控制credit不自阻塞|
|fault injection|ReadResp/ClearAck/AtomicAck/prepare/close各丢一次、重复、乱序|故障解除后原请求完成；关闭幂等；有限故障无需重启|
|持续故障|peer不可达/IO不完成、解除故障|保持BLOCKED及payload；不PASS、不清责任；解除后继续|
|PDES|所有CPU停止仍有Home IO、同tick空闲、输出背压|安全时间合法推进；有界maintenance；无无界callback|
|原失败|8n1s TPC-C32off，随后独立同配置再一批|8×32、真实进程退出及全局drain；不能以phase=exit替代|
|业务回归|YCSB 2n1s64、8n1s32，均on/off|原oracle+逐plane ORDER/UBCC/IO/transport门禁|
|业务回归|TPC-C 2n/4n/8n1s32，均on/off；2n2s32 on/off|全部node提交/值/WAL/ring、退出与drain通过|
|兼容|既有RU/atomic/order/PeerExit/HA reference；HA代表性drain|不破坏旧路径/消息ABI；不混profile完成条件|

注入必须有命中收据；test fixture要真实创建unfinished obligation，不能仅塞假counter。
针对RS测试不能只返回无数据grant；dirty场景用精确64B oracle。有限故障pass与
持续故障blocked分别计，不把预期NONPASS改写PASS。

必要trace/counter：session/generation/node/socket/reqId/homePA/base+reserved epoch、
ORDER stream/seq/parent/after、operation/phase、admit/send/receive/terminal/ack/retire、
owner、quiesce cut/prepare版本/撤销原因、每类live和terminal数量、IO/output/channel
水位、last_protocol_progress_tick、safeTs、wall age。按目标/退出窗口限流保留独立
sidecar；重要生命周期事件不可因普通百万行cap耗尽而丢失。

成功必须同时满足：业务正确、自然退出、合法global drain、无live责任、terminal
依确认退休、控制/IO/transport最终闭合、无错误drop/重复提交、所有SHA/配置一致。
失败：任一责任无推进者、错误cut通过、丢有主请求、值错误、异常退出、未解除
stall、OOM或证据缺失分别分类。OOM不是协议证明；no tick/no commit不单独定性。
失败先保存live/capture/各存活组件BT/精确PID，再按项目规则停止；禁pkill/killall。

## 10. 风险与审阅决策

主要风险是gem5“用户停止但服务仍活”的event/drain语义、H64对已drained cache的
依赖，以及channel cut跨多跳/多输出队列的覆盖。A开发快但只适合固定受控拓扑，
不能普遍保证crash或混版本；B侵入较大但责任、轮次、失效路径可独立测试审计。
无论A/B，等待所有节点都退出后再服务会构成循环依赖，绝不可采用。

建议批准B架构及不变量，实施先交付A范围的确定性复现和服务保活，再完成B协议
证明与故障矩阵。若只批准A，应明确标注P6受限修复而非全面生命周期修复。
本文件不批准扩大cap、强清锁/ORDER、协议abort或自动shutdown；不更改a06。
