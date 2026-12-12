# P5 真实 split CHI/EP/UBIO 多节点接入

**O3完整阶段最新状态：recover与独立oracle PASS；prepare有宿主退出竞态限定。**
`o3full1r` 已正常完成，`stage_passed=true, mysql_architecture_passed=true`：
18commit/6abort、192数据SQL、XA清零、队列和协议责任清零，两gem5/UBIO宿主退出均0。
用户启动的 `o3full1` 已执行完两节点SQL/XA prepare、正常关库、
guest exit code0、队列及协议责任清零；旧运行器在UBIO正常退出时提前清理node1宿主gem5，
原始 `result.json` 仍FAIL。独立 `prepare-admission.json` 审计事务/持久数据后准入恢复，
明确 `raw_launcher_passed=false, clean_host_exit=false`，不改写原收据。
**SQL/XA功能闭环通过；“两阶段宿主全部自然exit0”的严格原始prepare门禁仍未通过。**
本轮未重复启动prepare。详见第10节。

**L2诊断更新**：限定窗口＋GDB已在相同tick复现并抓到TBE：`SnpResp_I` 应属于
活动snoop TBE，却被 `CHI-cache-ports.sm:93-97` 重定向到保存的CleanUnique demand TBE。
根因是response dispatch过宽，非缺少BUSY_INTR transition；本轮未修改状态表。详见第8节。

**续做更新（2026-11-10）**：evidence默认摘要已实现并通过on/off/retry PoC对照。
完整MySQL运行不再因access展开停止，推进至InnoDB后在私有L2触发新的
`BUSY_INTR + SnpResp_I` invalid transition；完整SQL/XA仍未通过。详见第7节。

## 当前结论

**跨节点架构和最小两节点PoC已建立并实测；完整MySQL SQL/XA架构验收尚未完成。**
本次不把既有classic Atomic单System PASS当作多节点架构结果。

| Gate | 证据 | 结果 |
|---|---|---|
| 两独立gem5→CHI→EP→UBAdapter→UBIO→networksim远端DSM请求/结果 | `cp3` | PASS，精确payload/offset/队列/协议归零 |
| 两节点未修改ARM mysqld `--version`，CHI/P3动态加载 | `cv1` | PASS，仅版本/加载，不是SQL |
| 每节点mysqld＋agent/coordinator，48上下文 | `cm3` | 1200s wall超时，未SQL ready；非PASS |
| HA-VI同路径队列PoC | `ch2` | 120s wall超时，应用无PASS；非PASS |
| 8节点MySQL smoke | 未运行 | 前置2节点SQL/XA gate未通过 |

全部Docker内执行，未commit、未修改P1/P2 harness、MySQL二进制或O3 pipeline。
独立P5 gem5只继承此前SE页回收修复，并调整Ruby Set构建容量到256。

## 1. 架构对齐及部署

完整盘点与设计：`apps/mysql_dsm/ARCHITECTURE.md`。

可复用生产入口：
* `tests/e2e/test_e2e.py:3951,4050-4140,4577-4653`：分节点CHI、协议退出责任和TERMINATE模式。
* `tests/e2e/run_multi.sh:92-105,1414-1415`：PDES参数、metadata、HA home-controller选择。
* `configs/dsm_smoke.py` / `apps/dsm/run_smoke.py`：P2原语所需flag、拓扑和DSM映射。
* `gem5/configs/ruby/CHI_ubcc_framework.py:161-574`：生产HNF/EP-SNF/RNF/MetaRNF/UBAdapter。
* `framework/Port.hh:20-40`、`UBAdapter.cc:2290-2334`：共同1ps单位和保守PDES safeTs。

新P5文件（不导入测试harness）：
* `apps/mysql_dsm/chi_config.py`：每节点独立gem5 System/event queue，生产CHI/EP域。
* `run_chi.py`：networksim、每节点ubio、每节点gem5；独立IPC、profile参数、边界、清理、oracle。
* `transport.hh` 的 `P5_CHI` 分支：P2 `se_segment`，替换classic预映射；ring/offset/LL-SC原语不改。
* `chi_workload.hh`：每节点本地mysqld SQL连接、双agent/双coordinator线程、prepare/recover生命周期。
* `chi_sync.hh`：DSM每home阶段计数和node0发布的未来模拟时间起点。
* `chi_probe.cc`：真实传输PoC，不执行SQL，绝不计入8数据SQL事务验收。
* `build_chi.py`、`build_chi_gem5.py`：独立ARM/模拟器构建；`chi_status.py`、`chi_evidence.py`、`collect_chi.py`：证据。

网络全连接link delay410000ps，Port `EP_SYNC_INTERVAL_PS=EP_LINK_LATENCY_PS=2500`。
每节点单socket、2GiB DSM segment；本地私有内存仅 `[node<<40, node<<40+2GiB)`
可用于SE分配，routing/metadata/DSM不入heap pool。
DSM VA=`2^48-(N+1)*2GiB+home*2GiB`；PA=`node<<40+(2+home)*2GiB+offset`。
数据访问必须经CHI HNF→EP-SNF，不能走classic memory或host shared mmap。
节点间SQL请求/结果走DSM，agent→本地mysqld才用UNIX socket。

每个gem5只含自己的System，因此P3 PersistentDevice的per-System FIFO天然独立；
每节点datadir在 `runN/nN/data`，guest socket `/p5/nN/mysql.sock`，rootfs只读复用。
MySQL performance_schema=OFF用于现有2GiB私有内存布局，是否足够仍待完整启动验证。

CPU选择：Ruby/CHI不能直接套classic Atomic；已验收P2外层fence/LL-SC依赖O3路径。
使用O3仅用于受限功能运行，未做30+30 ROI、性能容量搜索或QPS。

## 2. 两节点PoC实测

最终 `build/mysql_dsm/cp3/result.json`：wall **12.029s**，两gem5/两ubio均exit0。
networksim作为服务在节点和UBIO正常退出后按准确PID结束（rc=-9），不是其自然退出证明。

| 项目 | node0 | node1 |
|---|---:|---:|
| 返回tx | 100 | 101 |
| 远端结果 | 1001 | 1000 |
| 请求 / 响应 | 1 /1 | 1 /1 |
| 最终节点tick（含观察窗） | 474230000 | 473653000 |
| LL commits / SC success | 4 /4 | 4 /4 |
| atomic replays | 8 | 8 |
| NODE pending | 0 | 0 |

双方 `P5-CHI PROBE PASS ... queues_empty=1`，精确核对远端Request和Response、
offset mailbox、事务ID和来源。程序使用P5 transport，不是仅运行P2历史smoke。
最终UBCC样本tick400000000：outstanding、pending_requesters、resident_waiters、tombstones全0，
atomic_active/tokens/waiters等全0；HOME-ORDER与ORDER责任也全0。
节点exit后额外0.2ms模拟观察窗只用于等待现有周期home-state收据；PASS仍检查计数而非耗时。

初版`cp1`有应用/节点PASS，但最后home样本在中途，未作为完整责任归零证据；
增加观察窗后`cp2/cp3`明确收据全零。最新launcher也校验ORDER/HOME字段。
最终严格gate复跑 `cp4` 同样PASS（wall12.027s），结果明确标记
`mysql_architecture_passed=false`、`acceptance_scope=DSM transport probe only; no SQL`。

## 3. 真实MySQL启动试跑与阻塞

`cv1` 两个独立CHI节点运行原始 `mysqld --no-defaults --version`，输出均8.0.46，
两gem5/ubio exit0，wall337.350s。此模式没有初始化datadir、SQL或XA。

接入全服务时的三次尝试：
1. `cm1`：`image_file_data.cc:105 Failed to open /lib/ld-linux-aarch64.so.1`。
   修复P5配置顺序：在 `SEWorkload.init_compatible` 前设置interp root，未改gem5。
2. `cm2`：`Set.hh:214 Number of bits(64) < size specified(148)`。
   每节点48CPU产生148CHI控制器；独立P5构建 `NUMBER_BITS_PER_SET=256` 后实例化通过。
3. `cm3`：两节点实际运行mysqld与P5，1200.681s wall到边界，**未SQL ready**。

`cm3`最终可观察状态：

| 项目 | node0 | node1 |
|---|---:|---:|
| 最后周期tick | 24300000000 | 24300000000 |
| P3设备完成 | 104 | 160 |
| fsync | 0 | 0 |
| 最后NODE侧ordinary_pending | 27 | 2 |
| HOME outstanding/waiters/tombstones | 全0 | 全0 |
| P5输出 | BEGIN，仅此 | BEGIN，仅此 |
| mysqld进度 | 尚无server日志 | starting，guest0.016276s |
| 数据SQL/XA/队列闭合 | 未到达 | 未到达 |

此结果既不能判PASS，也不能仅凭tick/非零pending判死锁。P3 syscall种类和设备完成推进，
目前明确的是完整启动成本超出本次界限。

具体性能阻塞证据（解压行号）：
* `cm3/gem50.log.gz:54391`：`EPBackend.cc:4694`，tick5119187500，
  mysqld cpu0 `dmb ishld` 的 `totalEntries=1511848`、`chunks=18641`。
* node1同类快照1511882条。来源是 `EPBackend.cc:4655-4707` 枚举整代前驱并展开证据。
* `cm3/gem50.log.gz:110453`、`gem51.log.gz:104720` 保存最后P3设备完成。
* `cm3/evidence-summary.json` 保留计数、行号和截短示例，原始gzip完整保留。

下一步具体路线：
1. 在P5配置增加 `P3_OBSERVE` 和阶段性stats采样，按PC/提交指令/SQL状态量化loader及
   dictionary阶段，而非只延长tick预算；先给下一次2节点boot有界4–8小时预算。
2. 对outer-order的**证据输出**增加独立P5非测量阶段压缩/关闭开关，不改变fence选择、
   dependency/完成语义。当前只有 `EP_ORDER_TC` 测试选择，不用伪造TC来绕过证据。
   如需实现开关，应在独立P5构建的EP evidence层评审，不能改O3 pipeline。
3. 若内存越界：保持DSM2GiB ABI，新增明确的本地私有DRAM范围/NodeAddressMap适配，
   不能把metadata或DSM当私有heap。现有2GiB低参数MySQL是否足够尚无PASS。
4. 到SQL ready后执行当前prepare→fresh session recover，再以oracle和全部责任归零作为2节点gate。
   只有此gate通过才执行8节点小数据冒烟。

## 4. HA-VI试跑

`ch1` 为启动器错误：gem5选ha-vi但ubio仍默认ubcc。证据保留、不计HA。
已对照 `run_multi.sh:1414` 补齐 `--home-controller=ha-vi --ha-exact-bytes=134217728`。
`ch2` 实际HA控制器已工作，但120.188s wall边界内无应用PASS，**HA未通过**。
最后tick11.6e9、两home `controller=ha` 责任均0，但各212次LL/SC成功、应用仍在轮询；
仅看home归零不足以接受。下一步按队列head/tail、实际消息身份和HA数据发布路径定位。
本次不修改HA算法，不能以UBCC PoC代替HA验收。

## 5. 时间/恢复/退出合同

各gem5 event queue独立，通过现有UBAdapter/Port safeTs推进，同1ps tick origin。
网络固定link模型无带宽/拥塞，sync quantization属于模拟器尾延迟；不据此报告QPS。
`chi_sync.hh` 的未来start_ns和阶段屏障已实现，但**完整MySQL未到该边界，尚未实测**。
`chi_workload.hh` 实现每节点本地服务，复用原Coordinator/execute；
恢复从`--prior`复制各节点正常关闭的datadir/journal、重建网络/DSM会话后核对prepared XID。
此SQL/XA恢复代码已交叉编译，尚未在CHI全服务成功跑到，不声称恢复PASS。

## 6. 构建、命令和交付证据

| 二进制 | SHA256 |
|---|---|
| `gem5-chi.fast`（Set256） | `226f1390aba558ed5f103551b7609dedab9e72307ee13e7f2258f13fd1018604` |
| `mysql_dsm.chi.arm` | `26f54138de24b5b70ea58f9dd12a7a7fb34f49da591002435b39959258cbb0ce` |
| `chi_probe.arm` | `3615bd68b4544badf490f70e167c43041618c8b0af504902a93757fd0d7fdaa8` |
| mysqld8.0.46（原始） | `63ee9e2f51c1d52331b4ee8217969395f33fe676f17414c3d1ad2e9c49b901f5` |
| ubio | `b1db838f0cf51ffbb46066fa7cbc5bb758f0d7bbf4c23379c60c8a8222f26fe5` |
| networksim | `217182a25afd74deb7065f8d7f948ffce3d447408ffa05411d3be688d352b151` |

标准Docker `ubcc-dev:ubuntu20.04` / 容器 `p5-se-20261109`。

```sh
docker exec p5-se-20261109 python3 apps/mysql_dsm/build_chi_gem5.py
docker exec p5-se-20261109 python3 apps/mysql_dsm/build_chi.py
docker exec -d p5-se-20261109 python3 apps/mysql_dsm/run_chi.py \
  --out build/mysql_dsm/cp3 --gem5 build/mysql_dsm/gem5-chi.fast --timeout 120
docker exec -d p5-se-20261109 python3 apps/mysql_dsm/run_chi.py \
  --out build/mysql_dsm/cm3 --mode prepare --contexts 48 \
  --binary build/mysql_dsm/mysql_dsm.chi.arm --gem5 build/mysql_dsm/gem5-chi.fast --timeout 1200
docker exec p5-se-20261109 python3 apps/mysql_dsm/chi_evidence.py build/mysql_dsm/cm3
docker exec p5-se-20261109 python3 apps/mysql_dsm/collect_chi.py
```

复跑必须换新out。每run有 `commands.json`、`environment.json`、`topo.json`、
`nodeN/architecture.json/config.ini`、P5日志、P3本地datadir、完整gzip协议输出和`result.json`。
汇总归档 `apps/mysql_dsm/evidence/chi-20261109/`，包含完整trace原路径、字节数和SHA。
已有classic 1/2节点结果和二进制完整保留，不作本轮架构验收依据。

## 7. Evidence默认摘要与后续两节点试跑

### 7.1 改动范围与开关

只修改独立P5树 `build/mysql_dsm/se-work/gem5/src/mem/ruby/protocol/chi/ep/EPBackend.{cc,hh}`；
不改公共gem5/P1/P2、O3 pipeline、MySQL或CHI协议状态表。
可复现应用入口 `apps/mysql_dsm/apply_evidence.py`，精确baseline文本断言后生成
`build/mysql_dsm/order-evidence.patch`；`build_chi_gem5.py`自动调用。

默认：
* 不注册全量evidence stream、不构造per-access字符串/prelude、不写全量order文件。
* fence BEGIN/SNAPSHOT/RETURN的详细输出仅显式开启时使用；默认每fence保留
  `[ORDER-FENCE-SUMMARY]` snapshot/return，含cutSeq、auditEntries、targetCount、pending、tick。
* summary的auditEntries是整代audit容器大小，**不是声称精确selected access数**。
* 不删除/改写协议audit，不改真实 `pending.targets`、beginFence、fenceReady、sendOuterFence、
  consumeFence、完成回调或CHI路由。省掉的是证据枚举/格式化/输出。

展开条件：`EP_ORDER_EVIDENCE=1`、`EP_ORDER_DIAGNOSTIC=1`、
`EP_ORDER_EVIDENCE_FAILED=1` 或 `EP_ORDER_EVIDENCE_RETRY=1`。
launcher提供 `--evidence summary|full|failed|retry|debug`，默认summary。
failed/retry表示**失败后的显式诊断复跑**，从启动保留完整prefix；
不会声称能在运行末尾重建已省略的历史，亦未因普通backpressure自动展开百万行。

新gem5 SHA：`0eb86885dd8878735b37c7becdf98958635b69b2005f7e8eac4c26f15226d924`。
ARM P5仍为 `26f54138de24b5b70ea58f9dd12a7a7fb34f49da591002435b39959258cbb0ce`。

### 7.2 双节点on/off/retry对照

| Run | 模式 | 应用及协议 | 每节点展开数 | 每节点summary | wall |
|---|---|---|---|---|---:|
| es0 | summary | PASS | 0 /0 | 8 /8 | 15.033s |
| es1 | full | PASS | 37 /820 | 0 /0 | 17.042s |
| esr | retry | PASS | 37 /820 | 0 /0 | 12.031s |

es0/es1并行小对照，不作性能比较；guest结果完全相同。两home均4次LL/SC成功、
queue/NODE/ORDER/HOME/UBCC责任归零。es0没有`.oev.gz`，es1每节点各一个。
`check_evidence_modes.py` 检查输出缺失/存在与应用结果，结果在 `evidence-modes.json`。

### 7.3 完整MySQL运行 em1：新CHI阻塞，非PASS

准确命令：

```sh
docker exec -d p5-se-20261109 python3 apps/mysql_dsm/run_chi.py \
  --out build/mysql_dsm/em1 --mode prepare --contexts 48 \
  --binary build/mysql_dsm/mysql_dsm.chi.arm --timeout 14400 --observe
```

同前真实split CHI/EP/UBIO/UBCC、每节点P3 device。默认summary；设4小时上限，
**实际在5977.429s（99.62分钟）因节点1abort提前失败，不是wall timeout**。
两节点都进入InnoDB初始化，但没有ready/SQL/XA，recover/oracle未执行。

| 指标 | node0 | node1 |
|---|---:|---:|
| P3完成 | 838 | 889 |
| fsync | 31 | 33 |
| access列表展开 | 0 | 0 |
| fence摘要 | 274 | 572 |
| 最后周期tick | 162600000000 | 162600000000 |
| 最后ordinary_pending | 2 | 2 |
| sampled活线程峰值 | 7 | 7 |
| 最终进程exit | -9（失败清理） | -6（abort） |

node1 stats已记录cpu0/1/2/3/4/5/6/7/8/9/10/47执行指令；采样峰值7受1ms采样间隔限制，
不能当精确瞬时线程数。HOME尚无DSM事务（dir=0，LL/SC=0），其责任为0不能证明应用完成。

**确切失败**：`build/mysql_dsm/em1/gem51.log.gz` 解压第18387行起：

```text
build/ARM/mem/ruby/protocol/CHI/Cache_Transitions.cc:3053: panic: Invalid transition
system.cpu07.l2 time: 325290207 addr: 0x10002eb3280 event: SnpResp_I state: BUSY_INTR
Program aborted at tick 162645103500
```

PA减node1基址 `0x10000000000` 为 `0x2eb3280`，落在本地private区域而非DSM。
原始SLICC `CHI-cache-transitions.sm:1666-1675` 只有 `BUSY_BLKD` 的SnpResp_I接收组，
生成状态表default在 `Cache_Transitions.cc:3053` 报错。**没有盲目补transition**，
因为必须确认迟到snoop归属的TBE、hazard保存/恢复次序及实际应处理的状态。

最后线程样本tick162006069500：
* node1初始化线程cpu1/pid101在PC `0x3fff54a1fc`，syscall fsync，P3完成继续推进；
* node0 cpu1/pid101在PC `0x14a4c00`，addr2line为 `log_buffer_resize(log_t&, unsigned long)`，
  提交指令由20.7M增长到39.0M，说明该阶段有实际CPU工作；
* 故障瞬间guest PC未被当前panic记录，不能把上述采样PC当fault PC。

下一步最小诊断（独立P5构建、保持协议语义）：
1. 在CHI invalid-transition诊断中记录该L2的TBE状态/请求者/expected snoops、
   同line `0x10002eb3280` 的前后状态和rsp源；采集故障瞬间相关CPU PC。
2. 针对tick `160000000000–163000000000` 开启Ruby协议trace，或失败后单独
   `--evidence failed`复跑；不要重新默认展开整个加载prefix。
3. 用MySQL线程创建/本地L1↔L2 snoop小复现缩小。确认响应属于当前TBE还是保存hazard，
   再提出独立CHI配置/协议修复；在此之前不改P1/P2、不转classic。
4. 该故障闭合后续跑prepare→recover→oracle，当前无完整SQL/XA PASS。

### 7.4 资源和归档

容器 `docker inspect ... HostConfig.CpusetCpus` 为 **0-11**，全程未更改，
所有run记录 `cpu_affinity=[0..11]`。未切远端、未操作P6。
每60秒采集 `/proc/PID/stat` 和SIGUSR1 stats。末段60秒内gem5各55.76/59.65 CPU秒，
network/UBIO各约60秒；未见足以归因host争用的异常墙钟证据。RSS最终约4.12/5.16GiB。
CPU秒含进程线程总和，不是核心峰值计费或QPS。

归档时工作盘100%触发ENOSPC，发生在复制stats副本，**晚于CHI abort，不是其原因**。
仅删除本次collector未完成的221061120字节副本，原始stats/trace保留，改为gzip归档成功；
未删除其他任务文件。后续大复跑前需处理磁盘空间，当前不得假定存储可用。

证据包 `apps/mysql_dsm/evidence/evidence-default-20261110/`：summary/full/retry结果、
em1失败及PC/线程/resources、压缩stats、最小patch、build manifest；
完整trace保留 `build/mysql_dsm/{es0,es1,esr,em1}/` 并记录SHA。
构建/检查命令：

```sh
docker exec p5-se-20261109 python3 apps/mysql_dsm/build_chi_gem5.py
docker exec p5-se-20261109 python3 apps/mysql_dsm/check_evidence_modes.py
docker exec p5-se-20261109 python3 apps/mysql_dsm/chi_progress.py build/mysql_dsm/em1
docker exec p5-se-20261109 python3 apps/mysql_dsm/collect_evidence_default.py
```

结论：evidence默认展开问题已修复并验证；真正MySQL CHI运行推进后遇到新私有L2状态机故障，
未启动recover/8节点/正式O3 ROI/QPS，所有失败保留，无伪造PASS。

## 8. 私有L2限定窗口与GDB诊断（续跑完成）

### 8.1 中断检查、构建与复现

用户清理空间后核实 `/work` 可用26GiB、cpuset仍0–11，无活跃P5模拟进程。
`chi-debug-ndebug-build.log:1012` 明确是构建 `param_DirectedGenerator.o` 的ENOSPC，
未覆盖原日志，恢复记录为 `chi-debug-resume-build.log`。

原fast没有TRACING_ON且无transition调试符号。首先构建标准opt：
* `dm1` 提前在 `CHI-cache-actions.sm:4562 Callback_AtomicHit` 的
  `outerAtomicAddress(tbe.addr)==false` assert失败，未到目标窗口；
* 为保持原fast的assert语义，P5独立树 `src/SConscript:681` 的opt构建改成
  `-g, NDEBUG, TRACING_ON=1`，**没有修改任何CHI动作/状态表或O3源码**。
* 新诊断二进制SHA：`a507b3b9e02956fd96bfacde0c761d54d2c85cd8e1e376586816d65e9a835a57`。
* 这种构建保留原fast已有的NDEBUG，不表示提前assert问题已经修复；它单独保留为后续事项。

flags经 `--debug-help` 实测存在：`RubyCHIGeneric,RubyProtocol,ProtocolTrace,RubySlicc`；
`RubyCache`也存在，本轮未加入。debug窗口严格为 **162640000000–162650000000**，
启动到窗口前不输出全量Ruby debug；ORDER evidence仍summary。
debug单独输出 `nodeN/chi-window.gz`，非stdout大日志。

同seed、原ARM P5、相同48contexts、P3/CHI/network参数，命令：

```sh
docker exec -d p5-se-20261109 python3 apps/mysql_dsm/run_chi.py \
 --out build/mysql_dsm/dm2 --mode prepare --contexts 48 \
 --binary build/mysql_dsm/mysql_dsm.chi.arm \
 --gem5 build/mysql_dsm/se-work/gem5/build/ARM/gem5.opt \
 --timeout 18000 --observe --gdb-node 1 \
 --debug-flags RubyCHIGeneric,RubyProtocol,ProtocolTrace,RubySlicc \
 --debug-start 162640000000 --debug-end 162650000000
```

`dm2` **5514.044s wall**，完全相同line、state、event和tick **162645103500**复现。
GDB断点 `Cache_Transitions.cc:3053` 在panic执行前自动读取内存，无inferior函数调用/状态修改。
`gdb-snapshot.txt` 46671行包括两个TBE、directory、队头response、所有CPU架构PC。
GDB遇SIGABRT可exit0，launcher按panic仍判失败；`result.json passed=false`。
此前 `dp1` 带GDB/窗口的双节点传输验证PASS，仅验证调试设施，不计MySQL PASS。

### 8.2 断点快照（决定性证据）

目标 `system.cpu07.l2` 是Cache-27。PA `0x10002eb3280`，本地private。

| 字段 | 误选的保存demand TBE | 正确活动snoop TBE |
|---|---|---|
| 表 | `m_TBEs_ptr` | `m_snpTBEs_ptr` |
| reqType / txnId | CleanUnique /12 | SnpCleanInvalid /15 |
| requestor | Cache-25（cpu07.l1d） | Cache-1（node1 HNF） |
| state | BUSY_INTR | BUSY_BLKD |
| expected_req_resp | Comp_UC，totalExpected=1 | 0 |
| expected_snp_resp | **0** | **SnpResp_I，totalExpected=1，numReceived=0** |
| is_req_hazard | false | true |
| is_repl_hazard | false | false |
| 后续动作 | CheckUpgrade_FromCU、FinishCleanUnique | SendInvSnpResp、RestoreFromHazard |
| ubccDemandRedrive | true（被错误dispatch设置） | false |

引用 `gdb-snapshot.txt:37-356,1058-1384`。
真实directory快照 `:31962-32058`：state=BUSY_BLKD、sharer={Cache-25}、ownerExists=false；
demand复制的sharer同为25，dataValid=true、dataUnique=false、dataDirty=false。
这说明控制器实际活动snoop仍正确阻塞等待L1响应，**不是应把demand状态改为BUSY_BLKD**。

队头消息 `:35006-35097`：
* type=SnpResp_I，responder=Cache-25，destination={Cache-27}；
* addr=目标line，stale=false；
* m_time=162645099500，LastEnqueueTime=162645103500；
* usesTxnId=false、txnId=0、dbid=0，不能将response txnId0误配成demand事务0。
  此模型普通line消息按地址和响应类别匹配，TBE本地txnId12/15用于区分保存的两个操作。
* 当前snoop期望数1、已收0，收到的正是尚欠的L1响应；没有重复响应证据。

### 8.3 时间链与根因

限定窗口原始trace的line提取见 `node1-line-trace.txt`（927行）：
1. 162645045000：cpu06.l1d Store→SendCleanUnique，事务15，经cpu06.l2(Cache-26)到HNF。
2. 162645064500：HNF以8个sharer处理CU，随后SendSnpCleanInvalidNoReq。
3. 162645071500：cpu07.l1d也Store→SendCleanUnique，事务12；
   162645076500其L2 SC_RSC→BUSY_BLKD，准备向HNF升级。
4. 162645079000：同line HNF snoop在cpu07.l2 AllocSnoop；
   断点快照证实其后形成活动snoop BUSY_BLKD + 保存demand BUSY_INTR 的正常hazard。
5. L1返回SnpResp_I，162645103500进入L2 response口。

**错误dispatch位置**：源 `CHI-cache-ports.sm:90-102`，生成 `Cache_Wakeup.cc:138-147`：

```text
tbe = getCurrentActiveTBE(addr);  // 返回活动snoop TBE
if (tbe.is_snp_tbe && tbe.is_req_hazard && type != CompAck) {
    tbe = getHazardTBE(tbe);      // 对SnpResp_I也执行了！
    tbe.ubccDemandRedrive = true;
}
trigger(respToEvent(type,tbe), ..., tbe);
```

原注释意图为UBCC控制hazard转送迟到demand completion，但条件既未限制该控制hazard，
也未区分**下游demand响应**与**上游snoop响应**。普通private CleanUnique/SnpCleanInvalid hazard
被套用该条件，将L1的响应送进保存的demand。这是当前TBE选择错误，不是L1发错，也没有证据
表明HNF重复snoop或L2提前恢复hazard。
`CHI-cache-transitions.sm:981-986` 的普通hazard与`:1666-1675` BUSY_BLKD接收组本来匹配。

### 8.4 guest PC与trace完整性边界

GDB读到故障瞬间cpu07的**architectural commit PC** = `0x3fff4e63f0`，
cpu06/08也在此PC。libc base0x3fff466000，offset0x803f0，经addr2line为
`___pthread_cond_timedwait`。其他CPU的架构PC保存在 `gdb-key-snapshots.json`。
**这是panic时架构PC，不是声明它就是产生该cache请求的精确store PC**；
后者需要展开TBE seqReq携带PC或issue trace，本次快照只保存seqReq指针。

panic/进程终止使gem5内置gzip尾部未完成；原文件原样保存，不能称完整至panic的全量trace：
* node1解压可恢复719767行，其中目标line927行，最后有效trace约162645080000，
  末尾约23.5ns未刷出。**panic前最终TBE/消息由GDB完整快照补足**。
* node0因伙伴失败清理，解压65967行，属于截断日志。
* gzip字节SHA均完整记录；解压SHA明确标注为“可恢复原始prefix SHA”，不是补造尾部。

node1 gzip SHA：`057d4a4a6e51f5483f1df1ee818d5a1702d6f9772a73b63b3cbfcfaf4e27f46a`；
可恢复原始prefix SHA：`125b12054fe6f3de55d55efc9121d12bd6e5b58841b8210361097c107be0923c`。
`debug-manifest.json` 同时保存节点0/1的行数、两类SHA和truncated=true。

### 8.5 最小复现/修复方案（仅建议，未应用）

不应增加 `BUSY_INTR+SnpResp_I` transition：保存demand的expected_snp_resp=0，
这样会消费错误TBE，破坏响应守恒并掩盖当前dispatch问题。

最小复现候选：单节点CHI中两个core的L1均持有同line SC，各自通过私有L2同时发CleanUnique；
先让coreA的CU在HNF引发SnpCleanInvalid，再使coreB的CU等待Comp_UC时承接该snoop，
让B的L1 SnpResp_I进入L2。无需MySQL/DSM/跨节点即可检验此private hazard路由。

最小修复方向：**修response/data口的TBE归属选择，不修状态表**。
* SnpResp类必须留在期待该上游响应的活动snoop TBE；
* 仅确认为保存demand预期的downstream completion/data，才转送hazard demand；
* ubccDemandRedrive只能对真正冻结的UBCC pre-grant demand设置，不能污染普通private CU；
* 同时审查 `CHI-cache-ports.sm:125-131` 对所有data响应无类别判断的同类重定向，
  包括SnpRespData，避免只修本次无数据响应。

必须证明/回归的不变量：每个response只被一个对应expected-map消费；普通snoop先完成再
RestoreFromHazard；保存demand不消费snoop响应；真正UBCC迟到数据仍缓冲/重驱；
CompAck、RetryAck/PCrdGrant、数据分片和repl hazard保持既有归属。
建议先做上述小复现和现有hazard回归，再以同seed MySQL窗口验证。
本次**未修改任何transition、响应dispatch或CHI动作**，不声称修复或SQL/XA PASS。

### 8.6 交付和资源

证据：`build/mysql_dsm/dm2/`，归档 `apps/mysql_dsm/evidence/l2-debug-20261110/`；
GDB脚本 `l2_snapshot.py`，窗口提取 `extract_l2_debug.py`，关键PC提取 `summarize_l2.py`。
`manifest.json` 为归档逐文件SHA；包含原始截断debug.gz，未丢弃失败尾部或伪造gzip完成。
cpuset始终0–11，Docker-only，未远端、未commit、未改P1/P2/MySQL/O3。

## 9. 私有L2 response归属修复与两节点功能门状态（2026-11-11续做）

### 9.1 根因与最小修复

第8节诊断已证明：`system.cpu07.l2` 的活动 snoop TBE（SnpCleanInvalid, BUSY_BLKD）正期待
来自本地L1的 `SnpResp_I`，而 `CHI-cache-ports.sm:93-97` 将所有非CompAck响应无条件改投给
保存的 CleanUnique demand TBE（BUSY_INTR，expected_snp_resp=0），导致无权状态转换。
不是 L1 发错、不是 HNF 重复 snoop，也不是缺少 BUSY_INTR transition。

修复只改 response/data 的 TBE 选择（`apps/mysql_dsm/apply_l2_fix.py`，补丁
`apps/mysql_dsm/l2-hazard-dispatch.patch`）：
* `rspInPort`：仅当 `getHazardTBE(tbe).ubccDemandFrozen` 为真（UBCC invalidate-first
  控制hazard冻结demand）才转投 demand；普通 snoop hazard 保留在 snoop TBE。
* `datInPort`：同一条件，普通 snoop hazard 的 SnpRespData 不再误投保存 demand。
* 未修改任何transition/expected map/CHI状态表、O3 pipeline、P1/P2 harness、MySQL二进制。
* 不变量：response只能由期待它的TBE消费；普通snoop先完成再RestoreFromHazard；
  冻结demand不消费snoop响应；真正UBCC迟到数据仍缓冲/重驱。
* 残余审查项：UBCC控制hazard自己的Comp响应与冻结demand的response类型区分未改，
  需在后续控制hazard回归中验证；本次故障路径不涉及。

修复位于独立P5树 `build/mysql_dsm/se-work/gem5`，重新生成CHI协议并构建
`gem5.opt`（`-g, NDEBUG, TRACING_ON=1`，保留fast语义）。SHA256
`b886ca2f654bcb427ecf54ddfa00ab4b597609afec3d2bdf5dee8e493b2b4d54`。
共享 gem5 树及 Phase1/2 未改。

### 9.2 A/B 验证

| Run | 二进制 | 结果 |
|---|---|---|
| `dm2`（未修复，O3，debug窗口+GDB） | 修复前 | 在 tick **162645103500** 精确 panic；GDB TBE快照见第8节 |
| `fix1`（已修复，O3，48 contexts） | 修复后 | 越过故障 tick，到 302ms 模拟时间仍无 panic，MySQL InnoDB/线程继续 |
| `tt4`（已修复，TimingSimpleCPU，24 contexts，150ns sync） | 修复后 | 越过故障 tick，到 458ms，889次P3完成/33 fsync，15线程，无 panic |
| `fp0/sp1/sp3/sp4/spc` 双节点传输 probe | 修复后 | 全部PASS；请求/响应身份、LL/SC(4/4)、QUEUE/NODE/ORDER/HOME/UBCC责任全零 |
| `tp1` 双节点 timing probe | 修复后 | PASS，同上 |

`fix1` 与 `tt4` 是人工停止（超时/资源预算），不是协议失败；它们没有SQL/XA完成，
不计PASS。`dm2` 是未修复对照，保留完整TBE/hazard快照。

### 9.3 完整两节点MySQL功能门：未完成，墙钟阻塞

修复后重跑了两节点完整 CHI MySQL prepare 多次：
* `fix1`：O3/48 contexts，11,134s 时 tick 302ms，cpu1 122M insts，P3 1,919、fsync 57；
  未到 ready，人工停止（预计按该速率需 >8h/阶段）。
* `tt4`：TimingSimpleCPU/24 contexts/150ns sync/128KB L1/2MB L2/4MB L3，
  1,936s 时 tick 458ms，cpu1 43.3M insts，P3 889、fsync 33，仍在字典初始化；
  无panic、无卡死证据，人工停止以遵守“不与P6抢核”。

经典单节点 Atomic 基线显示 prepare 主线程 cpu1 共约 **490M** 指令；CHI 两节点实测
Timing 速率约 **22–24k inst/s**（O3 约11k/s）。按此推算单阶段主要CPU工作约需5–6h，
prepare→recover两阶段约10–12h，超出本会话墙钟与共享核预算。此瓶颈是 gem5
CHI/PDES 功能模拟的每指令成本，不是协议卡死：ORDER/HOME/UBCC责任持续清零、
P3设备/线程/指令持续推进、无panic。

尝试过的加速与边界（仅配置，不改协议）：
* `EP_SYNC_INTERVAL_PS/EP_LINK_LATENCY_PS`: 2.5ns→50/100/150ns均使probe PASS且提升吞吐；
  **200ns 在退出责任排空时 pending=3 不归零**（900s墙钟），因此未采用。
* L1/L2/L3 128KB/2MB/4MB：吞吐仅小幅提升（约7%）；未改变结论。
* AtomicSimpleCPU + Ruby 被 gem5 明确拒绝（`RubyPort.cc:372: Ruby supports atomic
  accesses only in noncaching mode`），不能作为CHI功能捷径；已回退该选项。
* 未切换远端；需要用户批准后才可在大预算主机上跑完整两阶段。

### 9.4 下一步（需决策）

1. 批准在本机或远端以 **≥12h 专属墙钟** 跑 `tt4` 配置的 prepare→recover；这是当前
   唯一能在不改协议的前提下完成SQL/XA功能门的路线。
2. 或先做 CHI/PDES 每指令成本专项（如自定义更粗粒度但可证明安全的同步、或减少
   Ruby事件），属共享框架改动，需单独评审；不得用 classic/Atomic 代替。
3. 修复已在 L2 层闭环；下一步还应补一个不依赖MySQL长启动的私有hazard小复现
   （双核同line并发CleanUnique），把 response 归属不变量纳入回归。

证据：`apps/mysql_dsm/evidence/l2-fix-20261111/`（修复补丁、构建SHA、A/B结果、
probe、`fix1`/`tt4` 进度与摘要、完整trace SHA），`build/mysql_dsm/{dm2,fix1,tt4}/`。
未commit，未改Phase1/2/MySQL/O3。cpuset始终0–11。

## 10. O3完整prepare→recover持续运行（不设墙钟验收门禁）

用户直接启动 `build/mysql_dsm/o3full1`（launcher5650、gem5 5669/5671），本会话只监控，
没有重复启动prepare。O3/48 contexts、2.5ns Port同步、2GiB段及原P5缓存容量；
gem5 SHA仍 `b886ca2f654bcb427ecf54ddfa00ab4b597609afec3d2bdf5dee8e493b2b4d54`。
`--timeout 2592000` 只是30天安全checkpoint；没有12/24/32小时PASS/FAIL门限。

### prepare功能完成与运行器宿主退出竞态

两节点均ready：node0 guest0.707709s，node1 guest0.726729s。
同一功能起点guest ns `1000000000772374410`，各节点按该点进入窗口。
每节点2lane×5正常事务完成、admission reject=0，正常总16 commit/4abort；
origin0另留下XID `p5_51001_0_0_900000000`，两分片各一个prepared branch。
全部新事务（含prepared fixture）共168数据SQL。

| 指标 | node0 | node1 |
|---|---:|---:|
| P3完成 | 5278 | 5248 |
| fsync | 769 | 764 |
| 最终cpu1指令 | 469514616 | 474619757 |
| guest正常退出tick | 1664228739500 | 1683377449000 |
| 最终协议tick（观察窗后） | 1664428739500 | 1683577449000 |
| NODE pending | 0 | 0 |
| panic/fatal | 无 | 无 |

两端 `Shutdown complete`，`P5-CHI EXIT ... code 0`、`DRAIN pending=0`、
`OBSERVATION`、EP/NODE终态、UBCC/HOME零责任、队列head==tail均保留在完整日志。
总运行器wall **48277.475s（13.410小时）**，未因墙钟人工停止。

旧 `run_chi.py` 在等待guest循环中使用 `any(ubio.poll() is not None)` 作为失败条件。
节点退出callback发送TERMINATE后，UBIO可能正常返回0，而宿主gem5尚在Python/清理退出；
因此运行器在node1已经打印所有完成证据后将其kill，记录gem51=-9。
原 `result.json passed=false`、gem50=0、gem51=-9、两UBIO=0保持不变。
这不是一个完整clean-host-exit PASS，也不是协议panic；不可静默改成rc0。

独立 `admit_prepare.py` 校验：日志gzip完整、guest exit0、两端正常关库、零协议债务、
20个正常事务的checksum账本/结束事件/8SQL、21个分片prepare每节点、prepared XID一致；
绑定原result、完整trace、事务文件和所有datadir文件SHA。
输出 `prepare-admission.json`：`stage_passed=true, recovery_admissible=true` 仅表示
guest prepare/持久状态可用于恢复实验，附 `raw_launcher_passed=false, clean_host_exit=false`。
它不是改写原始FAIL或声称宿主正常退出。

修正运行器只将UBIO非0退出作为失败，正常0退出继续等待其guest宿主退出；
安全时间上界改为写incomplete checkpoint并继续观察，不因wall自动判FAIL。
无协议/transition/O3变更。

### recover启动

首次 `o3full1r` 仅运行0.17s，在审计JSON元组/列表比较中误判不相等，未启动guest。
修正JSON规范化后，失败目录完整保留为 `o3full1r.preflight-failed`，重新使用计划路径。
真正recover命令：

```sh
docker exec -d p5-se-20261109 python3 apps/mysql_dsm/run_chi.py \
 --out build/mysql_dsm/o3full1r --mode recover --prior build/mysql_dsm/o3full1 \
 --prior-admission build/mysql_dsm/o3full1/prepare-admission.json \
 --contexts 48 --cpu o3 --binary build/mysql_dsm/mysql_dsm.chi.arm \
 --gem5 build/mysql_dsm/se-work/gem5/build/ARM/gem5.opt --timeout 2592000 --observe
```

gem5 PID6160/6162，UBIO6144/6150，网络6142。cpuset0–11不变，未切远端。
recover已正常结束，下列结论由真实结果与独立复核给出，不根据预计wall或tick推断。

### O3 recover最终结果与独立oracle

`o3full1r/result.json`：`passed=true, stage_passed=true, mysql_architecture_passed=true`；
两gem5和两UBIO退出均0；networksim在节点/UBIO关闭后按记录PID结束（-9，属于服务清理）。
wall **42399.580s（11.778小时）**；prepare+recover执行wall合计
**90677.054s（25.188小时）**，不含中间审计及等待，不作ROI/QPS。

| recover指标 | node0 | node1 |
|---|---:|---:|
| 最终sim tick | 1636816476000 | 1629747614000 |
| guest退出tick（观察窗前） | 1636616476000 | 1629547614000 |
| P3 device完成 | 4475 | 4436 |
| fsync | 253 | 234 |
| cpu1最终累计指令 | 475126528 | 477115701 |
| 采样活线程峰值 | 34 | 34 |
| ready / Shutdown complete | 是 /是 | 是 /是 |
| panic/fatal /意外syscall deny | 无 /无 | 无 /无 |
| LL commits /SC成功 | 2277 /2271 | 1581 /1578 |
| 最终NODE pending | 0 | 0 |

prepare采样活线程峰值各36。两个阶段全量access列表记录数均0，默认摘要策略持续生效。
P3计数为每节点整个阶段的总数（包含mysqld、journal、guest证据文件），不能把它等同
单事务持久化次数。这里只验证UBCC profile，HA-VI/8节点不在此次通过范围。

事务与恢复证据：
* prior两端各1个XID跨模拟器/服务器重启保留，recover mysqld明确记录
  `Found 1 prepared XA transactions`；`xa-before-restart.tsv` 与 `xa-after-restart.tsv` 逐字节一致。
* 无决定fixture900000000按presumed abort回滚；另覆盖持久C未发送、部分commit、持久A未发送。
* partial fixture900000002的 `run0/n0/xa-cut2.tsv` 为空、`run1/n1/xa-cut2.tsv` 保留1个prepared，
  随后按持久C完成提交，收据验证已完成分支不会重复数据SQL。
* 最终 **24逻辑事务＝18commit＋6abort；96读＋96写＝192数据SQL**，每新事务8条数据SQL。
  XA控制/receipt/tombstone/恢复查询仍额外真实执行。
* 每节点48读48写、18个commit receipts、6个abort tombstones，最终16行balance/version
  与独立oracle精确一致、余额16000守恒。每节点双lane事务和SQL fragment均有重叠。
* 最终双方 `xa-final.tsv` 为空；重复prepare与aborted XID迟到prepare均无数据重放。
* recover请求/响应ring累计消息数：node0 lane0分别13/25、node1 lane0分别12/0；其余lane1为0，
  **每个ring自身head==tail**。这些是每ring累计量，不要求不同ring相等。
* 最终所有NODE/ORDER/EP/HOME/UBCC责任字段为0，设备最后完成记录outstanding=0，
  两端完整gzip日志无panic/fatal且正常封口。

独立复核：`verify_chi.py ... --negative` 从guest捕获的SQL结果重新构造参考状态，
不依赖launcher的PASS字符串，原始返回读值/账本/数据SQL数也逐项检查。
错误balance、缺失receipt、缺失abort tombstone、遗留prepared XA四类变异均被拒绝。
结果 `o3full1r/independent-verification.json`；原oracle结果 `oracle/verification.json`。

### 判定范围

* **通过**：真实ARM MySQL、每节点独立CHI/EP/UBIO/P3设备、O3/48、原2.5ns同步下的
  跨节点SQL/XA、正常MySQL重启后的in-doubt恢复、精确oracle与协议闭合。
* **原始prepare严格宿主退出门禁未通过**：gem51被旧launcher误杀的-9仍保留，
  不将独立审计冒充原始进程exit0；恢复prior准入明确携带这一限定。
* 本轮用户要求只监控原prepare，因此未为制造clean result重跑prepare；
  若后续签收要求两阶段原始宿主均自然exit0，需要使用已修复launcher重新跑一对新目录。
* 既有classic/Timing小试结果不作为此O3结果替代；未因12/24/32h门限停止。
  未执行8节点、HA-VI、正式O3 ROI/QPS，未改协议/transition/CPU pipeline或MySQL二进制。

新增完整收据：`apps/mysql_dsm/evidence/o3full1/campaign.json`、`manifest.json`；
包含原始prepare FAIL、独立admission、recover PASS、preflight失败、SQL/XA/账本、
协议终态及完整原日志路径/字节数/SHA。README已更新，禁止只摘PASS省略prepare限定。

独立复现核验命令（均Docker-only）：

```sh
docker exec p5-se-20261109 python3 apps/mysql_dsm/audit_o3full.py build/mysql_dsm/o3full1r
docker exec p5-se-20261109 python3 apps/mysql_dsm/verify_chi.py build/mysql_dsm/o3full1r --negative
docker exec p5-se-20261109 python3 apps/mysql_dsm/collect_o3full.py
```

### 证据存储

prepare每分钟SIGUSR1累计stats原始约13.85GiB；仅在原运行器已关闭后使用
`compress_closed_stats.py` 无损压缩，解压SHA一致才删除冗余未压缩文件。
`stats-archive.json` 记录原字节数/SHA及压缩路径，最终关键统计另存
`final-stats-summary.json`。其余原始result/事务/日志/datadir不变。
后续进度读取最多64MiB stats尾部，避免多GiB读入内存干扰运行。
recover关闭后也按同样步骤将约12.13GiB stats无损压缩为约1.19GiB并逐字节SHA校验，
`o3full1r/stats-archive.json` 保留校验收据。压缩不改变任何result/事务/协议判定。
