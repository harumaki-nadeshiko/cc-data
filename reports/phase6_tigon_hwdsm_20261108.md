# P6 Tigon-HWDSM 接入实现与本机功能证据（2026-11-08）

> **最新控制面专项见第12节**：仅修改ring布局/发布回收与诊断，未改metadata RMW或drain。
> cross=100默认无日志构建已有自然退出、完整ring credit/ready及协议责任归零PASS；
> 8事务扩展触发既有DynInst计数断言，历史cleanup根因尚未获得完整同次快照，仍保留限制。

> **STLR任务最新状态见第11节**：默认业务ELF的packed metadata已统一token-CAS，
> 3轮2节点latch、2n YCSB与1/2n TPC-C有全门禁PASS样本；但强制远端YCSB清理等待、
> TPC-C业务期CHI失败仍保留为BLOCKED，不以重跑PASS覆盖。Drain专项沿用第10节冻结产物。

> **drain 决策/实现续篇：第10节。** 已取得 CPU0 exit-event 漏通知及 CPU5 cold-frontend
> 两个独立根因证据，选 A，仅在 P6 隔离树的 `CPU::drain/exitThreads` 加生命周期 hook；
> 保留所有 stage 判定。**YCSB/TPC-C × 1/2节点正常退出样本的全局drain均PASS**，
> ordinary_pending均0。业务期CHI Invalid transition仍有失败记录，整体P6不升级为PASS。
> Phase 1/2 源及二进制不修改。
>
> **第9节记录此前 race/drain 专项。** 已定位并隔离修复 stale copyback错误编码，
> 同一0x897b40竞态修复前后trace闭合；未改Phase1/2协议树或O3。退出两条pending已证实是
> private load本地退休责任，显式drain后真实归零但CPU drain生命周期仍阻塞。
> 并发latch实验仅组件通过，完整2n业务超时，已隔离为非默认实验开关。整体仍PARTIAL/BLOCKED。

> **续调更新：见第8节。** 原 `inst 0x00000000` 已由 gdb 证明是 P6 手工 ELF PA
> 映射与栈分配冲突并修复；完整 ARM YCSB 1/2节点及 TPC-C 1/2节点均已有实际业务运行。
> YCSB 有正常退出、fsync、协议排空通过样本；TPC-C 业务/一致性/退出通过但 EP
> `ordinary_pending=2`，严格验收仍 NONPASS。另已暴露 CHI 非确定性断言，不能以重跑通过消除。
> 以下1–7节保留首轮历史事实，不代表续调后的最新状态。

## 结论

**最小闭环已交付；P6 完整端到端验收仍为 PARTIAL/BLOCKED。**

1. 固定真实 Tigon 上游，完成 ARM/DSM offset、原子、共享 ring、coherent copy、时钟和同步 WAL 适配。
2. **ARM/CHI/EP/UBIO/UBCC-HA 1/2 节点组件测试 PASS**：实际上游 MPSC ring metadata/payload 跨节点、
   TwoPLPasha NO_WAIT 冲突、next-key 拒绝/成功、精确消息序列/值、退出及协议责任检查。
3. **Docker 原生 MAP_SHARED 1/2 进程小规模 YCSB/TPC-C mixed 功能 PASS**；这不是 ARM/UBCC benchmark PASS。
4. **实际上游 epoch logger 的测试帧持久化/进程崩溃后 replay PASS**；完整数据库 epoch 恢复未实现。
5. 完整 ARM YCSB 已成功交叉编译，实跑在多线程 SE bring-up 出现 `inst 0x00000000` panic。
   ARM TPC-C 已编译但未执行，完整 ARM 两节点 benchmark 未执行。

所有构建/执行/模拟都在本机 `ubcc-dev:ubuntu20.04` Docker。没有 commit、没有修改 Phase 1/2、
没有修改 `apps/mysql_dsm/`，没有 AIO，没有正式 O3 ROI/QPS；P4 baseline 未启动。
工作树接手时已有大量并行改动，本会话新增实现限定 `apps/tigon/`、本报告，产物在 `build/tigon/`。

## 1. 固定来源、依赖与构建身份

| 项目 | 固定身份 / 处理 |
|---|---|
| Tigon | `https://github.com/ut-datasys/tigon.git` |
| commit | `ccd567a50116b7bada06df71a3bf0a07c424572e` |
| commit 时间/标题 | `2026-07-13T14:12:17-05:00` / `Fix CXL B+Tree page-size accounting` |
| license | Apache-2.0，上游 LICENSE 保留 |
| Docker image | `sha256:d16aec7a25204218bf21103e6daaf0032db62e37e5fe1c504df66b236ee46ea6` |
| 容器 | `p6-tigon-20261108`，`/work` 挂载本仓库 |
| compiler | 镜像已有 GCC 9.4 native/AArch64；ARM `-march=armv8-a -mno-outline-atomics -static` |
| gflags | 2.2.2 源包 SHA256 `34af2f15cf7367513b352bdcd2493ab14ce43692d2dcd9dfc499492966c64dcf` |
| glog | 0.4.0 源包 SHA256 `f28359aeba12f30d73d9e4711ef356dc842886968112162bc73002645139c39c` |
| 上游 cxlalloc archive | SHA256 `1048cfb372ddc5feea484a881cf4e8dfa153a5938f6ec83ec88343f0a5b39636`，**不链接** |
| 替换 allocator | `apps/tigon/platform.cc` 实现已用到的 cxlalloc ABI，委托 Phase-2 allocator |

gflags/glog 下载 URL 在 `apps/tigon/bootstrap_arm.py`，SHA 校验后才解包构建；完整依赖收据：
`build/tigon/dependencies.json`。镜像初始缺 glog/gflags/jemalloc 开发包、cmake、clang-15；
已在专用容器安装 native 开发依赖与 cmake，并构建 ARM glog/gflags。
采用 GCC 后无需 clang-15/lld-15；jemalloc 无源码调用，本适配无需链接。
上游 cxlalloc 只有 header/archive，没有可直接复用的 ARM 源码，现有 DSM backend 消除了该构建阻塞。

`apps/tigon/upstream/` 保持 pristine detached checkout；`prepare.py` 校验 commit/clean tree，
生成 174 个源码文件到 `build/tigon/source/`。没有用替代 toy 数据库冒充上游。
每个原始/适配文件的 SHA：`build/tigon/overlay-manifest.json`。

关键产物 SHA256：

```text
components.elf  fcbede9e06d5a22c95b9889e5b91f2e8a795201fa2c9e11c0f6a366b7c69913f
bench_ycsb     b1f0c28b038eec44688dbbc322e0b657f823e88631dc0eee00a7de82ef42e819
bench_tpcc     0af9d5883e1dc0d90b998da18ba37128dab00ee977d77ec80d06dce234cdf4fc
bench_ycsb.elf a47d090191d796475fcfd16c60fdd8933722bc2d32137dfc3d2b79c4263e47af
bench_tpcc.elf 3a0a2f4bdcdf196d77fe8ba157e95f7c483b75793ab67dd51e0df3b1f245fdfb
epoch_test     7bfea53915a900acdff64ae9d4a832845543e5be59dd23be6ef816b87ff67a7a
```

模拟使用未重建的现有二进制：`build/ARM/gem5.opt` `fe06153a...e510`、
`build/bin/ubio` `b1db838f...6fe5`、`build/bin/networksim` `217182a2...b151`。
完整值和每次命令在相应 `result.json`。完整 ARM bring-up 另外使用 Phase-3 已有
`apps/phase3/transparent/gem5.opt` `1e875131...83e0`，没有覆盖它。

## 2. 接入实现与保真范围

### 平台边界

- `platform.h/cc` 将 cxlalloc roots、共享 offset_ptr、AtomicOffsetPtr 映射到 DSM。
  上游 `TwoPLPashaMetadataShared` 低 37 位保存 data offset，不能放入高位含 home 的
  `dsm::ptr.bits`；采用 `home*128MiB+offset+1`，decode 后构造 Phase-2 home/socket/offset。
- 当前支持 1/2 节点×1 socket×128MiB，每 home arena 在 offset65536；根表在 home0 offset64。
  NULL=0；跨进程不同 VA 只存在于本地 segment descriptor，不写共享对象。
- 共享 64 位原子委托 Phase-2 `ldar/stlr`、token-aware LL/SC CAS；ARM CAS 前 `dmb sy`。
- upstream `memcpy/memset` overlay 使用 coherent byte 操作，避免 libc DC ZVA 在 DSM 初始化绕过权限需求。
- x86 pause 改 ARM relax；ring 的 clwb/clflush 改 coherent publication ordering。
  SCC flush 路径明确拒绝；`enable_scc=false + SCCNoOP` 是全 coherent HWDSM 主线。
- `Time::now()` 接到 `monotonic_ns()`，保留 ns 单位；无宿主墙钟控制 guest 协议。

### 保留的算法

| 机制 | 实际来源 / 本次证据 |
|---|---|
| CAT / shared table | `core/CXLTable.h`、CXL B+Tree、TwoPLPasha helper/executor 原路径保留；native 两节点观察迁入与 shared accesses |
| 2PL/NO_WAIT | `TwoPLPashaHelper.h` remote read/write lock 原实现；组件用持有读锁的 successor 使插入立即失败 |
| next-key | `BTreeOLC::insert_lock_next_key` callback 与实际 shared row lock 联动；原 phantom detection 开启 |
| CLOCK | `PolicyClock.h` 原 second-chance/tracker/move-out 算法保留；最终 native smoke 有迁入但 `data_move_out=0`，不宣称驱逐验收完成 |
| 共享队列 | 原 `MPSCRingBuffer` count/tail/head/ready 算法；ready 扩为 64 位，header 大小从硬编码9改 offsetof |
| epoch 日志 | 原 Pasha master/slave group logger 与 TwoPLPasha epoch-version；修复同步写盘错误和关闭漏刷 |

本次修复上游 debug-only 不兼容及适配问题，均集中在 `prepare.py` overlay：

1. BufferedReader 在 CXL 模式仍断言 socket 非空，改为按 transport 检查对应指针。
2. 单节点/CXL 退出时仍调用 node0↔node1 TCP RTT，功能路径跳过该性能探针。
3. `DirectFileWriter` O_DIRECT 使用未对齐 buffer 且不检查 write；改 checked write loop + fdatasync。
   正常退出时 slave 排出尾 buffer、master drain/close；不调用 AIO。
4. TwoPLPasha 在共享 remote update 前执行未实现的 private replication bookkeeping 并 DCHECK(false)。
   HWDSM 跳过该 remote private-replica bookkeeping；redo 仍由执行 coordinator 记录，随后原 shared-row update 路径不变。
   这不是新增复制/故障容错保证。
5. delete redo 错误断言 value 非空，删除该断言（delete 只有 key，无 after-image）。
6. 显式初始化共享 epoch atomic；固定 HWDSM SCC 参数，禁止双区对照误入。

## 3. 实际测试结果

所有以下路径均相对 `build/tigon/`。每次完整命令、检查项、退出码、SHA 在目录的 `result.json`。

| 测试 | 结果 | 最终证据目录 / 文件 |
|---|---|---|
| native 1进程上游组件 | PASS | `native-components-1n-1794104335957719451`（初始闭环） |
| native 2进程上游组件 | PASS | `native-components-2n-1794104336192125661`（初始闭环） |
| ARM/UBCC 1节点上游组件 | PASS，20.482s 墙钟 | `sim-1n-1794107517803371863` |
| ARM/UBCC 2节点上游组件 | PASS，30.526s 墙钟 | `sim-2n-1794107539483936815` |
| native YCSB 1进程 | PASS | `native-ycsb-1n-1794107382826585377` |
| native YCSB 2进程 | PASS | `native-ycsb-2n-1794107385112001517` |
| native TPC-C mini 1进程 mixed | PASS | `native-tpcc-1n-1794107392404030183` |
| native TPC-C mini 2进程 mixed | PASS | `native-tpcc-2n-1794107394732408194` |
| epoch logger 测试帧 crash/replay | PASS（组件范围） | `../tigon-epoch.log`、`epoch-component.wal` |
| 完整 ARM YCSB bring-up 1节点 | FAIL/panic | `sim-1n-1794107304753246573` |
| 完整 ARM TPC-C / 两节点 benchmarks | NOT RUN | 两个 ARM benchmark ELF 已编译 |
| 完整 Tigon 数据库 epoch 恢复 | NOT IMPLEMENTED | 见第5节 |
| HWcc/SWcc 双区保真对照 | NOT IMPLEMENTED / NOT RUN | 独立配置文件，主线不模拟 SWcc |

### ARM 组件：真正的跨节点 metadata 流量

`components.cc` 中 ring 对象、head/tail/count/ready 和 entries 都由 DSM allocator 分配。
node0 enqueue 1..8、检查 full；node1 dequeue 1..8；再回绕 enqueue/dequeue 9..16。
两节点是两个独立 gem5 进程，通过 CHI/EP/UBIO/networksim/UBCC-HA 访问共享内存；
没有用 host queue 传送应用消息。

两个 guest 精确输出：

```text
TIGON COMPONENT PASS node=0 nodes=2 ring=16 full=2 next_key_abort=1 next_key_commit=1 value=21 offset_bounds=1
TIGON COMPONENT PASS node=1 nodes=2 ring=16 full=2 next_key_abort=1 next_key_commit=1 value=21 offset_bounds=1
```

runner 逐项验证 push/pop 精确序列、两次 full、next-key abort/commit、最终值21、边界 predicate、
gem5/UBIO 自然退出0、无 guest stderr/fatal、最后 ORDER-STATE 的八项责任为0、NODE-STATE final、
真实 ClearAck/clear evidence、CPU fence RETURN；并检查最后 UBCC-STATE 的
`outstanding/pending_requesters/resident_waiters/tombstones` 全0。

注意 UBCC-STATE 是周期采样，不能把它称为原子内部字段全部终态归零：早先通过样本最后周期
仍有 `atomic_active=1 / atomic_replay_inflight=1`；随后通过 ORDER terminal/正常进程退出。
没有只凭 tick 增长判 PASS。

### 原生业务 workload

YCSB 64 keys/partition，50% read/write，2进程 cross_ratio=50。
最终两节点日志 commit 计数分别2763/2394，remote_access 7133/6376，迁入64/64，
本地 shared accesses 10770/9280；两个进程退出0，实际 WAL 非空。
这些是功能运行计数，不发布吞吐性能结论。YCSB 当前没有独立全量数据库值 oracle。

TPC-C mini：1 warehouse/node，10 districts，每 district 1000 customers/initial orders，
100 items/stock；保留 mixed 五类事务代码，初始化 delivered cutoff 按70%同步缩放。
最终两节点 commit105/116、remote_access48/48；每节点初始化与退出后均输出一次
`TPC-C consistency check passed!`，共4次。检查 W_YTD=sum(D_YTD)、
D_NEXT_O_ID/max orders、new-order 连续性和 order-line 数量关系。
当前 checker 的迁移后 local/shared 全覆盖需另加 oracle，因此不扩大为所有事务隔离性质证明。

### epoch 组件恢复

`epoch_test.cc` 使用真实 Pasha master/slave：写 epoch0→推进epoch1→master.do_sync；
写epoch1→推进epoch2→do_sync，然后子进程 `_exit`，不调用 close/destructor，epoch2仍在私有buffer。
父进程追加13字节 torn tail，重新打开文件按测试帧 checksum/epoch 顺序 replay。

```text
TIGON EPOCH COMPONENT PASS durable_epochs=2 replay_records=2 key=7 value=22 volatile_value_99_absent=1 torn_tail=13 database_recovery=NOT_IMPLEMENTED
```

此 payload 是测试用分帧记录，**不是 TwoPLPasha benchmark 的 redo 格式**；不宣称数据库崩溃恢复通过。

## 4. 调试失败记录（全部保留，不伪造 PASS）

- `native-ycsb-1n-1794104343379659051`：默认 persist_latency=110，与 GROUP_WAL 要求0冲突；改参数。
- `native-ycsb-1n-1794104369856419152`：业务退出前卡 RTT、WAL0字节；定位并修复上文2/3。
- `native-ycsb-2n-1794105085919347349`：BufferedReader socket 断言；修复上文1。
- `native-ycsb-2n-1794105499200554241`：budget=1MiB 恰好被 EBR retiring reserve 抵消，
  导致持续迁入迁出/abort；runner 当时还误以每节点应有 Global Stats 行，该次保持 NONPASS。
  后改2MiB并检查每节点 commit 行；未把这次作为CLOCK验收。
- `native-ycsb-2n-1794105546532909957` / `...6215588357827`：private replication DCHECK、
  writeSet 不保存 readSet cached-row；最终修复只跳过无用 bookkeeping，原 readSet shared update 保留。
- `native-tpcc-1n-1794106229907257481`：缩小数据后残留 new_order=900 断言；按缩放公式修复。
- `native-tpcc-1n-1794106512836036962`：delete redo 无 value；修复上文5。
- `sim-1n-1794105167793122521`：glog static initializer 调 getpwuid/NSS，触发未实现 socket198；
  在本目录 sim_config 为 guest 设置 USER，未改 syscall/Phase-2。
- `sim-1n-...5273749350125 / ...5552049644304 / ...5859272244984 / ...5991894899709`：
  stage 日志最终定位为越界异常 unwind 路径，ring已经完整消费16条；改为显式边界 predicate。
  未声称 SE exception unwinding 已修复。
- `sim-2n-1794106298194744776`：两节点最终同时获取/释放 shared read lock 后持续 fence churn，
  没有 final PASS；最终组件改为每次一个 observer、barrier交接。**并发 latch 活锁未解决**，
  不能用顺序观察通过掩盖该限制。

## 5. 剩余阻塞与确切下一步

### 5.1 完整 ARM benchmark

复现命令：

```sh
docker exec p6-tigon-20261108 python3 apps/tigon/run_sim.py \
  --nodes 1 --workload ycsb --timeout 120
```

证据：`build/tigon/sim-1n-1794107304753246573/gem5-0.log:8`：

```text
src/arch/arm/faults.cc:784: panic: Attempted to execute unknown instruction (inst 0x00000000)
```

该次使用 Phase-3 binary + 本目录共享 Process 的四核 CHI配置，guest业务日志尚空。
**根因尚未确定**，不能归因成 Tigon/协议已修复或某个 syscall 已确定坏。
下一步：在 `sim_config.py` 的 shared Process/defer_map/clone 组合添加 PC/线程/ELF 段证据，
用单个 pthread create/join + DSM访问的最小程序区分映射/clone启动与应用；此处不要先跑完整 TPC-C。
同时 `common/Socket.h:25` 仍主动创建 AF_INET stream，而 Phase-3 明确拒绝该类型：
完整 bring-up 过映射后还需在 HWDSM-only profile 让 control/handshake 走已有 shared transport，
避免创建不用的 TCP socket，不修改 Phase-3 规则。

### 5.2 数据库级 epoch 恢复

上游 `protocol/TwoPLPasha/TwoPLPasha.h:691–761` 以 `ostringstream << 数字 << key/value`
拼接 redo，缺少长度、txn ID、可靠 record framing；`:716` 仍为 scan_for_update TODO。
`common/WALLogger.h:464–474` 先推进 global epoch，再拉取 worker buffers，
不能把 observed epoch 当成所有节点已经 durable 的 watermark。
下一步：定义版本化记录头（length/type/txn/epoch/table/partition/key/value/checksum）、
补 scan-for-update/insert/delete、持久 epoch 完成记录与每节点 durable frontier；
再做真实 benchmark crash/restart、跨节点 min durable epoch、重复 replay 幂等及 torn-write oracle。
此工作尚未完成，现有 `epoch_test` 仅证明 logger 缓冲/落盘/replay 测试边界。

### 5.3 并发与保真覆盖

- 最终 simultaneous shared-reader release 样本仍可能活锁，需定位 TwoPLPasha latch/atomic-word
  与 token LL 连续竞争的对应 order generation，先扩小组件，不能只延长超时。
- CLOCK code保留，但最终业务 smoke没有驱逐；需独立小budget、受控访问序列的 second-chance/victim oracle。
- HWcc/SWcc dual-region reference 单独配置为 BLOCKED_NOT_IMPLEMENTED，需要独立非一致区和可验证
  软件 invalidation/write-through；不得复用 dsm_flush/cache thrash 冒充。
- 当前 compact offset只支持1/2节点×1socket×128MiB；未实现上游 cxlalloc ABI中未使用的
  memalign/realloc/refcount APIs，也未做扩展拓扑。

## 6. 与 P5 共享的接口清单

| 接口 | 约定 / 现状 |
|---|---|
| DSM mapping | `dsm::platform::se_segment`、`dsm::space::resolve/at`；交换 home/socket/offset，不交换进程 VA |
| allocation/root | `dsm::allocator`；P6 offset64 root、offset65536 arena，P5必须独立段或预先约定根表，不可互相initialize |
| atomic/order | Phase-2 acquire/release + token-aware CAS/fetch_add，fence/completion；P6不修改其ABI |
| clock | 单调 ns，guest steady_clock；不把 host wallclock 或 tick delta 当业务进展 |
| persistence | checked write/fdatasync；Phase-3同步设备接口；fence不代表掉电持久化，AIO未做 |
| ROI | 当前没有正式ROI/reset/dump；功能gate后再统一 begin/end，P4 baseline留在litmus之后 |
| evidence | backend/scope/workload/nodes/精确计数/退出码/SHA；原生参考、组件、完整benchmark分别标注 |

## 7. 命令、日志与交付路径

构建/完整复现步骤见 `apps/tigon/README.md`。本轮日志：

```text
build/tigon-native-build.log
build/tigon-components-build.log
build/tigon-arm-deps.log
build/tigon-arm-build.log
build/tigon-arm-bench-build.log
build/tigon-epoch.log
build/tigon/evidence-summary.json
build/tigon/overlay-manifest.json
build/tigon/dependencies.json
```

最终功能命令：

```sh
docker exec p6-tigon-20261108 make -C apps/tigon native components epoch
docker exec p6-tigon-20261108 python3 apps/tigon/bootstrap_arm.py
docker exec p6-tigon-20261108 make -C apps/tigon arm arm-bench
docker exec p6-tigon-20261108 python3 apps/tigon/run_native.py --nodes 1 --workload ycsb --timeout 20
docker exec p6-tigon-20261108 python3 apps/tigon/run_native.py --nodes 2 --workload ycsb --timeout 30
docker exec p6-tigon-20261108 python3 apps/tigon/run_native.py --nodes 1 --workload tpcc --timeout 30
docker exec p6-tigon-20261108 python3 apps/tigon/run_native.py --nodes 2 --workload tpcc --timeout 30
docker exec p6-tigon-20261108 python3 apps/tigon/run_sim.py --nodes 1 --timeout 120
docker exec p6-tigon-20261108 python3 apps/tigon/run_sim.py --nodes 2 --timeout 180
docker exec p6-tigon-20261108 python3 apps/tigon/collect_evidence.py
```

runner 退出前保存 `ps -eo pid,args`，只按记录的本次 child PID 清理，之后再保存进程表。
没有向其他会话发进程终止信号。上游源码/依赖checkout使用Git网络操作，所有编译、测试、
交叉编译、模拟与证据脚本执行均在Docker。

## 8. 续调：零指令根因、修复与完整 ARM 执行（2026-11-08）

### 8.1 原 panic 已确定根因，不是 ISA decode 或 O3 pipeline

容器重建为同名 `p6-tigon-20261108`，镜像不变。重现命令：

```sh
docker exec p6-tigon-20261108 python3 apps/tigon/run_sim.py \
  --nodes 1 --workload ycsb --timeout 120 --raw-log \
  --debug-flags Exec,Faults,Loader,SyscallVerbose \
  --debug-start 500000000 --debug-end 650000000
# 在修复前 sim_config 下进一步截获 fault：
docker exec p6-tigon-20261108 python3 apps/tigon/run_sim.py \
  --nodes 1 --workload ycsb --timeout 180 --raw-log --gdb
```

首次复现 `build/tigon/sim-1n-1794135548241691173/`：
gem5 **25.1.0.1**，编译 `Nov 5 2026 01:22:57`，SHA
`1e875131c25809d954db6a930507d6c0eb11cf5811125bc2d109d910b2bf83e0`。
原 guest ELF SHA `a47d090191d796475fcfd16c60fdd8933722bc2d32137dfc3d2b79c4263e47af`。
所有后续 gem5 仍为同一二进制，没有修改/重建 gem5。

关键 gdb 证据在 `sim-1n-1794136031041729693/gem5-0.log`，脚本为 `apps/tigon/fault.gdb`：

```text
fault tick = 568057500
CPU0 / threadNumber=0 / contextId=0 / seqNum=809838
FAULT_PC_STATE _pc=5645028 (=0x5622e4), _npc=5645032
FAULT_TRANSLATION va=0x5622e4 pa=0x2622e4
ALIAS va=0x562000 pa=0x262000
ALIAS va=0x7fffd97000 pa=0x262000
```

PC 是 `google::ParseCommandLineFlags(int*,char***,bool)` 的合法入口，ELF 原指令：

```text
5622e4: a9bd7bfd  stp x29, x30, [sp, #-48]!
file bytes: fd 7b bd a9
gem5 fetched/decoded word: 00000000
```

ELF 为 `ET_EXEC`，entry `0x40127c`，无动态 interpreter。
PT_LOAD0：offset0、VA0x400000、filesz/memsz0x366f24、R-X；
PT_LOAD1：offset0x367338、VA0x777338、filesz0x129f4、memsz0x2e880、RW。
原 P6 配置将 VA0x400000 起映射到 PA0x100000，但 `defer_map` 不预留 SE MemPool。
`Process::allocateMem()`（`gem5/src/sim/process.cc:374–400`）随后给增长栈分配了
同一 PA0x262000。Exec trace 中主线程正对栈页清零，代码页因别名被覆盖。

这解释了合法函数入口读出零，不是空函数指针、vtable、返回地址或 ARM 原子指令不支持。
故障发生在 Tigon 初始化前、首个 clone 前，排除业务线程竞争作为这次 panic 的原因。
gdb 栈：`UndefinedInstruction::invoke → o3::Commit::commitHead → commitInsts → CPU::tick`；
完整 host backtrace、ThreadState、DynInst 和地址表在上述日志。没有保存巨大 core，使用 fault
断点现场转储；早期 gzip trace 因 abort 未完成压缩尾，后续 debug 改用短窗口普通文本。

**最小修复**仅在 `apps/tigon/sim_config.py` 的 benchmark 分支：去掉手工 PT_LOAD
`defer_map`，由现有 `Process::initState` 和同一 MemPool 自动分配代码、data、stack/heap。
组件分支、Phase-2 文件不变。修复后**同一原 ELF**在
`sim-1n-1794136183277903932` 越过原 PC，退出到 gflags 参数错误，原零指令不再出现。

### 8.2 顺序暴露并修复的接入问题

1. **ARM glog/gflags 集成**：原 glog 使用 `WITH_GFLAGS=OFF`，真实 benchmark 解析
   `--logtostderr` 报 unknown flag。`bootstrap_arm.py` 为 glog启用
   `WITH_GFLAGS=ON` 并指定交叉编译的 gflags_DIR；依赖版本/SHA不变。
2. **静态 pthread 弱符号**：trace
   `sim-1n-1794137189013630669/node0/trace.log` 显示 `std::thread::join`：
   `0x5f2334` 是 `nop`，接着 `cbnz w0` 跳 `__throw_system_error`。
   pthread_create 成功，原本 weak pthread_join 没从静态库拉入，linker把空弱调用变成NOP，
   x0仍为pthread对象指针。Makefile使用
   `-Wl,--whole-archive -lpthread -Wl,--no-whole-archive` 保留真实 pthread实现。
   后续初始化 thread create/join 全程正常。不修改 glibc、SE clone 或 O3。
3. **上下文数不足**：Tigon同时需要 main、input dispatcher、epoch logger、worker、manager
   共5个pthread；4个SE CPU无调度剩余可运行线程的能力。P6 benchmark局部配置改为
   3个cluster×2core=6上下文（每核1线程），全部共享一个Process；1个worker，output关闭。
   不改全局 CHI/Phase-2 默认参数。4核失败样本`...8214009298526`没有Manager启动；
   6核样本`...8567445549195`有Manager/Executor/Logger同时启动并提交2次。
4. **无用 TCP/affinity**：HWDSM control send走已有CXLTransport；connect/close不创建TCP连接；
   Socket占位改为lazy connect。保留实际shared ring。线程pin遵守已有cpu_affinity=false参数，
   不再无条件执行SE不支持的affinity syscall。
5. **功能终止条件**：新增`TIGON_TXNS`每worker成功事务数上限，默认runner为2。
   事务仍经完整 execute/2PL/commit/WAL/release，达到上限后继续服务remote请求直到原manager清理。
   coordinator按实际commit累计停止；不把100us采样当1秒ROI。
   计数模式会累加所有采样窗口，修正初版仅第一个窗口累加的错误。
6. **TPC-C小数据**：1000 customers/initial orders每district在600s墙钟内仍处于customer装载。
   功能版进一步设为**10 customers + 10 initial orders/district**（10district/warehouse），
   100items/stock，last-name查询域同步缩至0..9，new-order cutoff=70%。
   保留五种事务实现与原一致性断言；2次随机mixed提交不代表覆盖全部5类事务。

当前 ARM ELF：YCSB通过样本 `00aa704e1d0ea8a415e0c05a0c1e6a3b83db1aad5ab207c71a34a2cb499338fc`；
TPC-C tiny `9c7a04495687ca879d124371c3a87e5e9ab957c8825ddf31c66975678c82cf2f`。
重新构建 YCSB 的源码路径不变，但后续全局overlay更新可能改变ELF SHA；每次以receipt为准。

### 8.3 四项完整 ARM workload 执行结果

实际命令均为 `docker exec p6-tigon-20261108 python3 apps/tigon/run_sim.py`
加表内参数。每次完整guest参数、SHA、退出状态在result.json；汇总
`build/tigon/continuation-summary.json`。没有SQL接口：Tigon直接运行事务benchmark。

| 参数 | 证据目录（build/tigon/下） | wall(s) | sim(s)/node | 业务/退出 | 严格gate |
|---|---|---:|---|---|---|
| `--nodes 1 --workload ycsb --timeout 420` | `sim-1n-1794140176565953204` |219.152|0.003892484|2 commits、WAL6182B、rc0|该样本PASS |
| `--nodes 2 --workload ycsb --timeout 600` | `sim-2n-1794140424953691587` |387.518|0.005804045 / 0.005780289|每节点2 commits、WAL10300/9276B、rc0|该样本PASS；稳定性仍BLOCKED |
| `--nodes 1 --workload tpcc --timeout 900` | `sim-1n-1794141805727637620` |632.410|0.012204737|2 commits、一致性前后通过、WAL3776B、rc0|NONPASS：ordinary_pending=2 |
| `--nodes 2 --workload tpcc --timeout 1200` | `sim-2n-1794142448986336865` |831.811|0.012484870 / 0.012459571|每节点2 commits、前后4次一致性、WAL2063/3379B、rc0|NONPASS：两节点ordinary_pending=2 |

YCSB:16keys/partition、read_write_ratio50，2节点cross_ratio50；TPC-C tiny为上述缩小数据。
真实epoch logger启用、100us epoch，Phase-3 device启用，checked write+fdatasync；日志与WAL
文件大小都实测，未将单纯“日志声称sync”作为PASS。1/2节点都使用每节点6core、1txn worker、
5个主要pthread。没有AIO，没有正式QPS/ROI。

runner现在正确区分glog INFO写stderr与错误，检查guest exit code（不再只看gem5 rc）；
日志上限之后保留terminal状态，panic之后保留backtrace。旧失败receipt不重写。
YCSB当前value oracle仍仅commit精确序列与协议/退出，不是独立全表值校验；
TPC-C为上游一致性检查，不能扩张为所有隔离/恢复性质证明。
应用ring head/tail终态尚未增加独立快照，需作为P7前gate补齐；EP/UBCC排空检查已有。

### 8.4 新阻塞已收敛到具体CH​​I动作与终态，不用重试掩盖

**A. 两节点 YCSB CHI非确定性失败**：
`sim-2n-1794139698393262051/gem5-1.log:694`：
`Cache_Transitions.cc:3053 panic: Invalid transition`，wall416.574s。
故障在真实remote事务后清理阶段，两节点已有非空WAL。
随后相同业务参数有正常样本，但这只证明该样本成功，**未修复前次race，不构成稳定性验收**。
前次过滤器未保留panic附加state/event/address；已修正过滤器，原始缺失证据不补造。

**B. TPC-C 新CHI断言（证据完整）**：为定位exit残留增加诊断`--drain`选项，
一次运行在到达退出/drain之前即触发：

```text
build/tigon/sim-1n-1794143447045791927/gem5-0.log
panic: Runtime Error at CHI-cache-actions.sm:2927:
assert failure for machine system.cpu0.l2.
tick=8762426500
Cache_Controller::UpdateDirState_FromReqDataResp +0x7fb
 → doTransitionWorker → doTransition → wakeup
```

业务位置：stock初始化/首次一致性已通过，启动incoming dispatcher后，logger/worker启动前。
源 `gem5/src/mem/ruby/protocol/chi/CHI-cache-actions.sm:2924–2927`：
`CBWrData_I` 分支要求 `dir_sharers` 已不含responder，而实测断言失败。
这是CHI目录状态/写回事件不一致，不是guest某条指令触发的fault，因此不存在可编造的guest fault PC。
同样没有证据把它归为O3 decode。该运行wall374.075s，rc-6；保持NONPASS。
诊断drain现在仅通过`--drain`显式启用，不默认改变既有执行。

**C. TPC-C正常退出后普通责任未归零**：两次正常退出样本的最后ORDER-STATE均
`ordinary_pending=2`，其余7项order责任为0，NODE-STATE final=1 pending=2，UBIO退出0。
不能因正常退出删除这项门禁。`EPBackend.cc:267` exit callback打印，
`:4833–4852`聚合计数；需定位这两条pending identity对应private retirement还是DSM请求。

**下一步最小化（禁止改Phase1/2的前提下）**：

1. 以tiny TPC-C初始化+pthread create/join为提取边界，在P6目录做不含事务的多线程
   private allocation/cache-pressure最小程序；保留6core/3cluster与同一CHI配置。
2. 短窗口启用`RubyProtocol/RubyCHIGeneric/ProtocolTrace`，约8.7–8.8e9tick；
   gdb断在`UpdateDirState_FromReqDataResp`断言前转储address、reqType、responder、dir_sharers、
   owner及TBE/expected data。将CBWrData_I之前的snoop/evict顺序串起来，形成精确race复现。
3. 在P6隔离构建中只加入诊断；若证明需改CHI转移，先提交最小patch文本和状态不变量证明，
   不修改现有Phase1/2协议树、不删除断言、更不重写O3 pipeline。
4. 对exit残留在event退出前记录pending identities并显式drain，不能用固定sleep宣称排空；
   当前`--drain`尚无成功到达drain点的证据。

### 8.5 P7接口与验收前置

- 已实现功能开关：`run_sim.py --transactions N`→guest `TIGON_TXNS=N`，实际commit数终止，
  `P6 TXN node=... worker=... committed=...`；默认2，**不是QPS计时接口**。
- 保留单调`monotonic_ns`和sim tick；receipt保存wall、cores、workers、txns、正式ROI=false。
- P7需新增统一`ROI_BEGIN/ROI_END(run_id,node,worker,guest_ns,tick,committed,aborted)`，
  ready/barrier后开始，持久日志和消息排空后结束，分离warmup/measurement/cleanup。
- QPS仅在业务值oracle、所有节点正常退出、ring和EP/UBCC责任排空、无CHI race门禁满足后计算。
  本轮不计算/发布正式QPS；P4 baseline仍在litmus之后。
- 完整数据库epoch恢复和HWcc/SWcc双区缺口仍适用第5节；本轮没有将其重新标PASS。

### 8.6 续调变更与验证边界

仅修改`apps/tigon/`、本报告和`build/tigon/`证据；未commit；未改Phase1/2或MySQL目录。
新增`fault.gdb`、`continuation_evidence.py`，扩debug/gdb/raw-log/事务上限/diagnostic drain。
构建日志：`continue-deps.log`、`continue-build*.log`。
所有进程清理沿用精确子PID及前后ps；gdb诊断自身退出0不当成guest成功。

## 9. race / pending identity / latch 专项（2026-11-09）

### 9.1 已确定的 CHI 根因与隔离候选修复

证据：`build/tigon/sim-1n-1794164766810169906/`，原P3二进制SHA仍为`1e875131...83e0`。
通过`chi_diag.gdb`在`UpdateDirState_FromReqDataResp`里、执行断言前，捕获：

- private PA **0x897b40**；responder **Cache.5 / system.cpu0.l1d**；receiver **Cache.8 / system.cpu0.l2**。
- reqType=WriteBackFull、state=BUSY_BLKD、dir_ownerExists=false、dir_ownerIsExcl=false，
  **dir_sharers仍含Cache.5**；incoming=CBWrData_I，完整data mask；expected={I,SC}。
- 这次是精确停在错误状态的gdb诊断，gdb退出0不是模拟成功，receipt仍NONPASS。

短窗口`RubyProtocol,RubyCHIGeneric,ProtocolTrace`及gdb链：

| tick | 同地址动作 |
|---:|---|
|8762539500|L1 Cache.5 Local_Eviction，UD→BUSY |
|8762543000|L1发WriteBackFull，等CompDBIDResp |
|8762545000|L2 Cache.8收到SnpSharedFwd（CPU2 ReadShared触发） |
|8762548000|L2将WriteBackFull排在snoop后 |
|8762554000|L1在等待copyback时处理SnpShared |
|8762558000|L1返回SnpRespData_SC_PD，恢复copyback hazard |
|8762565000|L2完成为SC_RSC，保留L1 clean sharer；处理WriteBackFull_Stale、发CompDBIDRespStale |
|8762574000|L1 Receive_ReqResp遇stale，无条件清除dataValid |
|8762577000|L1 Send_WBData错误选择I而非SC |
|8762583000|L2已收完整CBWrData_I，但sharers仍含responder，下一步会触发2927断言 |

根因位置：`CHI-cache-actions.sm:3368–3375`无条件失效clean-shared状态；
`Send_WBData:3598–3620`据dataValid/dataUnique/dataDirty编码。
不是缺少接收端容错：**接收端断言正确暴露了发送端错误编码**。

候选文本：`apps/tigon/chi_stale_copyback_candidate.patch`；不变量说明：同名`.md`。
先保存候选文本/证据，之后仅复制P3工作树到`build/tigon/isolated/gem5`应用该修改。
不改`gem5/src`、P3原build或Phase1/2。全源码hash比较确认隔离树相对P3 snapshot只有
`src/mem/ruby/protocol/chi/CHI-cache-actions.sm`不同，**没有O3源码变化**。

修复条件是 stale CompDBIDResp 且 `dataValid && !dataUnique && !dataDirty` 时保留clean shared，
其他stale情形保持旧invalid行为。因而不允许旧dirty/unique payload重获有效性；SC响应走原有
SC分支移除sharer，接收断言一条未删。

**因果验证，不是重跑碰巧成功**：隔离binary
`f36c21a151c3f3c1f15d912caf88949a91d9d158e77bb7f47c506993bb75fb24`，
`sim-1n-1794167035666579281/node0/trace.log`同一0x897b40仍出现相同交错：
8762415500 WriteBackFull_Stale/SendCompDBIDRespStale，8762432500/8762433500返回
**CBWrData_SC**，L2 Final→SC；不再进入错误I分支。
完整裁剪链：`build/tigon/chi-897b40-before.trace`、`chi-897b40-candidate.trace`。
它证明此stale-shared bug修正，不声称此前无state/event证据的所有Invalid transition都同源。

隔离构建命令（Docker）：

```sh
docker exec p6-tigon-20261108 python3 apps/tigon/isolate.py
# 候选patch仅应用到 build/tigon/isolated/gem5；本次用apply_patch编辑隔离副本
docker exec -w /work/build/tigon/isolated/gem5 p6-tigon-20261108 bash -lc \
 'FRAMEWORK_BACKEND_LIB=/work/build/framework/lib/libframework_local.a scons build/ARM/gem5.opt --ignore-style -j4 > /work/build/tigon/isolated-build.log 2>&1'
```

### 9.2 按要求提取的初始化/线程边界

新增`apps/tigon/init_probe.cc`：真实tiny TPC-C Database::initialize/check_consistency，
随后4个pthread分配/访问private数组、join；无Coordinator/事务/CXL transport/DSM分配。
6core/3cluster不变。命令：

```sh
docker exec p6-tigon-20261108 make -C apps/tigon init-probe
docker exec p6-tigon-20261108 python3 apps/tigon/run_sim.py --nodes 1 --workload tpcc \
 --binary build/tigon/init_probe.elf --timeout 1100 --gdb --gdb-script apps/tigon/chi_diag.gdb \
 --debug-flags RubyProtocol,RubyCHIGeneric,ProtocolTrace --debug-start 5000000000 --debug-end 6000000000
```

该提取在`sim-1n-1794161893706201438`中**没有复现目标2927**，而在装载order-line时先触发
`src/cpu/o3/dyn_inst.cc:85 cpu->instcount <= 1500`，seqNum8184120，约5.46e9tick。
该失败保留，未删assert、未改pipeline，不能冒称提取程序已完整通过。
目标CHI race最终用完整tiny benchmark的短窗口+gdb精确复现。
gdb输出独立保存`gem5-N.gdb.log`，避免被普通log cap截掉；最初gdb map pretty-printer错误和
exit参数`cause/message`修正也保留旧失败receipt，不计PASS。

### 9.3 两条退出pending已分类：private load，不是DSM请求

在`exitSimLoop(message="exiting with last active thread context")`**进入退出事件之前**抓到：
`sim-1n-1794163047219412315/gem5-0.gdb.log`：

```text
stream: cpu=0 context=0 generation=6812
seq=41603 PA=6262208 (0x5f8dc0), load=true, store=false, domain=Inner
  cpuReturned=true, localVisible=true, localComplete=true, sealed=false
  child=Control(node0,socket65535,id41603), visible=false,complete=false
seq=41604 PA=6256328 (0x5f76c8), load=true, store=false, domain=Inner
  cpuReturned=true,localComplete=true,sealed=true
  child=Control(...id41604), visible=true,complete=true
pendingReadTxns=0 pendingGrantTxns=0 orderChildren=0 orderFences=0
```

第二条已complete但受第一条连续退休水位阻挡；两地址均private。
`EPBackend::notifyOuterAccessPublished`生成socket UINT16_MAX的local-publication子责任，
与Home/DSM grant责任不同，不能直接删除或当做“无害0”。

**实际执行了显式m5.drain，不用sleep推断**：
`sim-1n-1794163047219412315`（原binary）以及`sim-1n-1794168110898512581`（隔离binary）
都在继续处理事件后把上述entries真实清空、ORDER-STATE全0。
但全局drain没有完成。后者gdb在drain中枚举全部Drainable，剩余计数2：

```text
CPU0: _status=Idle, activeThreads empty, instcount=57,
      commit inactive/Idle, drainPending=true, drainImminent=true
CPU5: _status=Running, activeThreads empty, instcount=0,
      commit inactive/Idle, drainPending=true, drainImminent=false
EP live entries empty; Home/DSM/order children empty
```

这将问题进一步定位到**退出后的O3 CPU对象drain生命周期**。用户禁止改O3，本次未更改它、
未调用gdb篡改状态/清空计数、未把ep=0冒充全局drain完成；诊断收据仍NONPASS。
下一步需在批准范围内检查CPU::drain/isCpuDrained/exitThreads与无activeThreads的调度/队列状态，
或提供经证明的外部退出协议；不能通过固定延时宣称全部排空。

### 9.4 并发latch：精确阻塞与非默认实验

新增`make latch-probe`恢复3轮双节点同时read-lock/read-unlock，不修改原顺序组件默认路径。
原构建先遇static pthread弱链接早退，补whole-archive后可稳定复现原阻塞：
`sim-2n-1794164480273098766`、`...4628633832653`，node0 round0 acquired后不release，node1不acquire。

Exec：node1 PC `0x403cfc/0x403d00`循环LDAR/TBNZ，
VA `0xffffe8010540`读`0x80000500000104c1`（latch位1）。
gdb：`sim-2n-1794166834973931520/gem5-0.gdb.log`，node0唯一live order：
seq73083、PA268502336=`0x10010540`、store=true/release=true、cpuReturned=false，
多个Upgrade子责任已完成但local visibility/completion仍false。
即**释放packed metadata的普通STLR升级被远端LDAR轮询反复干扰**，不能靠tick增长称progress。

实验：共享`TwoPLPashaMetadataShared`的store改token-aware exchange（保留packed layout和值语义，
使用现有Phase-2原子，不改Phase-2代码），组件三轮两节点acquired/released全部通过，
`sim-2n-1794171322460272171` 64.940s，逐轮gate true，最终值/协议排空/退出通过。
但将实验用于完整2n YCSB后`sim-2n-1794171866710596359` 703.917s超时，未自然退出。
因此它**不是已验收的业务修复**。已收回到compile-time `P6_TOKEN_METADATA`非默认分支，
仅latch-probe定义；默认业务ELF重新构建恢复普通store路径。
后续需关联失败业务中每个packed-word的token/revoke/upgrade依赖，避免把实验吞入主线。

### 9.5 隔离CHI候选的四项复验（默认metadata路径）

每项仍为每节点6core、1worker、2次成功事务的功能测试。共同参数：
`--gem5 build/tigon/isolated/gem5/build/ARM/gem5.opt`。
所有样本无panic；TPC-C一致性每节点前后两次通过；实际WAL和fdatasync已检查。

| workload/nodes | run后缀 | wall(s) | sim(s)/node | WAL bytes/node | ordinary_pending/结论 |
|---|---|---:|---|---|---|
|YCSB/1|`1794168950682495974`|215.164|0.0038924615|7210|0，样本PASS |
|YCSB/2|`1794169193214309158`|406.563|0.005771558 / 0.005748477|8258 / 10305|0/0，样本PASS |
|TPC-C/1|`1794169611242304879`|650.470|0.012398123|7186|2，严格NONPASS |
|TPC-C/2|`1794170273286114837`|851.123|0.0127967765 / 0.0126917035|11100 / 1026|2/2，严格NONPASS |

路径为`build/tigon/sim-{1,2}n-<后缀>/`，命令见各receipt。
额外metadata-exchange样本YCSB1通过（205.192s），YCSB2超时；不替换上表默认路径结果。
没有以重跑成功抵消历史race：上述CHI修复依据的是9.1同地址因果trace，不是通过次数。
独立的Cache_Transitions Invalid transition尚未获得同等证据，仍不扩大宣称。

### 9.6 交付、剩余阻塞与下一步

- `apps/tigon/chi_stale_copyback_candidate.patch/.md`：最小候选和状态不变量。
- `apps/tigon/chi_diag.gdb`：CBWrData_I完成前转储、exit前identity、drain中Drainable枚举。
- `apps/tigon/init_probe.cc`、`latch_diag.gdb`、`P6_CONCURRENT_LATCH`：真实提取与并发复现。
- `apps/tigon/isolate.py`：隔离COW副本；`race_evidence.py`生成
  `build/tigon/race-drain-summary.json`和同地址before/candidate trace。
- 原P3 binary与Phase1/2保持原SHA；隔离源比较仅一个SLICC文件变化，无O3改动。

**整体仍BLOCKED**，但不再“不确定”：
1. stale-clean copyback编码bug已精确复现/隔离验证；需扩大stale-invalid/dirty的定向不变量回归后才可推广。
2. exit残留为private退休责任，显式drain已清零；全局drain的两个O3对象未完成，受“不改O3”约束。
3. 并发latch根因收敛到release-store权限升级饥饿，exchange实验不满足完整业务稳定性，留在非默认分支。
4. init提取触发DynInst计数上限，另需检查未释放指令引用链，不能增加阈值或删断言。

不commit、不改Phase1/2协议树、不改O3、不跑正式ROI/QPS；所有编译/测试/模拟均在Docker。

## 10. 全局 drain 方案决策与最小生命周期修复（2026-11-09）

本节范围仅为正常退出后的全局 drain。用户本次允许最小 O3 drain/exit hook，
因此第9节“不改O3”的历史限制不适用于这个隔离候选；Phase 1/2 仍不改，不 commit。

### 10.1 A–E 比较与选择

| 方案 | 侵入性 | 仿真开销 | 正确性/主要失败模式 | P7 复用 |
|---|---|---|---|---|
| **A：O3 drain/exit 生命周期** | **单个 cpu.cc、两个已有生命周期回调** | **无新增 guest 指令/TC/helper event；同步检查有微小 host 成本** | 保留完整 stage drained 判定；须处理 cold frontend 和 exit 后漏通知，不能只凭 activeThreads 空 | 直接复用退出收尾；运行中 ROI/checkpoint resume 另验 |
| B：C++ helper/event | 新增事件 owner、重试/取消/resume 生命周期及 O3 hook | 每次重查/唤醒至少一个事件，若轮询则持续消耗 | 冷核 BAC/Fetch 的 startup Running 不会因空 activeThreads 的 tick 自动消失；wakeCPU 还可能因 activityRec 已 active 而不 schedule | 需补 CPU switch/checkpoint 的 ownership |
| C：guest helper | 线程创建/唤醒/终止协议和 hook | 占一个 TC、实际执行 guest 指令；6core/5pthread 已紧 | helper 在自己的核运行，不会驱动其他核；helper 最后退出还会再现同一问题 | 改变拓扑与线程资源，ROI 需剔除 |
| D：control thread | 改应用生命周期 | 自旋污染指令/cache/ROI；阻塞开销低但不保证 tick | 无法修复其他核的退出状态，阻塞可能再次停 tick | 高干扰、不适合作为通用退出基础 |
| E：EP-only | runner 最小 | 低 | **不满足本次全局 DrainManager 完成验收**，EP=0 不能替代 O3 drained | 只能作为另一个较弱契约 |

**选择 A。** B 的重试只解决调度，不解决 cold frontend 状态；仍需生命周期 hook，
比 A 增加事件管理而没有正确性优势。A 不触碰 rename/commit/LSQ/ROB 执行结构，
没有降低任何 stage 的 drain 判定，也不修改 DrainManager 计数。详细说明：
`apps/tigon/drain_lifecycle.md`。

### 10.2 精确根因与 hook

新增只读 `apps/tigon/drain_diag.gdb`；修复前证据
`build/tigon/sim-1n-1794224800504327882/{gem5-0.gdb.log,node0/trace.log}`：

- DrainManager 最后 count=2，确为 CPU0/CPU5。
- **CPU0** 最后 `tryDrain` tick=4016908000，仍显示 Fetch/Decode/Rename/IEW 未drained。
  同tick的既有 `threadExitEvent` priority=64，在 tick priority=50 后清理；它把前端改Idle、
  清掉线程通信状态，并取消下一tick=4016908500。随后快照的 instList/removeList/exitingThreads
  均空、各stage终态正常，但没有任何下一次 `tryDrain` 来通知 manager。
- **CPU5** instcount=0、activeThreads空，BAC/Fetch却仍是 startup Running；tickEvent
  `when=0`、从未入队。startup activity 使 `wakeCPU()`直接返回，并非一定能提供“一次tick”。
- `Commit::isDrained()`检查 microPC、ROB、interrupt，**不检查**drainPending/drainImminent；
  单凭 drainImminent=false 不能认定 Commit 还需要 guest 指令来找边界。

最小可复现补丁 `apps/tigon/o3_drain_lifecycle.patch`，**仅应用到**
`build/tigon/isolated/gem5/src/cpu/o3/cpu.cc`，新增19行：

1. `CPU::drain()`：SE下 `Halted && readLastActivate()==0` 的未激活context，调用已有
   `bac.haltThread/fetch.haltThread`，补齐缺失的前端终态。BAC仍断言FTQ空，之后完整
   `isCpuDrained/drainSanityCheck`照常检查；不作用于 suspended/live context。
2. `CPU::exitThreads()`：原halt/erase循环之后调用已有`tryDrain()`，在退出事件已完成真实
   清理之后通知。只有Draining且全部stage/list判定通过才signal；不强制置Drained。

保持第9节隔离CHI修复；主`gem5/src`、P3及Phase1/2源树不编辑。Docker构建日志
`build/tigon/drain-build.log`显示`scons: done building targets`，补丁通过`git apply --check`。

### 10.3 验证方法、输入冻结与失败记录

`run_sim.py --drain`现在要求`m5.drain()`实际返回，并验证
`DrainManager.isDrained()`；`nodeN/drain.json`记录begin/end tick、drain wall、调用次数。
`--debug-flags Drain`记录manager pass次数及CPU完成通知。保留原业务、WAL/fsync、
ORDER八项、NODE final与UBCC四项责任门禁。宿主deadline轮询不是guest sleep，
没有固定延时排空，没有以tick增长作为完成证据。

另一会话正在重建默认ELF并修改metadata适配；本次用`drain_freeze.py`在
`build/tigon/drain-study/`冻结源码、platform、模拟器before及ELF，完整编译命令/SHA见
`inputs.json`。仅冻结副本将packed word还原为ordinary `atomic64`，不修改另一会话
业务实现。冻结源码包含另一会话新增的metadata报告调用，其零计数及`mode=token-cas`
标签**不代表**本次packed word使用token CAS；源类型与hash才是输入依据。
共享宿主有其他仿真，wall只能作本次运行记录，不能宣称严格性能提升或零host开销。

失败记录（保留原收据，不补造PASS）：

- `sim-1n-1794224800504327882`：原binary只读诊断，count=2时gdb主动停止，NONPASS。
- `sim-1n-1794225321408529505`：修复后YCSB1 C++全局drain实际完成（CPU0在
  4127579000通知、manager在4127766598完成第二pass），但收据调用
  `m5.ticks.fromSeconds(1)`发生int/float TypeError，进程rc1，**NONPASS**。
  已改为`1.0`，重新跑完整验收，不改写该次收据。
- 同批`sim-1n-1794225333025484594` TPC-C1已在启动时加载旧计时代码，也因同一
  TypeError退出；C++ trace两pass完成，收据仍NONPASS。
- `sim-1n-1794225643764625052`、`sim-2n-1794225643803878715`：全局drain、
  ordinary/UBCC清零均通过，旧runner却把UBIO自然退出0也视作提前中止条件，
  在gem5退出收尾时杀掉尚未退出的child（`exits_before_cleanup`的gem5为null）。
  两项仍NONPASS；同期no-drain control `sim-1n-1794225643831798454`同样受影响。
  当前runner由并行会话改成仅UBIO非零退出触发break；本会话已核对该逻辑并重新验收，
  既不把kill后的rc冒充自然退出，也不把runner竞态归为O3 drain失败。
- `sim-2n-1794225643829079627`：TPC-C2 **进入drain前**触发CHI Invalid transition，
  `gem5-0.log:11672–11675`为`system.cpu3.l2 addr=0x4c9a040 event=SnpRespData_I_PD
  state=BUSY_INTR tick=10481819000`，wall1050.493s。两节点manager_passes=0，
  不能归为drain生命周期修复失败；该业务期CHI问题仍BLOCKED，后续正常退出样本不能抵消。

### 10.4 最终矩阵

**四项正常退出样本的本专项门禁全部PASS**。每节点6core、1worker、2次成功事务，
相同冻结ordinary-metadata ELF；每节点gem5/UBIO自然退出0，guest code0，
全局drain=true，ordinary_pending=0，ORDER其余7项0，NODE final，
UBCC outstanding/pending_requesters/resident_waiters/tombstones=0，WAL非空及fsync通过；
TPC-C每节点前后两次一致性通过。YCSB oracle仍为commit序列，不扩张为全表值证明。

下列run路径前缀为`build/tigon/sim-{1,2}n-`；sim包括最后drain，wall为整次runner。

| workload/nodes | run后缀 | wall(s) | sim(s)/node | drain sim(ns)/node | drain wall(ms)/node | 结果 |
|---|---|---:|---|---|---|---|
| YCSB/1 | `1794226050976592463` | 418.655 | 0.004377828738 | 253.238 | 5.762 | PASS |
| YCSB/2 | `1794226233606189153` | 565.924 | 0.005997967924 / 0.005972962380 | 192.424 / 324.880 | 4.324 / 7.977 | PASS |
| TPC-C/1 | `1794226188520105169` | 820.791 | 0.011966510440 | 201.940 | 3.380 | PASS |
| TPC-C/2 | `1794226702703789725` | 860.090 | 0.012242109432 / 0.012209609944 | 229.432 / 154.944 | 3.616 / 3.950 | PASS样本；此前业务期CHI失败仍保留 |

**次数：**每节点`m5.drain()`调用1次、DrainManager `tryDrain` 2 pass、最终
`Drain done`1次；CPU0在原exit事件后异步通知1次，CPU5首pass直接drained。
四项共6个模拟节点，即6次API drain、12个manager pass。无固定sleep排空、
无guest helper/额外TC、无新增helper事件。

**额外开销：**补丁没有新增模拟事件类型或guest指令；只有drain入口和既有exit事件
中的同步C++检查，不能把host执行成本称为字面0。真实排空继续处理既有内存/退出事件，
因此增加154.944–324.880ns模拟时间，约退出前sim的0.001269%–0.005785%；
测得drain host时间3.380–7.977ms，包含Drain debug输出，非正式ROI性能数据。
冻结输入的原binary/no-drain对照`sim-1n-1794226058423230746`自然退出PASS，
wall398.952s、sim0.004254683s；after/drain样本wall418.655s、sim0.004377829s。
前者没有全局drain门禁，且业务期sim本身已有变化、并发宿主负载不同，
**不能把整次wall差19.703s或sim差当成补丁开销**；可直接归因的收尾开销以上述
同一次运行的begin/end区间为准。

实际模拟器SHA：

```text
before  f36c21a151c3f3c1f15d912caf88949a91d9d158e77bb7f47c506993bb75fb24
after   3d420e892564fb5a79306197f5f0f11bdf420b2f620bf01fbbfdb95f47836fc8
patch   52c3c184a5cfe561c4ef1884b8db7767b3fe2eedce20a5a9ad332924b076a75b
```

`drain_evidence.py`逐文件比较隔离src和P3 snapshot，仅差
`cpu/o3/cpu.cc`及第9节已有的`mem/ruby/protocol/chi/CHI-cache-actions.sm`，
没有改rename/commit/LSQ/ROB执行源码。完整SHA、命令、终态、检查在各run的
`result.json`、`nodeN/drain.json`、`nodeN/trace.log`及
`build/tigon/drain-study/{inputs,implementation,summary}.json`。

复现（已有冻结产物；全部Docker）：

```sh
docker exec -w /work p6-tigon-20261108 python3 apps/tigon/run_sim.py \
  --nodes 2 --workload tpcc --timeout 1800 \
  --gem5 build/tigon/drain-study/gem5-after.opt \
  --binary build/tigon/drain-study/bench_tpcc.elf --drain --debug-flags Drain
# nodes=1/2，workload及binary对应改为ycsb/tpcc；完整实跑命令见receipt。
docker exec -w /work p6-tigon-20261108 python3 apps/tigon/drain_evidence.py \
  build/tigon/sim-1n-1794226050976592463 build/tigon/sim-2n-1794226233606189153 \
  build/tigon/sim-1n-1794226188520105169 build/tigon/sim-2n-1794226702703789725
```

### 10.5 交付结论与边界

**CPU0/CPU5正常退出后的全局drain阻塞已由A的最小生命周期补丁解决，专项PASS。**
P7可复用隔离补丁与严格`--drain`退出门禁；运行中checkpoint/CPU切换/ROI drain-resume
没有在本专项测试，不能直接宣称已覆盖。若未来仍有stage真实非空，则保留NONPASS并定位
具体完成回调；仅在证明确需异步重试时才采用B，不能用轮询遮蔽无法变化的状态。

P6整体仍受业务期CHI Invalid transition及其他既有门禁限制，本次不修协议或发布QPS。
没有commit，Phase1/2及MySQL目录未由本会话编辑；所有构建、运行、模拟和证据脚本均在
`ubcc-dev:ubuntu20.04`。并行会话的metadata/runner其他改动保留，不归为本drain补丁。

## 11. STLR → 默认 token-CAS（续接 provider EOF 后完成证据整理）

### 11.1 实现、线性化点与上游对应

`apps/tigon/platform.h:95–121`新增`metadata_atomic64`，size/alignment仍8字节；
`prepare.py:29–39`无条件将**TwoPLPashaMetadataShared.atomic_word**替换为该类型。
默认`arm-bench`不需要`P6_TOKEN_METADATA`，旧实验分支已移除；`P6_METADATA_STLR_BASELINE`
只用于显式命名的对照ELF，不被默认业务target定义。

`store(v)`名称保留以最小化上游改动，但实际是load expected + token-aware CAS重试。
成功Phase-2 CAS的STLXR/token提交是单点线性化时刻，返回前不留下可被远端LDAR反复取消的
普通STLR写升级。Phase-2 `dmb sy; ldaxr; compare; stlxr`先排序受保护数据再发布元数据；
读者成功acquire latch后才能访问这些数据。该条件是coherent visibility，不是WAL持久化，
也不代替全局drain。进展依赖现有token仲裁，不能称为wait-free。

正确性前提保留上游：构造发生在发布前；活跃word的读改写在其内部latch持有期间进行，
其他参与者只poll或尝试取得latch，不能修改其字段。因此desired值不会覆盖其他合法写者。
unlock清掉latch位后不再写该word；失败CAS不改变shared word，按当前expected重试。
地址、reader count、writer/latch、next-key/CLOCK/SCC位布局和原NO_WAIT判断均保留。

**必须区分两个上游结构**：BTree `OLTPRWSpinLatch/NodeLock`已经用RMW；上游
`TwoPLPashaMetadataShared`原版在内部latch保护下确实用store。本适配借鉴前者的RMW
线性化机制，不把两种位布局或升级API混为一谈。

|操作|上游BTree锁|默认TwoPLPasha packed路径|
|---|---|---|
|读锁|CAS(reader+1)，iterator fetch_add|CAS取得内部latch，NO_WAIT检查，CAS写reader+1，CAS释放latch|
|写锁|无reader/writer时CAS设置writer|CAS latch，检查reader/writer，CAS设置writer bit，CAS释放latch|
|升级|唯一reader CAS→writer；optimistic version CAS|不虚构packed upgrade API；既有状态转换在latch内用CAS发布；BTree升级保留原CAS|
|读解锁|CAS(reader-1)/fetch_sub|CAS latch，CAS写reader-1，CAS释放latch|
|写解锁/降级|CAS清writer或置reader；version fetch_add|CAS清writer，原tid/payload写，CAS释放内部latch|
|轮询|atomic load|LDAR，不在观察到latch已持有时发RMW|

BTree的`compare_exchange_strong/fetch_add`早已映射到`atomic64`的Phase-2 CAS循环，
本次没有改它。普通private数据/受latch保护的payload仍用普通读写，由release排序；
root、ring、epoch属于独立协议，没有全部改成metadata类型。详见`apps/tigon/METADATA_RMW.md`。

### 11.2 703.9s超时并非可以直接归因于RMW

旧`sim-2n-1794171866710596359/node1/guest.err:44–46`显示Executor在只提交1次时退出，
而node0已达2次并广播STOP，node1 Coordinator仍等待第2次。计数功能模式的停止条件不同步。
修复`core/Manager.h` overlay：非leader接收STOP后还须等自己的stopFlag（本地配额已达）才停worker；
配额已达worker继续服务remote请求，避免停止数据服务。另将n_commit的load+store0改exchange(0)，
防止采样丢失并发提交。它们仅服务功能计数模式，非正式ROI逻辑。

启动器`run_sim.py:113`已改为仅UBIO **非零**退出才提前中止，UBIO rc0不再打断gem5收尾。
所有检查使用`exits_before_cleanup`；超时kill后的返回码不能改成成功。
`sim-2n-1794225190153798490`保留原提前终止NONPASS：业务已退出、队列0，但gem5未收尾。
修正后的成功样本均gem5/UBIO自然退出0、guest code0、真实global drain完成，没有固定sleep排空。

### 11.3 固定验证环境：不重做drain，不覆盖drain-study

本轮只复制已完成drain专项的隔离binary到`build/tigon/rmw-validation/gem5.opt`并冻结：

```text
gem5 SHA256 3d420e892564fb5a79306197f5f0f11bdf420b2f620bf01fbbfdb95f47836fc8
YCSB ELF  1cd1f79265fb84c12bff0a62cce31de4ecafe68be88b3ced134a6dee5b128477
TPC-C ELF d01020bdb0f1d0ad93859d347739f61fd61d3902b02199baf0a9b5d5db5f5a3a
latch ELF e8414cf5a666c3e6b1948c43ceb0c2bd409bb70ebf1fdcbccbe1feda2a8592fa
```

没有改drain/O3/CHI实现，没有覆盖`build/tigon/drain-study/`。latch对照使用原P2 gem5
`fe06153a...e510`；业务使用上述冻结binary，报告清楚区分。provider EOF前已完成的收据直接核验，
不重新宣称未跑的项目通过。当前续接没有再次遇到provider EOF。

### 11.4 验证结果（成功样本与失败均保留）

每节点1worker、2次提交，业务6core/3cluster、`--drain`；TPC-C tiny数据不变。
路径均在`build/tigon/`，下表为runner gate，不扩大成全量业务稳定性证明。

|测试|run目录|wall(s)|sim(s)/node|WAL bytes/node|结果|
|---|---|---:|---|---|---|
|latch 2n并发3轮|`sim-2n-1794225091435233378`|60.935|0.001280542 / 0.001283119|—|PASS，逐轮acquire/release、值、order归零|
|YCSB 2n cross=50|`sim-2n-1794225952472483143`|415.513|0.004227173418 / 0.004201947620|10305 / 9276|PASS样本，**本次worker metadata RMW=0，覆盖不足**|
|TPC-C 1n|`sim-1n-1794226379843084257`|743.197|0.011695625762|2054|PASS，前后2次一致性|
|TPC-C 2n|`sim-2n-1794229697626078603`|926.630|0.012848435100 / 0.012884256434|4233 / 6795|PASS样本，前后4次一致性；非零metadata RMW|
|TPC-C 2n前次|`sim-2n-1794228644560966304`|798.602|tick11184335000时panic|非空|FAIL，CHI SnpResp_I/BUSY_INTR|
|YCSB 2n cross=100|`sim-2n-1794230707218847149`|1103.369|未正常退出|非空|FAIL，2+2提交及metadata完成后清理超时|
|cross=100短窗口诊断|`sim-2n-1794231847466499876`|754.027|未正常退出|非空|FAIL，控制消息等待，见下节|

PASS业务样本均满足：两个guest精确commit序列、Coordinator退出、receive ring `remaining=0`、
WAL非空及实际fdatasync、gem5/UBIO自然退出0、global_drained=true、ordinary_pending及其他order
责任0、UBCC四项责任0。YCSB的value oracle仍为提交序列，不声称独立全表值校验。
TPC-C随机2次mixed不证明五类事务全部覆盖。

**默认RMW实际计数（per-thread API，不是全系统合计）**：

|样本/node|loads|store请求|CAS调用|comparison失败|成功RMW|
|---|---:|---:|---:|---:|---:|
|latch node0|81|21|31|0|31|
|latch node1|696|23|38|3|35|
|TPC-C 2n node0 worker|60|16|26|0|26|
|TPC-C 2n node1 worker|32|14|16|0|16|
|强制remote YCSB node0 worker|3703|260|396|0|396|
|强制remote YCSB node1 worker|2481|255|403|1|402|

`store请求`已由CAS执行，不是实际STLR条数。Phase-2 assembly内部SC重试不计入API comparison失败；
单独保存UBCC周期采样sc_attempts/sc_success/sc_fail_invalid等。例如latch home0最后采样
151 attempts/150 success/1 invalid，TPC-C2n home0 103/103、home1 46/46；不是逐请求完整硬件总数。

另`metadata_test.cc`对实际上游packed API运行4线程×500更新：reader/write/next-key位正确、
失败CAS不改值、2000次protected累加、最终word只剩原offset、size=8全部PASS。
日志`build/tigon/rmw-validation/metadata-test-build.log`。它是原生正确性补充，不冒充UBCC。

### 11.5 与普通STLR开销对照

`make latch-stlr-baseline`只生成`latch_stlr_baseline.elf`，同数据/并发3轮、同P2 simulator：
`sim-2n-1794229552657543811` 122.035s timeout，第一轮不能完成，无final metadata报告。
token-CAS对应样本60.935s完成所有3轮，API共69次CAS、66次成功RMW、3次比较失败。
其44个store请求现在各自需要至少一次额外RMW，相比STLR增加token/LLSC/fence开销；
但baseline不终止，**不能给出合法的同完成工作量吞吐比或百分比开销**。
历史业务STLR样本存在负载/随机事务/模拟器差异，也不作正式性能比较。

### 11.6 尚未闭合的问题、确切trace与下一方案

**不能把cross=50偶然无metadata访问的PASS当作完整RMW liveness验收。**
强制cross=100两节点各提交2次，metadata成功RMW396/402次并打印worker退出；
停在`Coordinator::gather_and_print`前后控制消息交接，尚未打印队列终态/Coordinator exits。
短窗口诊断node0 CPU4 PC `0x426d8c..0x426d98`为`Manager::wait4_stop`空队列轮询；
node1 CPU1 PC `0x4269f8..0x426a0c`在`BufferedReader::fetch_message`观察ring head/tail均7，
VA `0xffffe8010110/0xffffe8010118`。这不是packed-word unlock循环。
提取保存在`rmw-validation/remote-cleanup-node{0,1}.trace`。
下一方案：断在Manager STOP/ACK及Coordinator STATISTICS send/receive，转储共享ring
head/tail/count/ready和未完成store identity，检查控制消息发布/升级与轮询相互干扰；
若证据要求queue publication改RMW，须作为明确的transport边界修复，不能悄悄把所有store换掉。

TPC-C2n失败完整信息：

```text
sim-2n-1794228644560966304/gem5-0.log
panic: Invalid transition
system.cpu1.l2 time:22368670 addr:0x100100c0 event:SnpResp_I state:BUSY_INTR
tick=11184335000
Cache_Controller::doTransitionWorker → doTransition → wakeup
```

地址属于共享transport区域，而非该样本已打印的packed元数据释放点。
后续带短窗口的样本成功不删除该失败，不能证明此race已修复。下一步在上述tick前采集
同line TBE/expected snoop及回包，交给协议专项；本任务不改CHI、不重做drain。

结论：**默认packed RMW代码已交付，布局/值语义与并发组件验证通过，旧703s配额退出bug已修；
完整业务存在PASS样本，但强制远端负载的退出稳定性仍BLOCKED。** 所有失败收据保留。

### 11.7 命令与产物

```sh
docker exec p6-tigon-20261108 make -C apps/tigon latch-probe arm-bench
docker exec p6-tigon-20261108 make -C apps/tigon metadata-test latch-stlr-baseline
docker exec p6-tigon-20261108 python3 apps/tigon/run_sim.py --nodes 2 --workload components --binary build/tigon/latch_probe.elf --timeout 180
docker exec p6-tigon-20261108 python3 apps/tigon/run_sim.py --nodes 2 --workload ycsb --gem5 build/tigon/rmw-validation/gem5.opt --timeout 900 --drain
docker exec p6-tigon-20261108 python3 apps/tigon/run_sim.py --nodes 1 --workload tpcc --gem5 build/tigon/rmw-validation/gem5.opt --timeout 1000 --drain
docker exec p6-tigon-20261108 python3 apps/tigon/run_sim.py --nodes 2 --workload tpcc --gem5 build/tigon/rmw-validation/gem5.opt --timeout 1200 --drain --debug-flags RubyProtocol,RubyCHIGeneric,ProtocolTrace --debug-start 11050000000 --debug-end 11300000000
docker exec p6-tigon-20261108 python3 apps/tigon/run_sim.py --nodes 2 --workload ycsb --ycsb-cross-ratio 100 --gem5 build/tigon/rmw-validation/gem5.opt --timeout 1100 --drain
docker exec p6-tigon-20261108 python3 apps/tigon/rmw_evidence.py
```

交付：`METADATA_RMW.md`、`metadata_test.cc`、`rmw_evidence.py`、`rmw_freeze.py`，
`build/tigon/rmw-validation/{freeze,summary}.json`及metadata日志、trace。
未commit、未改Phase1/2或MySQL、没有覆盖drain-study冻结产物，没有正式ROI/QPS。

## 12. forced-remote 控制消息/ring cleanup 专项

> **续调结论见12.6–12.9**：标准NDEBUG fast已实跑；stale-clean-only fast一过一失败，
> 不能称“只是debug assert”。另定位snoop回包误路由到demand TBE并仅在隔离树修复；
> 修复后3次cross100×8tx/node PASS、TPC-C2n opt PASS。磁盘保护已启用，默认无oev全量落盘。

### 12.1 范围与已取得的定位证据

本轮固定`build/tigon/rmw-validation/gem5.opt` SHA
`3d420e892564fb5a79306197f5f0f11bdf420b2f620bf01fbbfdb95f47836fc8`。
`platform.h`（metadata RMW）、`platform.cc`、`sim_config.py`及drain-study均未修改。
新增`ring_overlay.py`，只适配Tigon transport/control路径和诊断。

消息类型来自`core/ControlMessage.h:15`：STATISTICS=0、SIGNAL=1、ACK=2、STOP=3；
`Manager.h` leader在STOP广播后`wait4_stop`、CLEANUP后`wait4_ack`；
`Coordinator.h:546–602`在workers退出后通过同一CXLTransport发送/等待STATISTICS。
`Dispatcher.h:115–141`将STATISTICS送coordinator_queue，其余控制消息按worker id送Manager。
因此Manager等待STOP不等价于worker还在等待业务reply，也不证明ready丢失。

原ring布局（`common/MPSCRingBuffer.h:206–213`）为56字节：
entry尺寸/容量后依次head(+24)、tail(+32)、count(+40)、offset_ptr(+48)。
root0分配在offset0x100c0，故ring0 count为home0 PA **0x100100e8**，
tail为**0x100100e0**；两者及head共享一个64B缓存行。
**更正早期即时定位**：`0x100100e0`是tail，不是count。诊断不能只凭“ring控制字”猜字段。

不改guest ELF的gdb样本`sim-2n-1794237988233806582/gem5-1.gdb.log`捕获：

```text
node1 Manager cpu=4 context=4 generation=69 seq=187
address=0x100100100e0（node1视图的home0 ring0.tail）
load=true acquire=true cpuReturned=true sealed=true
Atomic child home=0 socket=0 id=780 visible=false complete=false
local Control child已完成；pendingReadTxns=0 pendingGrantTxns=0
```

它将该次阻塞具体缩小到**Manager发送控制消息时的tail reservation/token原子完成**，
而不是packed metadata解锁，也不是已有证据证明的credit溢出/重复消费。
同次大量其他pending地址为node1 private栈，不能全部算ring请求。
该次gdb在node1停下并退出，node0随后超时，因此不作为自然退出验收。

尝试读取模拟cache副本的脚本已保留，但该次没有成功输出足以还原完整head/tail/count/ready
的缓存副本；**没有编造失败时的完整ring快照**。此前第11节两个完整失败分别卡在Manager
STOP和Coordinator statistics阶段，不能无证据归并为同一个失效点。

### 12.2 消息级诊断及扰动边界

`P6_RING_TRACE=1`记录reservation/ready/head各阶段及slots；`control`仅记录
SEND_BEGIN/SEND_DONE、DISPATCH、STOP_CONSUMED/ACK_CONSUMED，避免全slot dump过强扰动。
逐阶段输出的旧ring样本`sim-2n-1794236115891533493`正常完成，gdb脚本在进程退出后读取
`this`报错，wrapper rc1，receipt保持NONPASS；不把调试错误伪装成业务失败或PASS。
随后无guest日志旧ELF也有成功样本`...9200562524368`/`...9977891085765`，说明时序敏感；
它们仅是对照，**不是修复证据**。

`sim-2n-1794237209429880987`及control日志`...4240954297874581`另遇业务CHI/DynInst失败，
保留原日志。最小`ring_probe.cc`仅保留上游ring连续轮询，16条数据后STOP/ACK/STATISTICS样式
3条校验payload，容量8；曾正常退出而没有重现目标超时，因此不宣称它是完整复现。
该旧runner仍按普通components期望判为NONPASS，未改写历史receipt。

### 12.3 transport候选修改及安全性

默认`ring_overlay.py`现作以下局部修改，`P6_RING_FIX=0`可生成旧ring诊断对照：

1. head、tail、count各`alignas(64)`，分开单消费者head与多生产者tail/count的权限竞争；
   ring对象大小/数组stride变更，由同一ELF按`sizeof`分配，不改消息payload格式或offset指针ABI。
2. `ready=1`发布、`ready=0`回收和head前进改为现有Phase-2 token CAS循环的exchange。
3. 原count fetch_add admission、full rollback、tail ticket reservation和count fetch_sub归还保留。
4. 结束检查不再只看tail-head：输出并断言`head==tail && count==0 && sum(ready)==0`。

单消费者负责clear ready/head；先copy payload再release发布ready=1；消费者acquire观察ready后
才读取payload，先copy/clear/head再归还count credit，producer拿到credit后才能复用slot。
因此没有提前归还slot或丢弃未完成消息。publisher/counter上的RMW仍有单点提交。
此改动减少同line不同owner干扰并避免普通publication store升级饥饿，**不声称解决底层所有
token仲裁/CHI失败**。两项变化尚未做独立消融，不能把改善全归给其中一项。

`ring_native_test.cc`运行3生产者×1000、容量8，多次回绕，逐producer顺序/校验和通过；
最终head=tail=3000,count=ready=0（`build/tigon/ring-native-test.log`）。这是真实上游ring测试，
不是原生结果冒称UBCC。

### 12.4 forced cross=100验证与消息链

所有运行均2节点、每节点6core/1worker、16 keys、50/50读写，使用原冻结模拟器和原metadata RMW。

|样本|wall(s)|sim(s) node0/node1|结果|
|---|---:|---|---|
|候选+control日志 `sim-2n-1794242005748028395`|595.769|0.008177403434 / 0.008153288268|PASS，2+2事务，STOP/ACK/STATS完整交接|
|默认无日志/无gdb `sim-2n-1794242885582381832`|528.722|0.007116975936 / 0.007106514900|PASS，2+2事务，完整ring和协议终态|
|每节点8事务扩展 `sim-2n-1794243437246583794`|1126.614|未正常退出|FAIL：node1 DynInst instcount≤1500断言|

control日志的实际链：node0→1 SIGNAL(type1/68B)，node0→1 STOP(type3/64B)，
node1 STOP_CONSUMED，node1→0 STOP，node0 STOP_CONSUMED；
node1→0 ACK(type2/64B)，node0 ACK_CONSUMED；
node1→0 STATISTICS(type0/124B) SEND_BEGIN/SEND_DONE；双方Coordinator退出。
完整SEND/DISPATCH记录在guest.err；类型提取在`build/tigon/cleanup-study/summary.json`。

默认无诊断输出样本：

```text
node0 metadata rmw=267; P6 RING_FINAL head=8 tail=8 count=0 ready=0
node1 metadata rmw=277; P6 RING_FINAL head=7 tail=7 count=0 ready=0
每节点 commits=2; WAL=8247B/8247B，fdatasync成功
gem5/UBIO全部自然退出0；guest code0；global_drained=true
ordinary_pending/order_children及其余order责任全0；UBCC四责任0
```

默认ELF SHA `f3b195206bb6d9f50655c74b1a688240b0d5c7f6a432763381cc08ec0c033aa9`。
2+2是小规模功能闭环，不能扩张为长期稳定性/正式QPS验收。
8事务失败位置`src/cpu/o3/dyn_inst.cc:85 cpu->instcount <= 1500`，不是global drain或
packed metadata自旋；按范围没有增加阈值或改O3。

### 12.5 cross=50与cross=100差异及剩余下一步

第11节cross50 PASS worker metadata RMW为0，业务不需要迁移/remote replies，控制消息数量少；
cross100必经data migration、remote request/reply与共享表访问，ready/credit回绕及多写者竞争更多。
旧失败trace `0x426d8c`在`Manager::wait4_stop`，另一例两个worker均退出后停在statistics，
gdb再定位到ring0.tail Atomic child780未完成。没有证据证明STOP被覆盖或重复credit，不能用
“ready丢失”作为确定结论。

本次transport局部修改后完整cross100闭环PASS，但历史每一种超时仍缺同次完整ring/cache/token
快照，整体稳定性还受8事务DynInst失败影响。下一步应：
1. 在token child780对应Home的原子队列/turn/replay/result-ack边界抓取不可变请求id；
2. 读取同一时刻sender/consumer各cache与TBE副本（包含node-local PA前缀），恢复ring tail reservation
   和count credit关系，避免用backing DRAM旧值断言；
3. 独立对比仅padding/仅RMW，固定transaction seed、保留相同消息序列；
4. 对8事务DynInst上限另提引用生命周期最小复现，不修改本任务范围外pipeline。

TPC-C CHI失败 `sim-2n-1794228644560966304` 原证据完整保留，不当成cleanup，也没有被本次PASS覆盖。
本轮没有provider EOF；没有commit、没有改Phase1/2/MySQL/drain/metadata RMW。

复现：

```sh
docker exec p6-tigon-20261108 make -C apps/tigon arm-bench ring-test
docker exec p6-tigon-20261108 python3 apps/tigon/run_sim.py --nodes 2 --workload ycsb \
 --ycsb-cross-ratio 100 --gem5 build/tigon/rmw-validation/gem5.opt --timeout 1100 --drain
# 诊断构建：P6_RING_TRACE=control（或1）make；旧ring对照：P6_RING_FIX=0 make
docker exec p6-tigon-20261108 python3 apps/tigon/cleanup_evidence.py
```

### 12.6 标准gem5.fast / NDEBUG与8事务重复验证

资源约束全程保持容器cpuset **12–19**，`inputs.json`及`fast.json`记录affinity；未切远端。
冻结于`build/tigon/stability-study/`：最新transport YCSB ELF
`f3b195206bb6d9f50655c74b1a688240b0d5c7f6a432763381cc08ec0c033aa9`，
TPC-C ELF `10d1fc79b3710625bd2422bfbe4d9ed94d9b306a902124a1d586318d966f2b50`。
元数据、drain、transport源码和这些guest ELF本轮均未改变。

构建命令（既有隔离树，仅4个build jobs）：

```sh
docker exec -w /work/build/tigon/isolated/gem5 p6-tigon-20261108 bash -lc \
 'FRAMEWORK_BACKEND_LIB=/work/build/framework/lib/libframework_local.a scons build/ARM/gem5.fast --ignore-style -j4 > /work/build/tigon/stability-study/fast-build.log 2>&1'
```

`src/SConscript:682`标准fast定义`NDEBUG,TRACING_ON=0`；`dyn_inst.cc:77–91`的
instcount计数/1500断言在`#ifndef NDEBUG`内。**未改阈值、未删除断言、未改DynInst或译码**。
stale-clean已有补丁+drain已有补丁的fast SHA为`a157780cede32df2609a3ae647334940458b3e9b61c1d04b921b192c5cda954c`。

同一cross100、8tx/node release重复结果：
- `sim-2n-1794273705344660047`：PASS，wall1557.787s；8+8 commit，RMW1144/1714非零，
  head=tail16/15，count=ready0；WAL41253/41267B，sim0.018857767180/0.018847234926s。
- `sim-2n-1794275286527610738`：FAIL，wall1612.974s，node1 runtime CHI panic：
  `system.cpu3.l2 addr=0x100009cc0c0 event=SnpRespData_I_PD state=BUSY_INTR`，tick19209842500。
  这是release仍存在的协议错误，不是被NDEBUG禁掉的assert；没有以第一条PASS覆盖。

因此结论是“标准release可越过debug计数阈值，但旧版本仍不稳定”，不是“计数增长已证明无害”。
尝试gdb检查DynInst/微操作的样本`...1794277120543369715`受ENOSPC，
`...1794279520622938403`在诊断期network/UBIO均SIGKILL（原因未证实，不能当协议结果）；
未获得足够证据证明debug计数增长的引用生命周期根因。有效release失败栈在CHI dispatch，
没有guest unknown-instruction/翻译fault，不凭空改ARM译码或微操作展开。

### 12.7 与stale-clean不同的CHI根因：snoop reply被送给冻结demand

诊断仅在`build/tigon/isolated/gem5/src/mem/ruby/protocol/chi/CHI-cache-ports.sm`加DPRINTF，
未改Phase1/2协议树。`sim-2n-1794281875639890521`记录：

```text
10752768500 system.cpu0.l2 Cache-8 addr=0x10000601540
incoming=SnpRespData_SC_PD responder=Cache-5
activeReq=SnpSharedFwd activeState=BUSY_BLKD activeExpectedSnp=1 activeExpectedReq=0
redirect target: req=CleanUnique state=BUSY_INTR expectedSnp=0 expectedReq=0
```

对应`gem5-1.gdb.log`停在`Cache_Controller::doTransitionWorker`，event=SnpRespData_SC_PD，
state=BUSY_INTR，传入m_tbe_ptr为`is_req_tbe=true`的CleanUnique需求TBE。
从栈`Cache_Wakeup.cc:218`和端口trace可见：活动snoop拥有该响应，但端口在
`is_snp_tbe && is_req_hazard`下无条件把data路由给被挂起的demand，响应也把所有non-CompAck重定向。
这使合法snoop响应落入没有相应expected debt的BUSY_INTR，而非坏编码或目录sharer丢失。

第9节stale-clean修的是发送端把SC误编码I；此处编码正确、**TBE归属错误**。
第9节补丁已存在仍能失败，构成不同根因对照。
历史精确`0x100100c0/SnpResp_I`在最新transport ELF的首次诊断中未复现（`...1794272232455754068`
正常退出），不能伪造同地址同事件证据；本次直接证实的是同类SnpRespData_SC_PD错误路由。

最小修复文本`apps/tigon/chi_hazard_routing.patch`：snoop response/data枚举不参与向demand的
重定向；仍交给活动snoop原处理函数。真实晚到的demand response/data保留原buffer/redrive路径，
CompAck语义不变，不添加BUSY_INTR宽松transition、不丢回复、不改sharer/owner、不删断言。
只应用在隔离树，独立冻结`gem5-hazard.fast/opt`；补丁已`git apply --check`验证文本可用。

```text
hazard fast SHA 30edfdede417b6acd2d033cbbeccd865af2d3fa985984192c787c0f91b40cf13
hazard opt  SHA 925a6be940d948375cbc1cccaccba84b90714d647955d0148726049584191c8a
```

不变量：每个snoop expected-response计数只能由其snoop回复消费，demand期望只由demand完成消息消费；
端口选择先按消息所属协议类区分，再决定是否需要hazard重定向。当前修复遵守此归属，保留原
`Receive_SnpResp/Receive_SnpDataResp`的expected-count/目录校验。尚未宣称覆盖所有叠加hazard组合。

### 12.8 修复回归、ENOSPC中断与日志硬预算

hazard修复后同一冻结guest，cross100、8tx/node连续三条正常样本：

|run后缀（sim-2n-）|wall(s)|sim(s) node0/node1|成功RMW node0/node1|ring head=tail node0/node1|WAL B node0/node1|
|---|---:|---|---|---|---|
|1794283963071970869|1586.777|0.019728582338 / 0.019718184768|1562 / 1510|15 / 14|43321 / 37163|
|1794285565098579331|1315.597|0.018113094544 / 0.018101915754|1159 / 1597|15 / 14|34050 / 44349|
|1794289777752227259|1773.582|0.017831976554 / 0.017822383244|1398 / 1300|18 / 17|43319 / 35085|

全部8+8事务、ring count=ready=0、guest/gem5/UBIO自然退出0、global drain、ordinary_pending/
order_children等八项order为0、UBCC四项责任0。NODE final advisory pending有终端退休项2/4，
不谎称该字段全部0。没有复现child780阻塞；此次没有逐id780历史日志，不能把不同session的
相同数字id当同一identity。YCSB值oracle仍为事务序列与既有断言，非独立数据库全值验证。

最新assert-enabled patched TPC-C2n：`sim-2n-1794291788391706398` PASS，wall1012.892s，
sim0.012452217598/0.012512537766s，前后4次一致性，WAL4660/8954B，head=tail4/3、
count=ready0，全部退出/drain/order门禁通过；窗口10750000000–10755000000仅5us。
该回归不覆盖或删除原`SnpResp_I/BUSY_INTR`失败收据。

**ENOSPC处理事实**：此前patched TPC-C `sim-2n-1794286904986842941`在约5.18e9tick日志
写满盘，pump及finally的ps抛异常，遗留node0/network/UBIO进程。接到磁盘通知后先枚举ps，
只kill确认的残留42116/42122/42124/42130/42136，原run目录未删，写`interrupted.json`明确
storage observation FAIL，未补造PASS/result。用户已清理磁盘，活动运行没有被删除。

指定PASS `1794285565098579331`原收据保留，另复制result、guest、drain、terminal日志及stats到
`stability-study/protected-pass-1794285565098579331/`，manifest逐文件SHA。

新run保护（`run_sim.py`，不改Phase1/2）已实跑：
- 默认不设置`EP_ORDER_EVIDENCE_ROOT`，不生成`.oev.gz`；线上统计order记录、clear/clearAck数。
  full仅`--evidence`或环境`EP_ORDER_EVIDENCE=1`显式开启（失败重跑/debug也须明确选择），
  不自动重跑、不声称能追补此前丢弃的全量identity。
- 子进程`RLIMIT_FSIZE`默认128MiB/文件，含debug trace、oev、WAL；core大小0。
- 控制台每component约16MiB加有界terminal tail；run总量监控512MiB，reserve2GiB，
  超预算/低reserve则NONPASS清理。总量按秒监控存在一次检查间隔overshoot，**单文件内核限额是硬上限**。
- pump写盘失败记录observation error并继续排空pipe；ps写盘失败不能跳过实际子进程清理。
- 冻结binary仍将完整记录输出管道，故主机处理开销未消除；默认只是不落盘，不冒称源头不生成。

摘要模式8tx run `1794289777752227259` 总文件43,265,776B、oev文件0；
TPC-C run `1794291788391706398` 总文件41,991,308B、oev文件0。证明没有再2.2GB/run。
低限额反例`sim-2n-1794293019753058550`（`--file-limit-mib 1 --evidence`）启动即
`OSError: File too large`，NONPASS并清理，证明限额不会被当作成功。

### 12.9 最新结论、证据与复现

- A的debug guard是NDEBUG条件代码；标准release一度也失败，故不能说“只有assert”。
  hazard修复后8tx连续3次通过；第13节又增加1次带严格SnpResp校验的release 8tx PASS。
  debug引用计数增长不再追查，标记为debug-only、non-blocking；未改O3/阈值。
- B直接抓到不同于stale-clean的回复TBE误路由，隔离最小patch与回归已交付。
- transport、metadata、drain保持冻结；cpuset始终12–19；无commit/远端操作/正式ROI。
- 本轮磁盘失败与原因不明的SIGKILL诊断均单列，不纳入协议PASS；无provider EOF。

证据：`build/tigon/stability-study/{inputs,fast,hazard-inputs,summary}.json`、
`hazard-misroute.trace`、`hazard-routing-minimal.patch`、`trace-archives.json`、
`protected-pass-1794285565098579331/`；说明`apps/tigon/STABILITY.md`。
较大trace由本轮无损gzip校验后归档，用户清理时生成的`.zst`也按只读解压提取，未丢弃错误记录。

```sh
docker exec p6-tigon-20261108 python3 apps/tigon/run_sim.py --nodes 2 --workload ycsb \
 --ycsb-cross-ratio 100 --transactions 8 --binary build/tigon/stability-study/bench_ycsb.elf \
 --gem5 build/tigon/stability-study/gem5-hazard.fast --timeout 2200 --drain
docker exec p6-tigon-20261108 python3 apps/tigon/run_sim.py --nodes 2 --workload tpcc \
 --binary build/tigon/stability-study/bench_tpcc.elf --gem5 build/tigon/stability-study/gem5-hazard.opt \
 --timeout 2100 --drain --debug-flags RubyCHIGeneric,ProtocolTrace \
 --debug-start 10750000000 --debug-end 10755000000
docker exec p6-tigon-20261108 python3 apps/tigon/stability_evidence.py
```

## 13. P0-1 CHI hazard 定向验证实验矩阵（2026-11-11）

本节只补P0-1证据与P0-2/P1-1的明确结论；不改Phase1/2、MySQL、drain、metadata RMW和transport默认路径，
未commit，cpuset始终12–19。DynInst不再作为P0根因追查。

### 13.1 输入、补丁与冻结二进制

在隔离树`build/tigon/isolated/gem5`上同时保留：

- `apps/tigon/chi_hazard_routing.patch`：10种`SnpResp*`和14种`SnpRespData*`不参与向被冻结demand TBE的
  hazard重定向；真实demand回复仍走原buffer/redrive路径；不新增宽松transition、不丢回复。
- `apps/tigon/chi_stale_copyback_candidate.patch`：stale `CompDBIDResp`保留clean-shared的副本语义。
- 新增`apps/tigon/chi_snpresp_validation.patch`：只在`Receive_SnpResp`/`Receive_SnpDataResp`的
  expected计数前增加校验；不改变transition、不改变回复处理流程：
  - 计数前`assert(expected_snp_resp.expected() > 0)`，拒绝额外/重复回复；
  - `responder`必须在`dir_sharers`中；
  - 按类型校验owner角色（`I_PD/SD/UC/UD`要求owner==responder；`SC*`要求owner不存在或==responder；
    `I_Fwded_UC/UD_PD`要求单sharer等）；
  - 计数后`assert(expected_snp_resp.expected() >= 0)`；未知SnpResp/SnpRespData类型直接error。
  若误路由的目标状态可接受该事件，校验会在计数前暴露“没有对应expected debt/responder不在目录”；
  若目标状态根本不接受该事件，仍由原`Invalid transition` panic暴露。两种路径都不会静默消费。

`apps/tigon/check_snpresp_coverage.py`对枚举与路由谓词做集合比较，结果
`build/tigon/hazard-validation/snpresp-coverage.json`：response 10/10、data 14/14，missing/extra均为空。
验证补丁反向`patch -p1 --dry-run -R`通过。

冻结输入（`build/tigon/hazard-validation/inputs.json`）：

```text
gem5-validate.fast  25ceda152e41e2f167760e090c2d8be6da35bc9ce367f35487a02be1bf1efaff
gem5-validate.opt   3090163b168d78a9243f9a3b29ba45ea7ec7896cff2cace3862d64571be2cb78
chi_hazard_routing.patch        40aad4c3cbee0af7a11c4a50a85affe6c4dd2608e8926b60d03c1f04dcb78a8a
chi_snpresp_validation.patch    0da468fc22d8839362ad53b248154f203a42201a50b2c4db7e59a561298084be
chi_stale_copyback_candidate.patch 5e150a6d6ed95c03c91e4070bd1737de64cae2d12ac871adc144dbb439f46d2a
bench_ycsb.elf f3b195206bb6d9f50655c74b1a688240b0d5c7f6a432763381cc08ec0c033aa9
bench_tpcc.elf 10d1fc79b3710625bd2422bfbe4d9ed94d9b306a902124a1d586318d966f2b50
```

### 13.2 实验矩阵

|实验|run|结果|关键技术证据|
|---|---|---|---|
|YCSB 2n cross=100 8tx #1|`sim-2n-1794283963071970869`|PASS 1586.8s|hazard.fast；8+8提交；ring 15/14→0/0；WAL 43,321/37,163B；RMW 1562/1510|
|YCSB 2n cross=100 8tx #2|`sim-2n-1794285565098579331`|PASS 1315.6s|hazard.fast；ring 15/14→0/0；WAL 34,050/44,349B；RMW 1159/1597|
|YCSB 2n cross=100 8tx #3|`sim-2n-1794289777752227259`|PASS 1773.6s|hazard.fast；ring 18/17→0/0；WAL 43,319/35,085B；RMW 1398/1300|
|YCSB 2n cross=100 8tx + 校验|`sim-2n-1794329496156339158`|PASS 2049.4s|validate.fast；8+8提交；ring 18/17→0/0；WAL 42,310/44,349B；RMW 1600/1397；严格SnpResp断言未触发|
|TPC-C 2n #1（validate.opt）|`sim-2n-1794323895107068544`|PASS 1050.2s|dist=10/15；ring 3/2→0/0；WAL 4,233/5,503B；consistency 2/2|
|TPC-C 2n #2（validate.opt）|`sim-2n-1794324953375804376`|PASS 1071.1s|dist=20/15；ring 4/3→0/0；WAL 9,819/3,196B；RMW 13/8；consistency 2/2|
|TPC-C 2n #3（validate.opt）|`sim-2n-1794326032500318684`|PASS 1103.2s|dist=10/30；ring 4/3→0/0；WAL 3,795/4,649B；RMW 13/8；consistency 2/2|
|TPC-C 2n #4（validate.opt）|`sim-2n-1794327154092475498`|PASS 1061.9s|dist=25/10；ring 3/2→0/0；WAL 10,246/1,026B；consistency 2/2|
|TPC-C 2n #5（validate.opt）|`sim-2n-1794328224217209725`|PASS 1219.4s|dist=15/20；ring 5/4→0/0；WAL 13,246/7,638B；RMW 26/16；consistency 2/2|
|components 2n 默认|`sim-2n-1794322799228168370`|PASS 35.1s|`exact_values`、ring push/pop、latch/next-key、drain、responsibility全通过|
|components 2n validate|`sim-2n-1794329456107949809`|PASS 33.1s|同上；validate.fast 未触发协议断言|
|低限额反例|`sim-2n-1794293019753058550`|FAIL（预期）|`--file-limit-mib 1 --evidence`，`OSError: [Errno 27] File too large`；属launcher/参数，不是协议失败|
|历史同址事件|`sim-2n-1794228644560966304`|保留FAIL|`SnpResp_I/BUSY_INTR addr=0x100100c0 tick=11184335000`；同址未复现，见13.3|

所有业务PASS run的`result.json`均显示两侧`drain_metrics.calls=1/global_drained=true`、
`ring_credit_drained=true`、`ubcc_responsibilities_zero=true`、WAL非空；TPC-C两侧均有2次
`TPC-C consistency check passed!`。TPC-C #1/#4的metadata RMW=0，仅作为退出/一致性样本，
不作为RMW覆盖证据；#2/#3/#5和YCSB 8tx提供了非零RMW。

路由归属/TBE归属的确认方式是：10+14类型枚举集合相等（机器检查）、补丁文本只排除snoop类而
不改demand分支、严格校验要求回复所属TBE必须仍有expected debt且responder在目录，上述4次8tx与
5次TPC-C均未再出现`P6-HAZARD-RSP/DATA`误路由panic或`Invalid transition`。
本轮没有新增逐消息routing counter；因此“snoop只归active snoop、demand仍可redrive”是代码路径+
严格断言+正回归证据，不是每条消息的统计计数。

### 13.3 历史`0x100100c0/SnpResp_I`复现结论

历史失败证据完整保留，未删除、未被本次PASS覆盖：

```text
sim-2n-1794228644560966304/gem5-0.log
panic: Invalid transition
system.cpu1.l2 time:22368670 addr:0x100100c0 event:SnpResp_I state:BUSY_INTR
tick=11184335000
```

该run使用的旧TPC-C ELF为`9c7a04495687...82cf2f`。本轮扫描`build`下全部441个`*.elf`
（`build/tigon/hazard-validation/elf-scan.txt`），没有该SHA；当前TPC-C为`10d1...f2b50`，
drain-study为`62da...4fcb8`。因此同一ELF/同一trace的精确重放不可得；此前最新transport ELF的
首次诊断`sim-2n-1794272232455754068`正常退出，也未复现同址。结论按事实记为：
**同类根因（snoop reply被重定向到无expected debt的demand TBE）已由`SnpRespData_SC_PD`样本证实并修复；
同地址`0x100100c0/SnpResp_I`未复现，不伪造同址证据。** 这正是第13.1节严格校验要防止的静默误消费。

### 13.4 P0-2与P1-1结论

- **P0-2（DynInst）**：`src/cpu/o3/dyn_inst.cc:85`的`cpu->instcount <= 1500`位于`#ifndef NDEBUG`，
  是debug guard，不是release correctness门槛。NDEBUG的`gem5.fast`在cross=100 8tx上已有
  3次hazard PASS + 1次validate PASS（上表），无CHI panic；DynInst引用计数不再追查、不调阈值，
  标记为**debug-only、non-blocking**。
- **P1-1（components）**：`components`是上游组件回归（DSM MPSC ring、TwoPLPasha latch、
  next-key B+Tree、offset边界），不是YCSB/TPC-C业务。`sim-2n-1794293019753058550`的exit 1
  无fatal来自显式低限额测试`--file-limit-mib 1 --evidence`，gem5日志首行
  `OSError: [Errno 27] File too large`；默认128MiB/512MiB重跑PASS（35.1s/33.1s），
  明确排除协议失败。`components --drain`尝试只缺drain专用检查（该模式没有产生`drain.json`），
  因此component门以不带`--drain`的功能结果为准，不把该差异当作协议PASS或FAIL。

### 13.5 剩余风险与复现

- TPC-C #1/#4的metadata RMW=0，说明这两次只覆盖退出/一致性，不覆盖metadata CAS；已保留原样，不补写。
- YCSB 8tx validate的node1记录`cas failures=2, rmw=1397`，为竞争重试；`exact_values`、
  ring/WAL/drain/responsibility均通过，未据此放宽任何断言。
- 历史同址未复现；无法证明所有hazard叠加组合已覆盖，只能证明本次10+14类型枚举、严格计数/目录校验
  与5次TPC-C + 4次8tx release回归通过。本轮未人为撤掉routing patch做负例长跑；历史误路由trace里
  target `expectedSnp=0`，正对应新增的首条`expected() > 0`断言，但该对应关系没有单独注入样本。
- 本节仍非formal ROI/QPS，不改变drain、metadata、transport冻结结论。

```sh
docker exec p6-tigon-20261108 python3 apps/tigon/run_sim.py --nodes 2 --workload tpcc \
 --gem5 build/tigon/stability-study/gem5-validate.opt --timeout 1800 --drain \
 --tpcc-neworder-dist 10 --tpcc-payment-dist 15
docker exec p6-tigon-20261108 python3 apps/tigon/run_sim.py --nodes 2 --workload ycsb \
 --ycsb-cross-ratio 100 --transactions 8 \
 --gem5 build/tigon/stability-study/gem5-validate.fast --timeout 2400 --drain
docker exec p6-tigon-20261108 python3 apps/tigon/check_snpresp_coverage.py
```

证据汇总：`build/tigon/hazard-validation/{matrix.json,inputs.json,snpresp-coverage.json,elf-scan.txt,
matrix-raw.json,validate-build.log,validate-build.exit}`；
补丁与检查器：`apps/tigon/{chi_snpresp_validation.patch,check_snpresp_coverage.py}`。

## 14. 2n2s / 8n1s 拓扑推广（2026-11-11）

本节把已验证的2n1s路径推广到2n2s和8n1s；不改Phase1/2/MySQL/drain/metadata RMW，不commit。
所有构建/仿真在Docker内；本地cpuset保持12–31，不切换远端cpuset。8n1s重负载经用户确认挂远端
`cgc@10.129.163.38`执行。

### 14.1 架构盘点：已有支持、缺口和修复

已有支持（未改上游Phase2）：

- `configs/dsm_smoke.py`已接受`--num-nodes 1..8`、`--num-sockets 1|2`，按`NodeConfig`生成
  每socket local-private/routing/metadata-backstore/DSM范围，`external`遍历node×socket。
- `gem5/configs/ruby/CHI_ubcc_framework.py`已按socket创建UBAdapter、EP-SNF、HN-F、MetaRNF；
  EP-RNF绑定本节点所有HN-F；`setup_dsm_va_mapping`为每个进程映射所有`(homeNode,homeSocket)`段。
- `ubio`按`(node,socket)`进程建模，gid=`node*num_sockets+socket`，CLI已支持
  `--socket/--num-sockets`；`networksim`模块id同一规则并要求所有plane全连接。
- `run_sim.py`原本已统一一次`M1_SESSION_ID`/`EP_OUTER_ORDER`给全部节点；P3 device env、WAL和
  gem5 outdir按节点独立。1n1s/2n1s的既有PASS保留。

发现的缺口与修复（均只在P6 runner/guest适配层）：

|缺口|修复|
|---|---|
|`run_sim.py`只接受1/2节点，topo/networksim/ubio/gem5全硬编码`sockets=1`|新增`--sockets 1|2`、nodes 1..8；topo对`nodes*sockets`个plane生成全连接；每plane一个ubio；gem5传真实`--num-sockets`|
|`sim_config.py`硬编码`--num-sockets=1`，guest未得到socket数|`run_sim`导出`TIGON_DSM_SOCKETS`；`sim_config`仅在sockets>1时写入`Process.env`，1-socket环境不变|
|`platform.cc`拒绝nodes>2、只映射socket0，打包offset无socket字段|映射全部node×socket（最多32 plane）；offset编解码为`home*num_sockets+socket`；free/root/native路径同步；1-socket编码保持兼容|
|`components.cc`按`nodes*compat_size`检查offset边界|改为`planes=nodes*sockets`|
|重建components后gflags静态初始化在4个SE进程下abort|`components.elf`改用`-Wl,--whole-archive -lpthread`（与latch/business ELF一致）|
|components固定1MiB ELF PA放置与重布局后guest冲突|component手工映射起点改为node_base+16MiB；business仍走`Process::initState`的MemPool分配|
|检查只按node聚合，2n2s每node有2个ubio|按plane检查ubio exit，新增`ubcc_responsibilities_zero_sN`，node只有全部socket通过才PASS|

**datadir/WAL边界**：每个gem5节点仍只有一个guest进程，`--log_path`、`guest.log/err`和node outdir按node独立；2n2s的两个socket共享该node datadir，不按socket再拆，保持与guest进程模型一致。

**仍未闭合的架构缺口**：`cxlalloc_malloc`仍把guest对象分配在本地node的socket0；
2n2s证明4个CHI/EP/UBIO plane均能建立、运行和退出，但socket1的DSM **数据放置**没有业务分配覆盖。
因此2n2s可称拓扑/控制面/跨节点业务PASS，不能称socket1数据面压力已覆盖。

新拓扑使用的guest ELF（platform.cc扩展后重建，原stability-study冻结副本未覆盖）：

```text
components.elf  8fd46ea79e9d08b435a9da8f42e4f91c9653567ae65114b85984eb4df9c77865
bench_ycsb.elf  9ddc24928afa7e117f32e6915ab8b69dbb8df0f07ae8137e998d7b7ad6857970
bench_tpcc.elf  c6db1c70384713eb6600911061cc76c770677fb706e17f8e3728596c0108b828
```

### 14.2 2n2s

|实验|run|结果|关键证据|
|---|---|---|---|
|components 2n2s|`sim-2n2s-1794364485952049621`|PASS 76.3s|4 plane；2 gem5+4 ubio；`[Q1-DSM-MAP] ... 2 sockets/node (4 DSM segments)`；每node socket0/1的`Port gem5_ubio`/`STEP5`/`UBADAPTER-STARTUP`均bound；ring/latch/next-key/drain/responsibility全通过|
|YCSB cross=100 8tx/node|`sim-2n2s-1794368687808534008`|PASS 6167.1s|8+8提交；ring 18/17→0/0；WAL 37,167/38,201B；RMW 1089/1326；drain once/global drained；4 plane UBCC责任全0|
|TPC-C 2n 小数据|`sim-2n2s-1794375404982769403`|PASS 1097.2s|dist=10/15；ring 3/2→0/0；WAL 1,026/5,691B；consistency 2/2；RMW=0（该样本未触发metadata）|

2n2s YCSB在P5 MySQL o3长跑争用下耗时6167s；首个3600s样本`sim-2n2s-1794364581466377500`
按超时NONPASS保留（有WAL/无CHI panic），第二次7200s才完成。不能把超时样本改写成PASS。

### 14.3 8n1s

|实验|run|结果|关键证据|
|---|---|---|---|
|components 8n1s 本地|`sim-8n1s-1794376657237285249`|PASS 367.3s|8 plane；8 gem5+8 ubio+nsim；本地load约29，仅作拓扑功能样本|
|components 8n1s 远端|`sim-8n1s-1794382098373404393`|PASS 235.6s|同8 plane；远端512核/944GiB；确认本地争用而非协议缺陷|
|TPC-C 8n1s 远端|`sim-8n1s-1794386808590954947`|PASS 2022.9s|8节点各2提交；gem5退出tick14,180,539,438；ring全0；WAL 8节点非空；consistency 2/2；RMW=0|
|YCSB cross=100 8tx/node 远端|`sim-8n1s-1794386808901139267`|PASS 4693.3s|8节点×8提交；ring 15–34→0/0；WAL 39,234–47,470B/节点；RMW 964–2971；8 plane UBCC责任全0；remote cpuset64–127|

8n1s远端首次TPC-C/YCSB样本`sim-8n1s-1794382951879516463`、`...1794385429224791964`
使用了旧稳定副本ELF（`f3b1952...`/`10d1fc7...`），guest在DB初始化后报`pilot topology`；
这是输入版本不匹配，不是新二进制协议失败。改用`9ddc249...`/`c6db1c7...`后TPC-C PASS。
这些失败收据保留，不删除，也不计入PASS。
远端容器使用`--cpuset-cpus=0-63`（TPC-C）和`64-127`（YCSB），本地容器cpuset仍为12–31，未切换。

### 14.4 复现命令

```sh
# 2n2s（本地）
docker exec p6-tigon-20261108 python3 apps/tigon/run_sim.py --nodes 2 --sockets 2 \
 --workload components --timeout 600
docker exec p6-tigon-20261108 python3 apps/tigon/run_sim.py --nodes 2 --sockets 2 \
 --workload ycsb --ycsb-cross-ratio 100 --transactions 8 \
 --gem5 build/tigon/stability-study/gem5-validate.fast --timeout 7200 --drain
docker exec p6-tigon-20261108 python3 apps/tigon/run_sim.py --nodes 2 --sockets 2 \
 --workload tpcc --gem5 build/tigon/stability-study/gem5-validate.opt --timeout 4200 --drain \
 --tpcc-neworder-dist 10 --tpcc-payment-dist 15
# 8n1s（远端容器内相同run_sim）
python3 apps/tigon/run_sim.py --nodes 8 --sockets 1 --workload tpcc \
 --binary build/tigon/bench_tpcc.elf \
 --gem5 build/tigon/stability-study/gem5-validate.opt --timeout 14400 --drain
```

证据：本地`build/tigon/topology-validation/{architecture-audit.json,local-matrix.json,remote-matrix.json,matrix.json}`及
`build/tigon/sim-*s-*`；远端`/mnt/data-xfs/cgc/cc-ep-remote/p6-topology-20261111/build/tigon/sim-8n1s-*`，
其中components/TPC-C/YCSB均已回拷到`build/tigon/topology-validation/remote/`；
旧ELF输入不匹配样本`1794382951879516463`/`1794385429224791964`也已回拷到
`build/tigon/topology-validation/remote-input-mismatch/`，不删除。
