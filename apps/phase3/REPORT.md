# P3：1MiB pwrite EFAULT 根因、最小复现、安全修复与单轮复验

日期：2026-11-04；repo `/mnt/data2/cgc/cc-ep`。本报告替代此前逐轮 ENOSYS 报告。
所有构建、测试、模拟在 `ubcc-dev:ubuntu20.04` 内；不 commit/push，
不修改或运行 Phase 1/2 harness。无 AIO/crash；不模拟 page cache/ext4/块层/
DMA/中断/Linux 调度器保真。

## 停止交接：ppoll修复保留，后续等待用户指令（2026-11-05）

用户明确停止MySQL chain；收到停止指令后未启动任何新仿真、未重跑、未commit/push。
核对时所有P3容器均已退出，未发现运行中的P3 chain；后续O3 CPU/perf profiling
由用户另行指定，本次不实施。

### 保留的ppoll修改与证据

`apps/phase3/Poll.hh`增加P3_POLL_VERBOSE参数日志，记录fds/nfds/events/
timeout/sigmask/sigsetsize及revents；兴趣位仅取POLLIN/POLLOUT/POLLPRI，
events其它位不再被EINVAL拒绝，host poll的ERR/HUP/NVAL照常回填。
保留P3_POLL_LEGACY_EVENTS=1作为诊断对照（非默认）。无新增syscall。

真实认证调用：events=**0x3(POLLIN|POLLPRI)**、nfds=1、timeout10秒、
sigmask非NULL（0x84a07）、sigsetsize8。
`timeout-campaign/ppoll-legacy-observe/mysql-server.log:19529–19532`证明旧校验
拒绝events；`ppoll-fixed-sql-retry/mysql-server.log:19132–19138`证明修复后
同参数返回revents1，收到188B认证数据并返回11B成功包。
`ppoll-results.json`与`ppoll-probe.log`保留独立回归PASS：0x2019掩码、
timeout空/非空、sigmask空/8字节、唤醒/超时、NVAL/HUP及非法timeout。

### 已执行到哪（不是SQL全通过）

原init PASS记录不变：`timeout-campaign/timeout7200-redo64M-cores64/result.json`，
rc0、wall5172.052s、sim5.132437s、device16209、fsync7448、fdatasync11。
本轮均复用该datadir，未重跑init。

1. `ppoll-fixed-sql/`：用户要求的外部Docker SIGKILL，exit137、OOMKilled=false。
   保留`interruption.json`、`mysql-server-interrupted.log`及error log；该次尚未
   启动client，不作为功能失败/通过证据，也不称为本次模型crash测试。
2. `ppoll-fixed-sql-retry/`：认证已通过；client等待server就绪消耗大量独立
   模拟时间，随后到120秒模拟限制退出；SQL全套未验证。server device2882/
   fsync163；client64/0。日志证明已产生数据库p3，不能把datadir当全新SQL环境。
3. `ppoll-fixed-ready-sql/`：在本条停止消息前已经结束（rc1），等待server明确
   ready后启动client；client返回真实SQL错误 **ERROR1007: database p3 exists**，
   未产生SELECT结果，不能报告CREATE/INSERT/SELECT/UPDATE/SHUTDOWN全套通过。
   证据`result.json:22–53`；server device2992/fsync199、client64/fsync0。
   所有这些记录保留，不在停止后清理/重新初始化/改SQL重跑。

### frozen/SHA状态

当前包含ppoll修复的gem5 ELF SHA256：
`1e875131c25809d954db6a930507d6c0eb11cf5811125bc2d109d910b2bf83e0`。
旧`configs/phase3/frozen.json`仍记录修复前SHA
`5308e4ff831009a8919c061f3ab7d062ffd24580b68076141bf19e1aacbb731b`，
以及修复前Poll.hh/runner/validate指纹，**需要后续重新验证后更新freeze**。
本次只保留该历史freeze，不为完成收尾而启动验证/仿真或假称当前已冻结。
`transparent-evidence/ppoll-stop-handoff.json`记录当前候选与freeze未同步状态。
PMULL方案A、EFAULT十项回归源码/证据和init PASS均保留。

停止时最终状态：ppoll根因和最小修复已证实、认证路径通过；SQL全套未验收，
datadir已有p3，后续需由用户决定O3/perf方案与SQL验证状态处理。

## 最新：init墙钟/redo单变量试验（2026-11-05）

**init 已通过，当前剩余阻塞转为 AF_UNIX client认证阶段的现有ppoll EINVAL。**
PMULL no-advertise和safe fault-in均保留，gem5 ELF未改变；没有扩syscall或
修改socket实现。下文第0章1800秒超时是历史结果，本节及timeout-campaign-summary
为本轮最新事实。

### T1. 每次参数与结果

公共参数完全保持：native_aio=0、flush_method=fsync、skip-networking、
buffer_pool32M、log_buffer1M、read/write IO threads各1、cores64、模拟上限
120秒、同mysqld/rootfs和phase3-no-pmull release。每次使用干净专用datadir。

| 试验 | 唯一应用/门限变化 | 墙钟s | 模拟退出时间s | device | fsync | fdatasync | 结果 |
|---|---|---:|---:|---:|---:|---:|---|
| 原基线 | wall1800、redo8M | 1800门限 | 未完成；末设备1.449146 | 7519 | 3042 | 1 | 墙钟TIMEOUT（历史） |
| 初次7200尝试 | wall1800→7200，其余不变 | 最后有效采样2291.705 | 最后采样2.078565 | 7543 | 3042 | 4 | 采样半行触发KeyError peak，runner中止；**不当作timeout对照** |
| 7200有效轮 | 相同参数，修正只读采样错误 | **3158.784** | **120.0** | **9649** | **3987** | **11** | rc1，simulate() limit reached，**不是墙钟TIMEOUT** |
| redo64M轮 | 相比7200有效轮仅redo8M→64M | **5172.052** | **5.1324371515** | **16209** | **7448** | **11** | **init rc0 PASS** |

初次runner在文件stdout尚未写完时读取peak字段失败；已修复为只消费完整数字
completion记录，并且采样异常仅写errors.jsonl，不终止仿真。Python语法检查
前一次启动未进入guest，不计为数据库试验。每个实际guest尝试的证据均保留。
未更改C++或guest参数来修复采样，随后同参数重做。

8M有效轮延长墙钟后创建root账户，证明1800秒不足；但最后设备完成2.8909069585
秒后事件队列推进到120秒限制，不能将终点tick跳跃宣传为吞吐/协议进展。
鉴于应用未完成且日志明确8MiB redo耗尽，按单变量顺序只试64M，而没有同时
改log buffer/cores或模拟门限。64M init通过后直接进入server/client，
**128M、log-buffer16M、cores8/16均未执行**。

### T2. 周期观测、LSN和queue证据

`scripts/phase3_mysql_progress.py`每120秒请求stock gem5 SIGUSR1 stats dump，
记录simTick/simInsts、墙钟比、完整设备完成、fsync/fdatasync、末queue、
新告警、redo文件首4KiB SHA。LSN只取MySQL实际告警，不伪造未观测的当前LSN。
原始JSONL还保存每个redo文件size/mtime/header hash，不能用tick增长单独判进度。

| 轮次/墙钟s | 模拟s | device/fsync/fdatasync | checkpointer/redo观察 |
|---|---:|---|---|
| 8M/1324.063 | 1.449146 | 7519/3042/1 | 首次告警LSN2399391；queue0、peak5 |
| 8M/1928.473 | 1.861043 | 7519/3042/1 | redo header不变、无新告警 |
| 8M/2049.536 | 2.001072 | 7543/3042/4 | 有其他IO恢复，不能判完全死锁 |
| 8M/2655.743 | 2.488644 | 7714/3081/9 | root创建，redo header再变化 |
| 8M/3141.824 | 2.805732 | 9029/3677/11 | 新告警writer等新redo文件：used=capacity=8388608B |
| 8M/3158.784 | 120.0（limit） | 9649/3987/11 | 末设备2.890907秒，queue0，peak5 |
| 64M/1324.042 | 1.327739 | 5645/2317/1 | 无redo/checkpointer告警，queue0、peak4 |
| 64M/2655.608 | 2.386289 | 5766/2325/9 | root已创建，无redo告警 |
| 64M/3628.666 | 3.068218 | 7426/3129/11 | redo header变化，真实IO推进 |
| 64M/5095.896 | 4.899275 | 13330/6047/11 | 新增3558完成，redo header变化 |
| 64M/5172.052 | 5.132437 | 16209/7448/11 | 正常退出，末设备5.128676秒，queue0 |

64M轮未打印checkpoint LSN，不能将“无告警”写为测得LSN数值，但正常退出、
文件内容/header变化及完成数量支持初始化完成。8M的LSN2399391仅是最后一次
告警观察，不表示整个运行中checkpoint值绝不变化。

模拟/墙钟：64M init最终 **0.00099234 simulated seconds / wall second**；
gem5自报hostSeconds5163.37（不含完整进程编排），runner墙钟5172.052。
8M终点120秒含大段空事件跳时，比例0.037989不能当应用性能；推进期一般约
0.0008–0.001 sim秒/墙秒。host-backed双gem5 socket同样只用于功能，不作QPS。

### T3. server/client结果与最终阻塞

| 阶段 | wall（gem5 hostSeconds） | 模拟s | device/fsync/fdatasync | 结果 |
|---|---:|---:|---|---|
| init64M | 5163.37（runner5172.052） | 5.132437 | 16209/7448/11 | PASS rc0 |
| server64M | 784.92 | 120.0 limit | 2174/87/0 | ready for connections，但未SHUTDOWN成功，rc1 |
| client | 38.65 | 108.987702 | 64/0/0 | FAIL rc1，认证时断连 |

两实际gem5实例经同一host-backed AF_UNIX路径连接。client没有SQL输出；
CREATE/INSERT/SELECT/UPDATE/SHUTDOWN **均未证明执行**。不是init-file。
server确切证据（相对`timeout-campaign/timeout7200-redo64M-cores64/`）：

* `mysql-server-error.log:8`：ready for connections，socket /tmp/p3.sock，port0。
* `mysql-server.log:27478`：accept成功；`:27491`发送78B handshake。
* `:27493`：recvfrom=-11(EAGAIN)，随后`:27494`：**ppoll=-22(EINVAL)**，
  guest PC **0x3fff547378**，tick611955237000。
* `:27495`发送55B错误包，`:27497` shutdown连接；最后`:30161`为120秒
  模拟限制退出，非unknown instruction。
* `mysql-client.log:175–179`：接收78B、发送188B认证、接收55B错误；
  client guest.err报告`ERROR 2013 ... reading authorization packet, system error95`。
  error95也可能保留先前TCP_NODELAY EOPNOTSUPP，不能仅据该errno认定TCP错误；
  server的ppoll EINVAL是更直接的断连证据。

静态候选：`apps/phase3/Poll.hh:19`只允许POLLIN/POLLOUT，`:26`亦会拒绝
不合法timespec；本轮没打印events/timespec，故**不猜定是哪条校验**。下一步
应对已有ppoll做参数诊断/最小复现，非扩syscall。按本次范围没有修改它，
没有再次server/client重试。

全部阶段无unknown instruction，无manifest外ENOSYS；439探测按预期fallback。
整体`passed=false`、SQL FAIL，不能将init PASS冒称数据库功能全通过。

### T4. 交付、冻结与复现

* runner：`phase3_mysql_chain.py`增加timeout/redo/log-buffer/cores/run-tag参数，
  自动保存独立轮次证据；`phase3_mysql_progress.py`提供周期采样和异常隔离。
* 汇总：`phase3_mysql_campaign_summary.py`只后处理，生成
  **`apps/phase3/transparent-evidence/timeout-campaign-summary.json`**。
* 每轮完整日志和JSONL：`transparent-evidence/timeout-campaign/<tag>/`。
* frozen加入实测init profile：wall7200、redo64M、log-buffer1M、cores64、
  init_passed=true、full_sql_chain_passed=false；manifest仅注释该profile，
  syscall四类集合没有新增。PMULL no-advertise与EFAULT回归不回退。
* gem5 ELF不变，SHA仍为
  `5308e4ff831009a8919c061f3ab7d062ffd24580b68076141bf19e1aacbb731b`，
  更新的是runner/配置/manifest/frozen指纹，不伪造新ELF。

Docker内实际实验命令（后者只变redo）：
```sh
python3 scripts/phase3_mysql_chain.py --init-timeout 7200 --run-tag timeout7200-redo8M-cores64-robust
python3 scripts/phase3_mysql_chain.py --init-timeout 7200 --redo-capacity 64M --run-tag timeout7200-redo64M-cores64
```

## 0. PMULL方案A（本轮最新，覆盖下文历史PMULL阻塞结论）

本轮只修改P3 Python配置，不改ISA/全局ArmDefaultSERelease/MySQL/glibc。
`configs/phase3/transparent_se.py`定义`Phase3SERelease(ArmDefaultSERelease)`，
从默认extensions仅删除FEAT_PMULL，在createThreads后给每个CPU ISA的
**`release_se`**赋值；MMU的release_se本来代理Parent.isa[0].release_se。
`--disable-device`及probe-only `--default-se-release`保留原默认配置。

源证据链：`ArmISA.py:53–86,101–103`定义默认release和参数；
`regs/misc.cc:5745–5753`据FEAT_PMULL/AES产生ID_AA64ISAR0.aes=2/1；
`process.cc:230–237`据aes>=2生成HWCAP PMULL。`neon64.isa:2227–2238`
仅实现8bit PMULL，故移除错误广告而非实现新指令。

### 0.1 实测feature观测

同一普通ARM probe `getauxval(AT_HWCAP)`：

| 配置 | AT_HWCAP | bit4 PMULL | AES/SHA1/SHA2/CRC32 | 实际ISA ID aes字段 |
|---|---|---:|---|---:|
| 未修改默认release | 0xccd0f7fb | 1 | 全为1 | 2 |
| P3 Phase3SERelease | 0xccd0f7eb | **0** | 全为1 | **1** |

两HWCAP恰差0x10，extensions集合恰差FEAT_PMULL。guest的MRS
ID_AA64ISAR0_EL1在此gem5被报unimplemented 'mrs'，因此未改ISA支持它；
ID字段从**probe-only启动checkpoint实际miscRegs**读取，并与guest HWCAP互证。
该checkpoint仅用于寄存器观测，无恢复/崩溃注入实验。
原始：`transparent-evidence/hwcap-results.json`、hwcap-default/no-pmull.log。
命令：Docker中`python3 scripts/phase3_hwcap_probe.py`。

### 0.2 指纹与保持项

这是配置变化，gem5 ELF**没有重编译或修改**，SHA保持
`5308e4ff831009a8919c061f3ab7d062ffd24580b68076141bf19e1aacbb731b`。
新配置/guest probe/验证脚本/manifest说明的源码SHA和release清单已更新到
`configs/phase3/frozen.json`；不伪造“新ELF SHA”。
原有EFAULT十项对照回归与存储/并发/AF_UNIX/兼容性回归均通过；
新HWCAP与ID gate已接入默认验证。无新增syscall。

### 0.3 本轮唯一一次MySQL链路：PMULL崩溃消失，整体未通过

使用同一mysqld/rootfs与原argv（native AIO off、flush=fsync、skip-networking、
redo capacity8MiB），仅P3 release变化。实际结果：

| 阶段 | 结果 | device completions | fsync | fdatasync |
|---|---|---:|---:|---:|
| init | **TIMEOUT，1800秒墙钟门限** | **7519** | **3042** | **1** |
| server | NOT RUN，init未成功退出 | — | — | — |
| client SQL | NOT RUN，无SQL结果 | — | — | — |

无unknown instruction、panic、fatal；无非预期syscall拒绝。faccessat2三次
探测+fallback仍记为预期。`mysql-init.log:14`记录实际release无FEAT_PMULL，
并保留AES/SHA/CRC；本轮没有再次执行PMULL的崩溃证据，也没有其它crypto
unknown instruction。PMULL错误feature广告已修正并越过原失败点，**但不能
把MySQL完整链路或SQL验收标为通过**。

`mysql-init-error.log:3`在模拟0.461103秒记录InnoDB initialization has ended；
`:4`在1.345644秒警告redo space无法预留，因为log_checkpointer消费者滞后
于LSN **2399391**，建议增加innodb_redo_log_capacity。
最后完整设备事件为id7519 pread64=16384B，tick **1,449,146,137,290ps**，
该事件outstanding=0，峰值5。之后在1800秒host超时前未有新的设备完成。
本轮不以tick增长判定协议进度，也不据该警告断言最终根因；只记录
redo/checkpointer滞后与超时。未扩大syscall、改redo参数或第二次重试。

小证据：`transparent-evidence/pmull-scheme-a.json`（feature、链路和末尾事件）、
`mysql-chain.json`、`mysql-release.json`、`mysql-init.log`、
`mysql-init-error.log`、`hwcap-results.json`。
执行：Docker内一次`python3 scripts/phase3_mysql_chain.py`；部件与EFAULT/
HWCAP回归`bash scripts/run_phase3.sh --freeze`通过。

### 0.4 本轮改动清单

* `configs/phase3/transparent_se.py:13–16,68–80`：P3自定义release与每ISA赋值，
  release.json记录；probe-only默认对照/ID checkpoint开关。
* `apps/phase3/hwcap_probe.c`、`scripts/phase3_hwcap_probe.py`：guest HWCAP与
  实际ISA ID对照，默认2/P3为1。
* `scripts/phase3_validate.py`：加入feature gate及冻结release，保留10项buffer回归。
* `configs/phase3/syscall_manifest.json`：仅增加release策略说明，四类syscall
  集合不扩。
* `configs/phase3/frozen.json`、README、本报告及上述小证据更新。

下文第1章及后续PMULL abort=205次设备操作是**上一轮历史根因/修复证据**，
本轮最新结论以上述第0章和mysql-chain.json为准；EFAULT回归仍保留通过。

## 1. 本轮结论

**EFAULT根因已证明并修复，不再是惰性映射假设。** 同一程序、同一1MiB长度，
只在尚无PTE的页失败；合法VMA经fixupFault后恢复；真实MySQL原1MiB写已经
成功完成。修复后唯一一轮链路继续到更后面，被gem5未知指令
`0x0ee0e060`（静态反汇编为PMULL）中止；init FAIL，server/client NOT RUN。

本轮新增 `GuestBuffer.hh`、`buffer_probe.c`、`phase3_buffer_diagnose.py`、
`phase3_mysql_buffer_observe.py`；`MemState::inspectRegion`只读暴露VMA类型，
不改其fault逻辑。未扩syscall清单；manifest只增加buffer语义说明。

### 1.1 确切根因证据

关闭fault-in的**init-only诊断**（不是server/client链路重跑）：
`transparent-evidence/mysql-buffer-observe.log:915–916`：

```text
name=pwrite64 fd=3 offset=0 size=1048576 va=0x3ff848c000
pc=0x3fff541370 tryReadBlob=0 repair=0
page=0x3ff848c000 region=[0x3ff8000000,0x3ffc000000)
pte_before=0 reserved=1 name=anon file_backed=0 stack=0
fixup_attempt=0 pte_after=0 retry=0
```

这排除“VA本身无效”：MemState有覆盖整个缓冲的匿名VMA，但page table未实例化。
`gem5/src/mem/se_translating_port_proxy.cc:55–70`的fixupRange只有
`mode==BaseMMU::Write`才分配/修复；tryReadBlob是**从guest读**（虽是pwrite
系统调用），Read模式返回false。原`PersistentDevice.hh:232`直接把false转EFAULT。
不是把guest VA当host指针：原代码明确通过SE proxy拷贝到posix_memalign的host
buffer，随后host pwrite使用host buffer。失败发生在host pwrite/设备提交之前。

### 1.2 最小复现与分界

命令（标准Docker中运行）：

```sh
python3 scripts/phase3_buffer_diagnose.py
```

脚本编译普通Linux ARM `buffer_probe.c`，同一binary在P3_IO_FAULT_IN=0/1运行：

| buffer 1MiB | 关闭修复 | 开启修复 | 证据 |
|---|---|---|---|
| 匿名mmap，仅touch第一页 | EFAULT；第二页0x3ffff01000无PTE | 1048576B，checksum PASS | buffer-first-fix0/1.log |
| 匿名mmap，全部touch | 1048576B，checksum PASS | 同左 | buffer-all-fix0/1.log |
| malloc，mallopt强制heap，只touch首字节 | EFAULT；heap中后续页无PTE | 1048576B，checksum PASS | buffer-heap-fix0/1.log |
| 只读文件mmap，未touch | EFAULT；file_backed=1 | 1048576B，实际文件pattern checksum PASS | buffer-file-fix0/1.log |
| mmap后munmap，真正非法VA负控 | EFAULT | **仍EFAULT**，未allocate | buffer-invalid-fix0/1.log |

全部10项预期通过，机器可读`buffer-results.json`。同样的1MiB全touch成功，
已排除1MiB限制/跨页长度限制。文件映射pattern与匿名零页不同，checksum证明
file-backed恢复未用盲目零分配替代内容。

QEMU原trace无需补跑，已足够证明来源：`trace.log:1121`匿名mmap
1085440B返回`0x4062c83000`；`:1122` pwrite(fd3, **276535214080 =
0x4062c88000**,1048576,offset0)成功，buffer位于VMA内偏移20480。
见`qemu-buffer-source.json`。gem5地址因不同布局不同，语义/长度/来源一致。

### 1.3 修复diff与安全性

* `apps/phase3/PersistentDevice.hh:233`：写缓冲复制调用readGuestBuffer。
* `apps/phase3/GuestBuffer.hh:17–61`：先原tryReadBlob；失败按page定位。
* `gem5/src/sim/mem_state.hh:254–270`：inspectRegion返回VMA范围/name/hasHostBuf，
  只读查询，区分“保留映射”与“已分配PTE”。
* 仅在合法VMA/当前stack且无PTE时调用`Process::fixupFault`；
  `MemState::fixupFault :393–416`内部allocate并在file-backed路径fillMemPages。
* 仅fixup失败且明确匿名/heap VMA才允许allocate fallback；文件映射绝不走
  fallback。此次测试及MySQL实际日志中fallback均为0，stock fixup全部成功。
* 非法地址没有合法VMA，不尝试fault/allocate，保留EFAULT。
* P3_IO_VERBOSE=1打印完整name/fd/offset/size/VA/PC，失败页打印VMA/PTE/
  fixup和allocate结果；P3_IO_FAULT_IN=0仅作对照，默认开启修复。

### 1.4 修复后的唯一一轮完整链路结果

```text
gem5 SHA256=5308e4ff831009a8919c061f3ab7d062ffd24580b68076141bf19e1aacbb731b
init: rc=-6 (SIGABRT), device completions=205, fsync=7, fdatasync=1
server/client: NOT RUN (init failed), 无SQL结果
非预期syscall ENOSYS=0；faccessat2探测=3（预期fallback）
```

修复证据 `mysql-init.log:915–916`：同PC的1MiB pwrite，VA
`0x3fd0ba4000`，VMA `[0x3fd0b9d000,0x3fd0ca6000)`匿名，PTE0→fixup1→PTE1→retry1。
`:1172–1173`复制恢复且设备完成**1048576B/result1048576**；后续11个1MiB写同样成功。
原EFAULT已消除，不是绕过pwrite或假返回。

新阻塞`mysql-init.log:1696–1698`：
`Attempted to execute unknown instruction (inst 0x0ee0e060)`，
`Program aborted at tick 94878613000`。静态反汇编同mysqld在ELF
`0x15564e0`及`0x1556588`均有此opcode，位于
`hardware::crc32_using_pclmul`：`pmull v0.1q,v3.1d,v0.1d`，见
`unknown-instruction-static.txt`。panic没有guest PC，故不把其中任一静态地址
冒称实际执行地址；但opcode精确一致，已是ISA支持阻塞而非syscall/buffer EFAULT。
未修改ISA/屏蔽PMULL或更换MySQL，未跑第二轮链路。

### 1.5 修复/不修复结论与剩余方案

保留safe fault-in修复：最小复现、文件内容、非法VA负控及真实MySQL写完成均
支持它。当前P3未整体通过：后续PMULL阻塞在本任务范围外。
下一步可单独审计CPU feature/HWCAP为何使该MySQL选用PMULL，以及模拟器PMULL
解码支持；可选为补真实ISA实现或纠正feature广告使上游合法软件fallback。
本轮不实施这些选项、不使用QEMU成功替代gem5 SQL。

**当前结果**如下；另保留无修复init-only日志作为反事实对照，不混入验收计数。

| 阶段 | 状态 | rc | device completions | fsync | fdatasync |
|---|---|---:|---:|---:|---:|
| 未修改 ARM mysqld --initialize-insecure | **FAIL：PMULL未知指令** | -6 | **205** | **7** | **1** |
| mysqld server | **NOT RUN**：init前置失败 | — | — | — | — |
| 未修改 ARM mysql CLI SQL | **NOT RUN** | — | — | — | — |

未观察到新的manifest外syscall；439三次按用户更新记为预期fallback，不算阻塞。
应用门禁仍未通过，因为init被未知PMULL指令中止。

## 2. 一次性清单来源与执行门控

manifest：**`configs/phase3/syscall_manifest.json`**，分为互不重叠的：

* `allow`：有限文件路径，设备IO或stock metadata executor。
* `passthrough`：明确继承的SE进程/内存/线程/时钟兼容行为。
* `implement`：P3专用fd、socket、poll、sleep、priority/prctl等。
* `deny`：AIO/io_uring、msync、vector IO、sendmsg/recvmsg/SCM_RIGHTS、epoll
  等未实现路径；其余未列出的 syscall 也默认 ENOSYS，不静默落到host。

配置生成去重/交集校验后的 `syscalls.allow`，C++ interceptor读取并执行白名单。
调用集合外记录 `[P3-MANIFEST-DENY] name/num/pc`；未知ARM64 syscall沿P3已有
入口记录number并返回ENOSYS。manifest与源码都进入frozen指纹。
stock executor不受支持的子操作不会因名称在名单里就自动视为完整实现。

使用用户提供的完整QEMU-user trace（只作为需求/对照，**不冒称gem5验收**）：

* `/tmp/opencode/mysql-trace/trace.log`：init已由用户跑通。
* `/tmp/opencode/mysql-trace/server-trace.log`：server、ppoll、socket options、prctl。
* `/tmp/opencode/mysql-trace/client-trace.log`：CLI、shutdown、SQL输出。

读取三份trace后统一补齐；其中实际出现的capget/statfs/times/getcwd/chdir/
rt_sigtimedwait也事先进入manifest，没有等gem5撞错才追加。
多线程trace交错返回值不用于定义正确语义；原始文件SHA与提取的调用集合见
`transparent-evidence/qemu-trace-audit.json`。

## 3. 本轮补齐内容与范围

### 3.1 fd：dup/dup3/fcntl/ioctl

`apps/phase3/Compat.hh`：

* dup/dup3 创建真正host dup fd，保留FileFDEntry或SocketFDEntry类型，放入正确的
  guest目标fd位置。dup3支持O_CLOEXEC、拒绝old==new；F_DUPFD按guest最小fd分配。
* host open-file description天然共享offset；pread/pwrite不改变顺序offset。
* F_GETFD/F_SETFD按guest descriptor保存；F_GETFL/F_SETFL按ARM Linux flag table
  转换，包含O_DIRECT。socket host始终nonblocking，但guest O_NONBLOCK独立管理，
  别名socket的guest flag更新同步，dup后一个fd关闭不关闭另一个host duplicate。
* F_SETLK转换AArch64 flock布局并调用host非阻塞文件锁；未知command明确EINVAL。
* AF_INET probe的SIOCGIF*（包括trace数字0x8912/0x8927）明确ENOTTY，console
  ioctl也明确ENOTTY，不伪造网络接口/terminal数据。

已验证：dup共享offset、dup3精确目标fd、F_DUPFD、CLOEXEC、O_DIRECT flag读回、
F_SETLK、socket dup别名O_NONBLOCK一致、关闭别名后原fd收发正常。
文件同一open-file flag由host保持；无checkpoint语义声明。

### 3.2 socket：AF_INET/DGRAM probe与shutdown

`apps/phase3/UnixSocket.hh`：

* `socket(AF_INET,SOCK_DGRAM,0)`返回进入SE SocketFDEntry的可关闭probe fd
  （底层/dev/null），**只供ioctl探测**；其他网络操作明确EOPNOTSUPP。
* 真正AF_UNIX/SOCK_STREAM保留bind/listen/accept/connect/getsockname与read/
  write/sendto/recvfrom，补shutdown。
* SO_REUSEADDR/SO_KEEPALIVE和RCVTIMEO/SNDTIMEO支持；在UNIX上的TCP_NODELAY
  返回EOPNOTSUPP，与trace的非致命返回一致。
* AF_INET STREAM/AF_INET6/其他protocol仍拒绝，不增加TCP/UDP真实网络。
* host socket始终nonblocking；guest阻塞由gem5事件、挂起/唤醒及模拟deadline
  表示，host poll使用timeout0；无宿主忙等。

### 3.3 poll/ppoll

`apps/phase3/Poll.hh`：guest pollfd转host fd，支持socket POLLIN/POLLOUT及
POLLERR/HUP/NVAL、负fd忽略、0超时、有限超时、无限等待。host只做非阻塞poll，
gem5事件每1us模拟时间检查并唤醒等待线程。ppoll接受实际trace的sigmask参数，
当前不模拟Linux原子signal-mask切换/EINTR完整语义；不声称poll子集已通过
MySQL事件循环，server本轮未启动。

### 3.4 prctl、clock_nanosleep、priority及trace兼容项

* prctl：SET/GET_NAME、SET/GET_DUMPABLE、CAPBSET_READ以及no_new_privs最小
  确定性语义；未知选项EINVAL。不是host进程安全属性变更。
* clock_nanosleep：guest timespec，gem5事件挂起到模拟deadline，非host sleep。
* get/setpriority：保存模拟nice；raw Linux getpriority返回20-nice，libc得到
  expected nice；不改变host调度优先级。
* capget：能力探测返回空集合；statfs：host路径查询、AArch64结构copyOut。
* rt_sigtimedwait/tgkill：最小等待signal-set匹配与唤醒子集；无通用guest
  signal handler/完整Linux信号调度保真。
* P3-only futex：修正旧stock unsigned -EAGAIN返回，补WAIT/WAIT_BITSET的
  guest timespec deadline和相应wake；无timeout等待及其他stock操作继续复用。
  所有这些仅在P3 opt-in有效，Phase1/2二进制与路径未改。
* mmap：匿名、ELF loader和只读library/locale mapping可用；可写database
  file mmap仍明确ENOSYS。

### 3.5 新增/修改文件

新增：`apps/phase3/{Compat.hh,Poll.hh,compat_probe.c}`、
`configs/phase3/syscall_manifest.json`、`scripts/phase3_mysql_chain.py`。

修改：`apps/phase3/{PersistentDevice.hh,UnixSocket.hh,unix_probe.c,README.md,REPORT.md}`、
`configs/phase3/{transparent_se.py,frozen.json}`、`scripts/phase3_validate.py`。
本轮未修改gem5接入源文件，继续复用已有的默认关闭SyscallDesc拦截入口。
此前删除的mailbox/BlockRequests没有恢复。

## 4. Docker回归与标定结果

| CPU | 写入N | 理论 N/380MB/s+100us (ns) | guest实测(ns) | 误差 |
|---|---:|---:|---:|---:|
| Atomic | 4096 | 110778.947 | 110838 | 0.05331% |
| Atomic | 65536 | 272463.158 | 272522 | 0.02160% |
| Atomic | 1048576 | 2859410.526 | 2859469 | 0.002045% |
| TimingSimple | 4096 | 110778.947 | 111556 | 0.70144% |
| O3 | 4096 | 110778.947 | 111036 | 0.23204% |

纯Linux ARM微基准无m5 hook，仍全部±10%通过。7线程共享fd：7写/7flush/7读
数据正确，队列峰值7，FIFO与最终排空通过。旧二进制/new-off/new-on的小回归
均通过；old/new-off保持旧unsigned EAGAIN行为，**new-on修正为errno=11**。
不是重新运行完整Phase1/2 suite。

独立 `compat_probe` PASS：dup、dup3、F_DUPFD、F_GET/SETFD、F_GET/SETFL
O_DIRECT、F_SETLK、AF_INET probe/ioctl、clock_nanosleep、ppoll timeout、
prctl、get/setpriority。`unix_probe`扩展验证socket dup flags、poll POLLOUT、
shutdown，连同已有收发/accept timeout通过。offset/umask测试通过。

源码/参数冻结和默认复验完成；小证据在`apps/phase3/transparent-evidence/`。
manifest deny的负控在微基准中是预期行为，不算MySQL链路成功证据。

## 5. 唯一一次完整链路尝试：失败证据

新脚本`phase3_mysql_chain.py`定义完整init→server→client SQL→SHUTDOWN，
本任务修复后只实际运行一轮；初始化被未知指令中止后停止，没有重试或使用
QEMU初始化的数据替代。诊断另有一次repair=0的init-only，与完整链路计数分开。
server/client计划为两个gem5实例经host AF_UNIX做功能验证，绝不生成跨实例
模拟性能结论；本轮并未执行到这两步。

### 5.1 二进制与参数

* 未修改mysqld 8.0.46 SHA256：
  `63ee9e2f51c1d52331b4ee8217969395f33fe676f17414c3d1ad2e9c49b901f5`
* 未修改mysql CLI SHA256：
  `6ff3a3dddfaa62a4577d8bd358c18f8856b574418addd64950ba63e397271e81`
* rootfs仍为同一官方ARM64 MySQL镜像内容；manifest digest：
  `sha256:7dcddc01f13bab2f15cde676d44d01f61fc9f99fe7785e86196dfc07d358ae2b`。
* `innodb_use_native_aio=0`、`innodb_flush_method=fsync`、skip-networking，
  buffer pool32MiB、redo capacity8MiB、read/write IO threads各1、64个SE
  contexts，guest root uid，干净datadir；完整argv在mysql-chain.json。

### 5.2 精确日志位置

`transparent-evidence/mysql-init-error.log`：

* 当前error log只有两行：server initializing和InnoDB initialization started，
  不再有EFAULT；gem5 abort在sim.log而非MySQL error log。
* repair=0的原始EFAULT在`mysql-buffer-observe-error.log`，VA/PTE诊断见本章1.1。

`transparent-evidence/mysql-init.log`：

* `:914–916`：pwrite64首次调用，guest PC `0x3fff541370`；合法匿名VMA、无PTE，
  fixupFault成功并重读成功。
* `:1172–1173`：1MiB复制恢复、设备实际写完1MiB。
* `:1174–1195`：同缓冲的后续11个1MiB写均完成，证明非长度/跨页限制。
* `:1696–1698`：未知指令0x0ee0e060，abort tick=94,878,613,000ps。
* `:132,:164,:169`：已知 syscall439（faccessat2）探测返回ENOSYS，之后
  faccessat回退；不是本轮新增未知syscall。

根因已由init-only对照、10项buffer回归和真实MySQL写完成证明，详见第1章；
Read-mode不fault-in不再是未验证假说。

faccessat2调用点静态证据：同rootfs libc `faccessat+0x4c`，ELF地址
`0x000dd4ec`是svc，前面设置x8=439；它是libc内核能力探测而非MySQL新文件协议。
保持显式deny，没有静默把它当成功；严格“完全无ENOSYS”目标仍未通过。

### 5.3 SQL结果

**无SQL结果**。用户QEMU trace里的`1 c, 2 b`属于对照成功，不是gem5结果。
脚本准备相同CREATE/INSERT/SELECT/UPDATE并以CLI连接，但init失败后没有
启动server/client。结果JSON的`passed=false`与`blocker`明确保留。

## 6. 冻结、复验及剩余阻塞

新gem5：`apps/phase3/transparent/gem5.opt`。
SHA256：`5308e4ff831009a8919c061f3ab7d062ffd24580b68076141bf19e1aacbb731b`。

旧二进制不变：
* `gem5/build/ARM/gem5.opt`：`5f7d5dbf062b09549760e2c080eafff7df75b410cb7009265f0a12baf8c71a0e`
* `build/ARM/gem5.opt`：`fe06153a03516bac4059be87aae18698f4bc8637a02b7d5ce29c896f9368e510`

`configs/phase3/frozen.json`冻结的是**部件回归版本**，不表示MySQL验收成功。
完整结果：`transparent-evidence/mysql-chain.json`，部件：`results.json`。
新增GuestBuffer/inspectRegion、buffer回归和诊断脚本hash进入frozen。

已执行：Docker构建；10项buffer对照；repair=0的MySQL init-only诊断；原部件
回归；修复后**一次**mysql-chain。剩余为gem5 PMULL支持/CPU feature广告排查；
server/client尚未运行，不能提前认定已兼容。无syscall manifest集合扩展。

## 7. 后续接入 AIO 的工作量评估

本章保留设计评估，不在当前路线实现；估算前提为同步MySQL真正通过。

### 7.1 native AIO syscall/对象

需一并实现io_setup/io_submit/io_getevents/io_cancel/io_destroy：context容量、
归属和销毁；iocb数组snapshot、opcode/fd/offset/len/flags校验、部分提交；
PREAD/PWRITE/FSYNC/FDSYNC；io_event保持`data=aio_data`、`obj=guest iocb地址`、
`res=字节或负errno`、res2。不能只添加io_submit后忽略完成对象。

### 7.2 异步SE难点与持久排序

提交即返回；完成事件不依赖host墙钟。io_getevents实现min_nr/nr、阻塞/超时/
EINTR、部分event、线程唤醒、多线程多context；销毁/退出/fd复用不能UAF或
丢唤醒。fsync/fdatasync在同fd/open-file/inode捕获已接收前缀，等待该前缀写
完成并执行host fsync后才能返回持久event，不能把后来写错误纳入等待依赖。

### 7.3 buffer、通知、对齐、背压与cancel

写buffer可submit时拷贝；READ完成copyOut需处理munmap/退出，真pin需页生命周期
支持。aio_data/obj完整保留。eventfd/resfd要正确计数、阻塞/唤醒、close/race；
不能忽略flag后报成功。O_DIRECT需验证guest buffer/offset/length对齐，host
staging对齐不等于guest合法；短IO/EOF/部分提交/EAGAIN和64深度credit都需测试。
cancel区分排队/服务/已完成，单一终态避免双通知或无通知。

### 7.4 人周估算

| 阶段 | 范围 | 人周 |
|---|---|---:|
| 最小native AIO | 五syscall、READ/WRITE/FSYNC/FDSYNC、多context、getevents等待/超时、copy与前缀排序、ARM测试 | 4–6 |
| 补齐与压力 | eventfd/resfd、cancel/race、对齐/短IO/EAGAIN、EINTR/退出、MySQL AIO长压测和无旁路审计 | 4–7 |
| 合计 | 含20%缓冲 | 约10–16 |
| io_uring另列 | SQ/CQ共享ring、mmap内存序、注册file/buffer、enter/wait/overflow、link/cancel/poll、worker语义 | 额外12–20+ |

不建议做io_uring，它不是native AIO的薄包装，会重新扩大映射、同步和操作面。

### 7.5 依赖、风险、验收、复用

依赖同步MySQL、稳定SE线程/信号/时钟和guest buffer有效性；风险包括生命周期
UAF、丢完成/唤醒、timeout竞态、flush前缀错误和静默host旁路。
验收：普通ARM libaio逐opcode数据/data/obj/res与计时；多context/线程、深度1/
64/超64与EAGAIN重试；timeout/EINTR/cancel/退出/fd复用；O_DIRECT非法对齐、
短IO、eventfd计数；真MySQL native_aio=1压力，submitted=completed+明确cancel、
outstanding归零、无挂起、无静默旁路。
可复用当前C++单设备FIFO、计费/host IO、errno、fd与event基础、freeze脚本；
需新增context、完成队列、getevents waiters、eventfd、cancel状态机。当前同步
每调用挂起不能直接充当AIO。
