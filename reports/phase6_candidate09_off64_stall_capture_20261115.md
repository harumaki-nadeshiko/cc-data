# Candidate09 off64停滞诊断：已捕获正常对照，尚未复现原停滞

## 结论与范围

本轮仅诊断，未改协议/guest控制流或返回值，未commit。
**原18/17失败没有重新命中，因此不能给出已证实的唯一等待对象或唯一根因。**
原失败进程已由原runner超时清理，没有checkpoint/guest core。其terminal后的零delta不是活进程冻结。
新同配置原二进制复现PASS不撤销原失败，也不证明问题已修复。

## 实际执行

冻结候选09 simulator `17e06989cc86b7f3d964d96a69629f4386588e523f849fe5eb078da0495cd253`，
UBIO `4f2fc05fad59395ae3124f5c70d8c9c0da52d832ce9907f16150b22f05bdba2c`，
guest `4bfa44e8b3e635b7ff6451cccc3c1960d0f95e28f52baea9146bcc7384314b0c`。
业务保持2node/1socket、rucomb0、64tx/节点、keys16、cross100、原sleep_on_retry=true。
没有指定新seed或跑5-seed。Executor的初始random来自this地址（Executor.h:47），
重放还受线程调度影响；“同配置”不等于可确定性重现原schedule。

|观察|run ID|结果|wall秒|
|---|---|---|---:|
|原样09 off64，无新观测binary|1794679861712264442|PASS，64/64|9614.637|
|guest GDB listener隔离副本|1794680733775941679|调试连接失败，gem5-0 SIGSEGV|509.033|
|observer v1|1794682254588322759|PASS，64/64|8731.831|
|observer v2 off64|1794682664801800797|PASS，64/64|9500.859|
|observer v2 off128对照|1794682665148036227|PASS，128/128|18517.434|
|observer v2另一off64捕获尝试|1794694290405832688|PASS，64/64|9477.976|

调试连接失败严格与协议FAIL分开，未把它作为原停滞复现。v1首次启动缺UBIO退出，
缺失文件补齐后启动的实际run如表；首次孤立输出目录不算活run。
v1快照名称未含PID，两node同tick写冲突，其内存快照无效，未用于对照。
v2含PID修复观测输出冲突，没有协议变更。

## 快照能力与边界

在隔离mount替换Observe.hh，已有P3观察event内检查宿主request文件，导出：
所有6个guest context的PC、x0..x30、SP、status、insts，以及映射的私有内存页和
共享前512KiB页面。SETranslatingPortProxy使用Never allocation，未写guest寄存器/内存。
没有增加模拟event或guest指令；host导出仍会改变wall及可能的跨进程schedule，不能承诺无观察扰动。

快照转换AArch64 ELF core，用原guest DWARF离线gdb-multiarch恢复栈和Executor/transaction。
**私有栈/事务可解码；共享缓存行功能读出现非metadata位形，不能用作一致锁word/owner证明。**
例如某些decoded锁字实际呈ASCII value字节，故明确标为ADVISORY，不据此声称数据损坏。
后续若命中停滞，必须从对应HN/cache或权威home存储交叉验证metadata快照。

## 同sim阶段对照：tick=42007708500

以下均为自然推进且最终PASS的样本，不是原失败等待链。

|样本|worker事务/提交|栈/阶段|pendingResponses|abort_lock|
|---|---|---|---:|---|
|64 node0|txn27，commits25|abort → release_migrated_rows → release_migrated_row → MetadataShared::unlock → metadata_atomic64::store → token CAS|0|true|
|64 node1|txn1099511627801，commits23|remote read/data copy，key_offset5|0|false|
|128 node0|txn26，commits24|take_read_lock_and_read / data copy，key_offset6|0|false|
|128 node1|txn1099511627798，commits20|release_migrated_row → MetadataShared::lock → token CAS|0|false|

64 node0 read set10，write set3，query keys `{4,19,2,17,13,26,10,18,9,30}`，
UPDATE索引3、6、7；对应写key17、10、18。smeta参数VA=`0xfffff00100c0`。
这仅识别该正常abort样本触及的锁，不是失败run的唯一锁。
所有线程完整栈在`compare-64-24-42g.txt`/`compare-64-30-42g.txt`，
对应128在`compare-128-24-42g.txt`/`compare-128-30-42g.txt`。
main在Coordinator监控，logger在group-commit sleep，manager在stopFlag等待，
dispatcher在ring fetch/poll；这些辅助线程状态本身不是根因。

原失败保存的事实仍是：18/17成功提交后load/CAS/abort继续，RU-RECOVERY=0，
ClearAck继续，home per-PA事务可退休；尚无同一锁owner/事务write-set在原失败点的快照。

## 可疑机制（不是已证实根因）

1. `build/tigon/source/core/Executor.h:188–192,207–211`：
   NO_WAIT失败后用同一transaction、reset sets；sleep时消耗random，随后`random.set_seed(last_seed)`。
   若每次重试回滚到相同随机状态，sleep jitter可能固定，两个事务反复互相abort。
   检查证据必须是多个停滞快照的同txnID/query、冲突keys、sleep seed及owner/held lock交替。
   本轮通过样本不满足该证明。
2. `TwoPLPasha.h:285–331`：abort按readSet已获得lock bit释放锁，再释放migrated references。
   若readSet记账与实际metadata分离，可能孤儿write/read lock。需同时证明锁位长期存在、
   两节点所有live txn均不拥有该锁，不能只凭abort_lock=true推断。
3. RU/after/snapshot：本轮无原停滞的固定reqId/epoch/未完成child，不能要求先改Stage2/3。
   如果新捕获出现固定pending read/grant或after waiter，再将该责任定位为协议前驱缺口。

## 最小修复方案与测试计划（条件化，未实施）

未证实唯一根因前，不应修改协议。候选方案取决于捕获：

- 若证实NO_WAIT对称重试活锁：单独backoff RNG（与workload replay RNG分离），
  失败次数指数退避/有上限jitter且不回滚backoff状态，约15–30新增/4–8修改行；
  不取消事务、不跳过锁、不修改RU许可。单测强制两个相反锁顺序事务，证明abort释放及最终提交。
- 若证实孤儿锁：修正具体acquire/abort记账配对，约20–60行，按锁类型逐路径验证；
  不通过清全局锁字或TTL解锁绕过owner验证。
- 若证实固定after/child责任：只修对应父子完成凭证或通知重放，约30–80行，
  需lost/late/duplicate和版本校验测试；当前没有依据在三者中选定。

验证保持原失败09收据；新补丁独立candidate，新单锁定向/双事务冲突测试、
64off同配置、128off/on对照、RU fault matrix及责任终态。不得以新PASS覆盖原FAIL。
最终仍缺：**再次命中原commit停滞，取得一致锁owner/txn/query及协议head的同一冻结点**。
本报告不是根因闭环交付。

## apply / revert与证据

诊断补丁位于本地`build/tigon/existing-sharer-ru-20261113/diagnostic-observer-v1/`：

```sh
# 仅在隔离副本（没有已有ru_capture_observer.hh）内执行
patch -p1 < diagnostic-capture-apply.patch
patch -p1 < diagnostic-capture-revert.patch
```

实际构建采用Observe.hh bind mount，主Observe.hh未编辑；诊断observer SHA：
`d14ab7f040a73037f4fbf8d9dcac8a89307c0b98531bcae747905608223d1efb`。
标准09 simulator/UBIO/guest文件均未覆盖。
listener隔离准备曾触及hardlink runner，已立即按backup恢复共享inode并原子替换诊断路径，
收据`hardlink-repair.json`；只影响host runner源码，已运行进程不重载该代码。

远端根目录仍是`/mnt/data-xfs/cgc/cc-ep-remote/p6-ru-fix-20261113`。
诊断证据`diagnosis09-evidence-v1/`，已回拷
`build/tigon/existing-sharer-ru-20261113/diagnosis09-evidence-v1/`，157文件SHA核验通过。
原始`.bin/.core`保留在远端各diagnose job，私有内存会含guest数据；本轮未清理。
宿主gdb只读attach均detach，没有人工kill或shutdown；全部构建/模拟/离线gdb都在Docker内。
