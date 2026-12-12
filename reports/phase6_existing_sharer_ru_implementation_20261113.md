# P6 existing-sharer RU：实现与验证进度

分支：`fix/p6-existing-sharer-ru-20261113`。未 commit。
本任务基线是已有 dirty 工作树的逐文件快照，不是 HEAD；既有改动不计入下面行数。
基线、逐 Stage patch、numstat、构建和测试收据：
`build/tigon/existing-sharer-ru-20261113/`。
原 64tx `sim-2n1s-1794516966285036848` TIMEOUT（48/42）保留不变。

最新4路48GiB内存归属批次：4/4 PASS、0OOM，15秒原始序列完整，峰值17.95–18.96GiB，
主要为两个gem5用户态heap且峰值出现在run_end阶段；不是日志page cache。
详见`reports/phase6_candidate09_memory_attribution_20261118.md`，包含0/10/50/100%进度、
阈值首次越过tick/commits及PSS增长斜率。该新观察批次不撤销此前18/17失败。

最新4路32GiB运行见`reports/phase6_candidate09_4way32g_20261118.md`：
24个尝试后宿主full PSI avg10=0.65%触发保护；最终14PASS、9资源OOM、1压力保护停止、
0已确认非OOM协议FAIL。MemAvailable最低784.760GiB，未突破200GiB保留线。
第7/8批未启动；不操作gunicorn/lab-web或Tier A，不改oomd配置；原18/17FAIL仍未闭合。

2026-11-16受限内存8路复现已执行4批共32个：0 PASS、0非OOM FAIL、32资源OOM。
每run6GiB限额全部实际生效，sampler2GiB且最多2并发，无sampler OOM，未操作Tier A清理容器。
详见`reports/phase6_candidate09_bounded_parallel_20261116.md`逐label结果及退出前采样。
这些OOM不算协议FAIL、不覆盖原18/17；当前先需定位gem5内存增长，不能在相同预算下
继续追加尝试并宣称业务稳定性结论。

最新诊断续作见`reports/phase6_candidate09_off64_stall_capture_20261115.md`：
同配置原样09 off64复现64/64 PASS（9614.637s），观察副本亦通过；原18/17停滞未复现。
已捕获可离线解码的guest全线程栈、正常64/128同sim阶段事务/read-write sets，
但没有原失败冻结点的唯一锁owner/等待链。共享功能读不作为一致锁字证明。
没有改协议或宣称唯一根因；报告列明确证据缺口及条件化修复方案。

## Candidate09 十格业务矩阵最终收据：9 PASS / 1 TIMEOUT

**本轮十格执行和收集已经完成，但修复不能全部验收：2n1s 64tx off仍失败。**
2026-11-14 17:20 UTC封存；全部编译/模拟/诊断执行在远端标准Docker镜像内。
新矩阵只改编排与日志观测，candidate09协议二进制未修改，没有5-seed或commit。

|格|最终状态|wall秒|sim秒（见口径）|最终commits|ring / WAL / drain|run ID|
|---|---|---:|---:|---|---|---|
|2n1s 64tx off|**TIMEOUT/FAIL**|43206.282|0.467007708500|18/17|缺失 / 100096、97011 bytes / 缺失|`1794633337468533319`|
|2n1s 64tx on|PASS|9849.020|0.103968605736|64/64|全部通过|`1794614534045850522`|
|2n1s 128tx off|PASS|22409.100|0.194699449412|128/128|全部通过|`1794633337862132993`|
|2n1s 128tx on|PASS|23463.285|0.195747367910|128/128|全部通过|`1794624383427399913`|
|2n2s 32tx off|PASS|19406.563|0.179461851756|32/32|全部通过（含各socket责任）|`1794633338212427725`|
|2n2s 32tx on|PASS|21021.712|0.197165059818|32/32|全部通过（含各socket责任）|`1794633338569209265`|
|4n1s 32tx off|PASS|12018.318|0.076022041740|32×4|全部通过|`1794633338931413311`|
|4n1s 32tx on|PASS|11941.937|0.075308570752|32×4|全部通过|`1794633339280869835`|
|8n1s 32tx off|PASS|16604.818|0.079869042244|32×8|全部通过|`1794633339637766647`|
|8n1s 32tx on|PASS|18463.802|0.079967714756|32×8|全部通过|`1794633339992843761`|

sim口径：PASS使用所有node的`drain.json/end_tick`最大值除1e12；FAIL使用最后线程采样
`467007708500`除1e12，最后责任日志tick为`467301945500`；不是ROI或性能收益。
PASS均有真实`result.json/passed=true`、目标commit sequence、非空WAL、ring head=tail且count/ready=0、
自然guest退出、global drain、ORDER及UBCC责任检查。YCSB仍是commit-sequence oracle，非完整值oracle。

### 唯一阻塞格与实证

阻塞对象：
`jobs/matrix09-2n1s-64tx-on0/build/tigon/sim-2n1s-1794633337468533319/result.json`。
命令：`ru_campaign.py --combine 0 --nodes 2 --sockets 1 --transactions 64 --candidate stage3-candidate-09`。
`elapsed_seconds=43206.28168675001`，所有`exits_before_cleanup`为null，runner按原43200s期限清理。
没有人为kill；原64tx FAIL、08/07失败及本次18/17失败收据全部保留。

- 最后成功提交guest ns：node0 `1000000000034040752`，node1 `1000000000034553594`。
  此后超过0.43s simulated time仍无成功提交；不能解释为普通慢跑。
- 全流`RU-RECOVERY`与`RU-RECOVERY-BLOCKED`均0。本格没有证据证明卡在split恢复状态。
- 截止前home0 `outstanding=0,pending_requesters=0,resident_waiters=0,tombstones=0,atomic_active=0`；
  home1同样无outstanding/waiter，有短暂atomic replay result/ack责任。
- home0 LL/SC success推进到`84376/84268`，home1推进到`77534/77533`；
  ClearAck证据89166/77087，证明底层操作继续完成，而非只有tick泵动。
- 只读attach两次：home1某次看到已committed AtomicReq reqId43002，其后消失；home0后续看到
  `PA=0x10014540,reqId=72057594037961771,GRANT_HANDSHAKE/WAITING_CLEAR`，更晚终态又消失。
  未观察到固定PA/reqId持续占槽。证据在封存包`audit-candidate09-off64-home*-v2.txt`。
- worker PC在load/CAS/TwoPLPasha迁移访问间变化。`0x42d138/0x4ca708`=platform::load，
  `0x42d4e8`=platform::cas，`0x50d8ac`=TwoPLPashaHelper::get_migrated_row附近；
  guest.err NO_WAIT abort持续。**具体阻塞是事务/迁移重试无成功提交；尚未锁定哪一个metadata状态
  或释放缺口造成它，不能宣称RU死锁根因已找到。**

下一步实际诊断对象应固定为这份失败的metadata/migration重试：增加只读的失败分支/锁owner/version
定向观测并复现相同off64配置；不改变seed、不重启原run、不让128off的PASS抹除失败。
本轮按用户要求已继续并完成所有其他格。

### 每格恢复计数、SHA及封存

- 8n1s32off全流EP：`split_data=2,ready_local=2,complete=2`（node4），home输出
  `split_required=2`。这些是日志事件数，不等于去重请求数；UBIO可能双日志。
- 其余新八格全流RU恢复事件为0。旧09 on64/on128为保留日志未见恢复；这些旧日志曾触发16MiB
  截断，不能把0当严格全流覆盖。逐格`recovery_scope`已写summary。
- gem5：`17e06989cc86b7f3d964d96a69629f4386588e523f849fe5eb078da0495cd253`
- UBIO：`4f2fc05fad59395ae3124f5c70d8c9c0da52d832ce9907f16150b22f05bdba2c`
- guest：`4bfa44e8b3e635b7ff6451cccc3c1960d0f95e28f52baea9146bcc7384314b0c`

远端`matrix-summary.json`为逐格最终选择和所有历史run，`matrix-complete.json`明确9/1；
`matrix-results.md`列逐格ring/WAL/drain、恢复计数、失败检查和SHA。
完整收据封存：远端`matrix09-sealed/`，已回拷本地
`build/tigon/existing-sharer-ru-20261113/matrix09-sealed/`，**653文件SHA全部校验通过**。
每格子目录包含`result.json`、`audit.json`、环境/命令、日志、PC、WAL和drain等。
选格固定优先`matrix09-*`独立run，避免后续旧gated重复格完成导致summary切换收据。

本节覆盖后文早期“尚无业务收据”的历史状态。Stage2/3其他版本/恢复门禁仍未全部闭合。

## 业务矩阵续跑与编排审计（2026-11-14）

本轮只修改编排/观测脚本，candidate09 gem5/UBIO/guest SHA不变。

- `candidate09-on0` 的 `WAIT_STAGE1` 来自旧脚本硬性等待
  `final08-on0/build/tigon/sim-2n1s-1794604736505614962/result.json`。
  `/dependency` bind mount正确，文件确实尚未生成；不是状态JSON丢写。
- `candidate09-on1` 的64tx已PASS，**9849.020s**，sim终点
  **103968605736 tick = 0.103968605736s**；两节点各64提交，ring/WAL/drain全部通过。
  其128tx在实际执行，并非gated误报。08/07 on128亦有实际进程，旧summary只是过期。
- 新 `ru_gated_campaign.py` 支持不带dependency及单格`--cases`，独立格失败不阻断其他格。
  没有在线替换旧run输入。新 `matrix09-*` 八格单独workspace使用同09二进制，
  CPU 256–511分成八组，已启动64off、128off及三个拓扑32tx on/off。
  已有09 on64/on128不重启、不替换。旧WAIT容器及其他旧run均保留。
- 旧runner日志16MiB后停止写正文，最终才flush terminal tail；旧UBCC周期日志不能视为当前。
  新runner新增`*-live.json`连续保存ORDER/Home/UBCC状态和全流RU-RECOVERY计数，
  未改仿真事件和协议参数。
- 对08 off64精确UBIO PID11/17做read-only attach后detach。直接读取匹配头文件类型，
  两home的outstanding/resident_waiters/pending_requesters/write_reservations/atomics/live ORDER
  均为0，样本位于远端`audit-final08-off64-home0-v5.txt`及`...home1.txt`。
  两worker仍有CAS/表访问和NO_WAIT abort循环，60/54提交未变；目前证据是事务层重试停滞，
  不能称为已证实的RU outstanding死锁。原43200s deadline保持。

远端`ru_matrix_audit.py`每次重新扫描真实run/result，原子写`matrix-summary.json`，
保留`audit-history/`两次采样差值；`matrix-results.md`给出逐格wall/sim/commits/ring/WAL/drain、
RU计数口径和SHA。`p6-ru-matrix09-watcher`每300s更新，十格终态后写`matrix-complete.json`。
没有kill、重启既有仿真、运行5-seed或commit。

## 续作：candidate09 精确前驱退休

审查发现 candidate08 在收到任意 ReadResp 后删除同 PA 的所有已完成前驱。
这会删除请求发出后才完成、尚未被 home 验证的前驱。candidate09 改为：

- 只退休该请求 descriptor 中携带且 identity 精确相同的已完成 `after`。
- `SplitRequired` 已证明父请求通过 after admission，在转入 split 子请求前退休同一凭证；
  子 RS 的响应不清除与它无关的前驱。
- 重传先于已排队 wake 通知到达时，home 在成功消费 receipt 后删除对应 waiter；
  wake 扫描也识别已满足的请求，避免等待已经消费掉的 receipt。

增量：相对 `delivery-v2` **+46/-12**，5 文件；快照
`candidate09/{diffstat.json,stage.patch,manifest.json}`。
当前相对 dirty 基线合并增量 **+1400/-73**（不含本报告）。
下面旧 Stage 表记录先前冻结值；最新按文件数值以 `delivery-diffstat.md/json` 为准。

候选 SHA：
- gem5.fast：`17e06989cc86b7f3d964d96a69629f4386588e523f849fe5eb078da0495cd253`
- UBIO：`4f2fc05fad59395ae3124f5c70d8c9c0da52d832ce9907f16150b22f05bdba2c`

|candidate09 验证|结果|证据|
|---|---|---|
|RU/Upgrade wire/ledger单测|PASS|`stage3-units-09.log`|
|精确丢失/重复/迟到矩阵|7/7 PASS|`fault-matrix-stage3-candidate-09/results.json`|
|2n1s YCSB 2tx off + drain|PASS，626.132s|`sim-2n1s-1794605510611461383`|
|2n1s YCSB 2tx on + drain|PASS，696.547s|`sim-2n1s-1794606136946686086`|
|2n2s 字节oracle，显式split|PASS，19.150s|`sim-2n2s-1794606890567674087`|
|显式peer-v0预选legacy split|PASS，18.124s|`sim-2n1s-1794606909862949609`|

远端已在跑的07/08产物保持原样。最近采样08的64tx off=12/12、on=8/10，
07 off=13/10、on=16/16，均未产生最终PASS收据。candidate09 尚无64/128业务收据。
candidate09 已上传到独立 `candidate09-inputs/`，由
`p6-ru-candidate09-gated-on0/on1` 等待对应08的64tx收据；前置失败即阻塞，
通过后依次运行09的64/128及2n2s/4n1s/8n1s。未覆盖任何正在运行的输入。
**本次精确退休修复不等于多前驱容量协议完成**：未被某次Read携带的更早前驱仍需
可重放、精确确认的退休机制；不能按reqId数值或TTL批量删除来假定已完成。

## 当前结论

- **Stage 1：核心恢复实现与定向门禁已通过；旧 Stage1 候选 64tx on/off 均完整 PASS。**
  尚不能把 Stage2/3 最终版本的业务矩阵一并记作通过。
- **Stage 2：部分实现并经单测/定向验证，未完成全部门禁。**
  已有前驱登记、home after 校验、实际完成唤醒与 clean-owner/dirty 判别；
  复杂多前驱、跨 socket 乱序 after 的端到端故障矩阵仍缺。
- **Stage 3：部分实现，精确丢失/重复/迟到矩阵通过；未全部完成。**
  事务 undo/WAL/upcall 未建立，事务 abort 明确禁用，使用 RECOVERY_BLOCKED；
  自动能力协商、真正旧二进制混跑、home BUSY/前驱永久卡住后解除的完整门禁仍缺。

## 实现

### Stage 1

1. `rucomb=1` existing-sharer data-bearing RU 保持 Read 身份，复用原
   INVALIDATE → GRANT_HANDSHAKE → data ReadResp → Clear/ClearAck。
2. `rucomb=0` 返回版本化 `SplitRequired`，HomeOrder 保存父责任而不占独占 slot。
   EP 将 PendingRead 原上下文移交 RURecovery；RS/Clear 与 Upgrade/Done 使用独立子 ID，
   但保持原 ORDER stamp、父 reqId/baseEpoch。没有把 UpgradeAck 当数据。
3. 原 RU 的 UC 数据仅在 snapshot、有效许可齐备时交付。实际 HNF Final publication
   observer 之后发 UpgradeDone，收到完成确认后退休父 Grant child。
   最早版本的 observer 使用了 occupancy_socket_id=-1 导致等待，失败已保留并修复。
4. 接收端校验 line/route/epoch/ORDER；旧 admission status 不覆盖已到达 grant；
   request descriptor 在发送前登记。UBIO 明确返回 RetryLater，避免该路径静默 BUSY。
5. runner 默认 UBCC rucomb=1，HA-VI原生permission路径；记录 requested/effective，
   检查逐 HNF `ubcc_ru_combine`。独立 UBIO/gem5 参数和 SHA，不替换原冻结 binary。

### Stage 2

1. EPSNF replacement/publication 在接纳时登记 per-homePA 前驱，跨本节点 socket 共用
   backend表；实际写回确认及可靠 Comp 输出后完成前驱并唤醒 retry。
2. ReadReq携带稳定 after；home未知/未完成 after 返回 WAIT_AFTER并保存有界waiter。
   完成通知发送失败保留waiter；原请求同身份重传补偿通知丢失。
3. 前驱receipt无TTL，容量不足背压；父请求已验证after时，split子RS不再重复消费。
4. `processEvict`先读取原owner/dirty再移除bit，避免先清bit后误判dirty owner。
   handleEvict传真实sourceSocket，pending不再当完成；清shared本地丢弃与owner-return分开。

已知未闭合项：`handleEvict`旧接口目前没有生产调用者，不能以其代码存在证明clean-owner
端到端覆盖；AfterLedger消费/多后继与多前驱链需要进一步验证；版本兼容不能只靠总wire size相同。

### Stage 3

1. read重传保留原reqId/epoch，8次主动重试后降频并记录RECOVERY_BLOCKED；
   held-snoop Upgrade重试预算耗尽不再fatal退出，继续同身份恢复。
2. read payload cache仅在真实Clear或匹配完成凭证后回收；曾出现credit耗尽的新超时，
   已保留并修正，未用扩容掩盖。
3. 明确peer-v0配置在直接RU admission前选择HNF legacy RS→Upgrade；单line通过。
   **这是显式配置回退，不是动态能力协商，也不是已完成新旧binary互通。**
4. 不合法split payload保留原责任并输出`txn_abort=disabled_no_verified_undo`，不伪造成功。
   revoked snapshot + accepted upgrade仍可能停留恢复阻塞；该分支还需完整再验证协议。

## 测试结果

所有编译/执行在`ubcc-dev:ubuntu20.04` Docker内。

|测试|结果|证据|
|---|---|---|
|RU combine controller on/off、重放/epoch/Clear-only提交|PASS|`scripts/run_ru_combine_test.sh`、`stage3-units-08.log`|
|真实Upgrade wire + HomeOrder父子闭环|PASS|`tools/ru_recovery_test.cc`、`stage3-wire-test.log`|
|after未知/错epoch/错node/容量背压、dirty不可Evict|PASS（单测）|`tools/ru_recovery_test.cc`|
|wire ABI|PASS|`tools/coherence_message_abi_test.cc`|
|outer order reference|PASS|`tools/outer_order_reference_test.cc`|
|capacity waiter原回归|PASS|`capacity-regression.log`|
|2n1s显式split字节oracle，64B仅byte7变为167|PASS|`sim-2n1s-1794593245803434254`|
|2n2s同line/字节oracle|PASS|`sim-2n2s-1794598106564032901`|
|最终candidate08精确故障矩阵|7/7 PASS|`fault-matrix-stage3-candidate-08/results.json`|
|连续丢10个UpgradeResp及notify|PASS，进入blocked后恢复|`sim-2n1s-1794603856216419286`|
|重复ClearResp child5|PASS|`sim-2n1s-1794603914574174830`|
|持续丢RS child5 ReadResp|NONPASS/60s timeout，责任保留、无协议shutdown|`sim-2n1s-1794604073099769358`|
|显式peer-v0 legacy split|PASS|`sim-2n1s-1794602089714937797`|
|Stage1候选64tx on|PASS，9803.724s，64/64|远端`sim-2n1s-1794594011331823400`|
|Stage1候选64tx off|PASS，10502.394s，64/64|远端`sim-2n1s-1794594010946507616`|
|Stage3候选2tx on|PASS，682.558s|`sim-2n1s-1794600176231634337`|
|Stage3候选2tx off|PASS，585.228s|`sim-2n1s-1794602449739522150`|
|最终128tx on/off、多拓扑32tx on/off|待业务矩阵收据|远端gated campaign，前置失败即BLOCKED|

故障矩阵要求`fault_hit && recovery_complete && functional_pass`，不能只加载fault rule。
早期部分Read/Clear丢失命中初始化reqId1，不能记作split child故障通过；后续精确reqId5/6已重跑。
最终7项：on ReadResp/ClearResp丢失；split RS ReadResp丢10次、ClearResp丢1次、
UpgradeResp丢1次、ReadResp重复、UpgradeResp迟到。均有真实UBFAULT-TRIGGER与父RU complete。

Stage1 64tx的on RMW=11439/12820，ring head=tail 22/21；off RMW=12632/13363，
ring head=tail 17/16；count/ready/queue=0，WAL非空、自然退出、global drain与责任检查全部通过。

## 冻结产物 SHA

|候选|gem5.fast|UBIO|
|---|---|---|
|Stage1 business candidate05|`37e1e0be43a18e7e72c96edfe736b21c01da663444c7b0abcf03b65f3ff65ae7`|`20a5d86dfcdb0dd401e84847004784abd1855ff2978ecea0b0687eaf61ff798a`|
|远端latest gated candidate07|`6b913d6facc1e6a488cd813d88f45931db2fb61a23704b8ae989f26375fa3c6d`|`34a57b70fa8bd498791c7623e135b9fe731b4b0e87d4320c04478a38b076caec`|
|本地最终candidate08|`2d7df4933843176343133bd0b07ed8d26e6ce23a9307c64811e49025ca9342eb`|`34a57b70fa8bd498791c7623e135b9fe731b4b0e87d4320c04478a38b076caec`|

07与08差异：active pending-Grant/Clear不再被随后登记的同PA前驱挡住。08不能借用07的业务结果。
guest保持`4bfa44e8b3e635b7ff6451cccc3c1960d0f95e28f52baea9146bcc7384314b0c`。
HA-VI/TC230公平比较功能哨兵尚未重跑；历史2373.8→2036.0ns/op和195/195不计本轮结果。

## 实际 diffstat

逐Stage是本任务保存的相邻快照，用`git diff --no-index --numstat`计算；
不以`git diff HEAD`把原335个dirty文件归入本任务。Stage3末尾含交付工具补充。

|阶段|新增|删除|
|---|---:|---:|
|Stage1|754|39|
|Stage2（相对Stage1）|280|32|
|Stage3交付（相对Stage2）|350|20|
|最终合并增量（相对dirty基线）|1366|73|

Stage合计有中间代码再修改，不能与最终合并diff简单相加。
按文件完整表：`delivery-diffstat.md/json`；含isolated gem5副本与wire镜像，不含构建产物、
原既有改动或本文。最终实现主表32+文件，所有原始增量patch与manifest可复算。

## 运行位置和复现

远端：`/mnt/data-xfs/cgc/cc-ep-remote/p6-ru-fix-20261113`。
Stage1 jobs用0–31/32–63；latest gated jobs用64–95/96–127，不kill既有run。
每run 32MiB/file、512MiB/run、2GiB reserve；43200s deadline，失败收据保留。

```sh
docker exec p6-tigon-20261108 bash scripts/run_ru_combine_test.sh
docker exec p6-tigon-20261108 python3 apps/tigon/build_ru_candidate.py --name NEW_UNIQUE_NAME --jobs 4
docker exec p6-tigon-20261108 python3 apps/tigon/ru_fault_matrix.py --candidate stage3-candidate-08
```

构建脚本不覆盖`build/bin/ubio`、旧gem5-validate.fast和原64tx FAIL目录。
生产EP变更当前在isolated树；主gem5只同步了ABI镜像，尚未把整个协议patch推广到其他交付树。

## 仍需关闭的门禁

1. 最终candidate08的64/128 on/off及2n2s/4n1s/8n1s 32tx on/off完整结果。
2. after乱序、通知丢失、多个前驱/后继及容量满的真正端到端测试；当前部分只有ledger单测。
3. dirty/clean-owner替换的显式完成及跨socket精确观察，不把普通字节oracle当全部驱逐覆盖。
4. Upgrade stale/accepted后snapshot撤销的可继续恢复；不可只无限blocked。
5. 自动能力协商/真实旧节点混跑；当前只测显式v0预选split。
6. 若要事务abort，需独立undo/WAL/upcall patch和验证；本轮禁用abort，明确RECOVERY_BLOCKED。

因此本轮**不宣称Stage1/2/3完整验收全部完成**；核心Stage1已通过直接恢复及64tx双路径，
Stage2/3有实装和定向证据，但上述完整门禁仍待闭合。
