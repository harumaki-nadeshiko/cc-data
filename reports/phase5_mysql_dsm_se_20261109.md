# P5 MySQL DSM → gem5 SE 实测（2026-11-09）

后续真实split CHI/EP/UBIO接入见
[`phase5_mysql_dsm_chi_20261109.md`](phase5_mysql_dsm_chi_20261109.md)：两节点传输PoC已通过，
完整MySQL架构SQL/XA仍未通过。本文classic Atomic结果只保留为历史功能证据。

## 最新结论：双节点已修复并 PASS

**原两节点 VA `0x1138` 故障已定位并修复，2节点 Atomic SQL/XA/恢复/oracle/队列排空全部 PASS。**
单节点历史PASS保留。根因、最小补丁、负向测试及最终数据见本报告第9–12节。
最终证据 `build/mysql_dsm/se-2n-8g/`；修复只应用于独立P5 gem5构建树，P1/P2/O3均未修改。

## 首轮结论（历史记录）

**单节点 Atomic SE 最小闭环 PASS；两节点已尝试但在动态加载阶段阻塞，未通过。**

单节点由一个 gem5 System / 一个 event queue 承载两个独立 guest 进程：
未修改 ARM MySQL 8.0.46 mysqld，以及动态链接的 ARM P5（agent/coordinator 为线程）。
真实 SQL、XA、P2 ARM LL/SC/ring、P3 persistent-device write/fsync 均实际执行。
同一阶段的 client/server 共享模拟时间，消除了旧 P3 两个 gem5 实例的独立时钟问题。

边界：本次 DSM plane 是**预映射的 classic Atomic 模拟内存**，调用原有 P2 队列/指针，
不是 host mmap 捷径；**尚未经过 CHI/EP/UBCC 外部一致性路径**。不能将该结果扩写为
多节点 UBCC 协议或性能验收。无 O3、无正式 ROI/QPS；P4 baseline 仍排在 litmus 之后。
未 commit，未修改 Phase 1/2、gem5 或 P3 源码。仅改 P5 并添加报告。

## 1. 构建与运行标识

| 项目 | 值 |
|---|---|
| Docker | `ubcc-dev:ubuntu20.04`；容器 `p5-se-20261109` |
| 标准 image ID | `sha256:d16aec7a25204218bf21103e6daaf0032db62e37e5fe1c504df66b236ee46ea6` |
| ARM P5 | `build/mysql_dsm/mysql_dsm.arm` |
| ARM SHA256（最终） | `c2ceb58468e8ebc832d33c4385a79133f4081a5b0ba3da155607ae66704d1eaf` |
| Connector/C | v3.3.17，revision `77bdf5a5725ec13c9067723ee2d3e1c5787e8c71` |
| gem5 源二进制 | `apps/phase3/transparent/work/gem5/build/ARM/gem5.fast`（既有 P3 构建） |
| gem5 SHA256 | `cb958d3861b7ac4a56d7d0f87ae2275828b7a2b3198052c6897340d4c984d039` |
| gem5 冻结副本 | `build/mysql_dsm/se-1n-final/gem5.opt`（文件名为 opt，内容仍为上面的 fast） |
| MySQL SHA256 | `63ee9e2f51c1d52331b4ee8217969395f33fe676f17414c3d1ad2e9c49b901f5` |
| rootfs | `apps/phase3/transparent/mysql-rootfs`，保持原有文件 |
| 实际 mysqld 副本 | `build/mysql_dsm/se-1n-final/n0/mysqld`，内容相同 |
| datadir | `build/mysql_dsm/se-1n-final/n0/data`；guest `/p5/n0/data` |
| 初始化来源 | `build/mysql_dsm/1n-final/n0/data` 的正常关闭副本；首次 initialize 来自旧 QEMU，非本次 SE initialize |
| SE CPU / 内存 | 48个 Atomic context，2GHz；4GiB classic SimpleMemory，1ns |
| DSM | VA `0x2000000000` → PA `0xf8000000`，128MiB，从普通 SE 分配池排除 |

Connector 静态库链接进 P5，但 libc/libstdc++/pthread 使用 rootfs 动态库。
ARM 编译 `-march=armv8-a -mno-outline-atomics`；不改变 P2 的 LL/SC 实现。
TLS 关闭，AF_UNIX 本地功能账户通过 `--init-file=/p5/auth.sql` 设为
`mysql_native_password` 空密码；只作用于新建测试 datadir，未修改服务器二进制。
`innodb_use_native_aio=0`、`innodb_flush_log_at_trx_commit=1` 由真实 SELECT 核对。
运行库 SHA、源码 SHA、完整编译/链接命令见 evidence 中 `summary.json`、`arm-build.json/log`。

## 2. 最终单节点结果

证据目录：`apps/mysql_dsm/evidence/se-20261109/se-1n-final/`。
原始目录：`build/mysql_dsm/se-1n-final/`（保留二进制、datadir 和完整日志）。

| 阶段 | exit / 结果 | sim tick | sim 秒 | wall 秒 | P3 device 完成 | fsync | 采样活线程峰值 |
|---|---|---:|---:|---:|---:|---:|---:|
| prepare | 0 / PASS | 1473017313000 | 1.473017313 | 671.565 | 3992 | 630 | 37 / 48 |
| recover | 0 / PASS | 1442786521500 | 1.4427865215 | 655.823 | 3310 | 264 | 34 / 48 |

* 两阶段总 wall **1327.388秒**（约22.1分钟），含加载/SQL/shutdown，非正式 ROI。
* prepare ready 的 guest 时间为 epoch+0.546479s；recover ready 为 epoch+0.547798s。
* 线程峰值由现有 `P3_OBSERVE` 每1ms模拟时间的 status 0/1 样本计算；
  是采样峰值，不声称捕捉所有瞬时峰值。各阶段执行过指令的 context 数也分别为37/34。
* device 最大深度分别4/5，最后一次完成均 `outstanding=0`。
  device/fsync 是系统总数（含 mysqld、journal、证据文件），不是单独日志 flush 计数。
* 只出现既有 `faccessat2`（syscall439）探测 ENOSYS：124/75次；无其他 manifest deny。
* 两次均有 MySQL `Shutdown complete`，gem5 `exiting with last active thread context`。

### SQL / XA / 队列

10个正常事务（每lane 5）＋4个恢复 fixture，最终 **10 commit / 4 abort**；
共 **56读＋56写＝112条数据 SQL**，每事务固定8条，额外 XA/元数据 SQL 保持真实执行。
两个 lane 同时有事务和本地 SQL fragment 区间重叠，oracle 两项均为 true。

最终 `(id,balance,version)`：

```text
0 1006 6      1 994 6      2 1006 6      3 994 6
4 1004 4      5 996 4      6 1004 4      7 996 4
```

总余额8000；10个 commit receipts、4个 abort tombstones 与账本精确匹配。
保留每次 SELECT 返回值、每个 fragment 的 data_sql、decision journal；复用 `verify.py` 独立判定。

恢复：
1. 第一轮退出前 `XA RECOVER` 为 `p5_50901_0_0_900000000`；正常 SHUTDOWN，整个 gem5 退出。
2. 第二轮使用同一 datadir、全新 volatile DSM plane，mysqld 日志明确
   `Found 1 prepared XA transactions`，`XA RECOVER` 和前轮完全一致。
3. 新 coordinator 读持久 BEGIN、无决定 → fsync ABORT → rollback。
4. 另覆盖持久 C 尚未 commit、已commit但F缺失、持久A尚未rollback；重复 recover 无新决定。
5. 重复 prepare 不执行数据 SQL，aborted XID 的迟到 prepare 被拒绝。最终 `XA RECOVER=[]`。

第一阶段请求/响应队列：lane0 均12/12，lane1 均10/10；
第二阶段重建 plane：lane0 均13/13，lane1 均0/0。按精确 head/tail 判定排空。
单节点“partial”是唯一 participant 已提交但F未写，不是跨节点部分提交证明。

## 3. 模拟时间口径

同一 System 中 mysqld/P5 共用 gem5 event queue；P3 I/O completion、socket wait、
`clock_nanosleep` 都在此时间域。`main.cc::now_ns()` 不再返回 host monotonic，而是 guest
`clock_gettime` 结果。既有实现 `gem5/src/sim/syscall_emul.hh:2308-2315` 将 elapsed simulated
time 加固定 epoch；当前日志满足 **guest_ns = 10^18 + curTick/1000**（时间调用自身有指令差）。
两次独立启动 tick 各自从0开始，必须带 stage，不将跨启动时间戳相减当 latency。
open-loop 仍每2ms模拟时间投递，不等待完成；原生 wall/QEMU 时间不与其直接比较。

## 4. 最小代码改动位置

| 文件:行 | 改动 |
|---|---|
| `apps/mysql_dsm/transport.hh:58` | `P5_SE` 预映射VA后端，跳过不支持的可写 file mmap；P2 ring/ptr/原子不变 |
| `apps/mysql_dsm/journal.hh:23` | SE用 P3 支持的 `fcntl(F_SETLK)`；原生仍 flock。POSIX进程锁语义，SE保证每lane唯一coordinator |
| `apps/mysql_dsm/sql.hh:19` | SE一次性设置 connector默认端口，避免无关 NSS/services 探测 |
| `apps/mysql_dsm/main.cc:83` | agent线程创建/join错误定位；SQL/XA算法复用 |
| `apps/mysql_dsm/main.cc:255` 附近 | SE模式分派，调用附加 workload |
| `apps/mysql_dsm/se_workload.hh:13` | SE生命周期；同进程agent/driver、两个启动阶段、实际SQL证据 |
| `apps/mysql_dsm/se_config.py:25-32` | P3 rootfs、device和原 syscall manifest |
| `apps/mysql_dsm/se_config.py:62-82` | 多guest进程、统一事件队列、保留DSM物理区 |
| `apps/mysql_dsm/build_arm.py`、`arm-toolchain.cmake` | 固定revision connector交叉构建，动态ARM P5链接 |
| `run_se.py`、`se_status.py`、`collect_se.py` | 有界运行、失败停止、SHA/设备/线程/证据归档 |

SE driver 是功能适配，node对应的agent/coordinator仍为P5线程组；未来多机进程隔离需单独接入。

## 5. 失败记录与修复

均保留 `result.json` 和压缩的完整 `sim.log.gz`，未把失败计为PASS。

| 运行 | 确切失败 | 处理 |
|---|---|---|
| ARM connector初次构建 | `ma_context.c` 的 `bti j` 不被 armv8-a assembler接受 | 使用connector已有portable ucontext选择宏，P5只用同步SQL |
| `se-1n-a1` | `n0/server-prepare.err:9` PID父目录不存在；另有静态NSS file_mmap拒绝 | `/p5`目录overlay + 默认port设置 |
| `se-1n-a2` | `n0/server-prepare.err:4-10` `/tmp/ib...` 不存在，InnoDB abort | overlay补 `/tmp` |
| `se-1n-a3` | mysqld ready，但TLS-off connector未包含caching_sha2插件，握手反复重试 | 新测试datadir中init-file切换本地native_password |
| `se-1n-a4/a5` | P5启动线程后terminate，a5 tid136；空闲context仍充足 | 四线程小探针复现静态runtime问题，改为rootfs动态运行库 |
| `thread-probe` | stdout有MAIN/OUTER/A/B，无PASS；stderr terminate，即使gem5 exit0也判失败 | `thread-probe-dynamic` 出现 `THREAD PROBE PASS`，无此错误 |
| `se-1n-a6` | 第一个完整单节点PASS | 无线程观测；后用最终代码复跑final再次PASS |

静态pthread问题当前仅定位到链接/runtime差异，未宣称已修复gem5 pthread模型。
前期人工结束的运行严格先枚举PID，仅kill对应gem5 PID，之后验证退出。
launcher现在也在明确server abort / P5 FAIL/terminate时提前结束，不以tick增长作为进展证据。

## 6. 两节点：明确阻塞

已执行：

```sh
docker exec -d p5-se-20261109 python3 apps/mysql_dsm/run_se.py \
  --out build/mysql_dsm/se-2n-a2 --nodes 2 --contexts 96 --timeout 2400
docker exec -d p5-se-20261109 python3 apps/mysql_dsm/run_se.py \
  --out build/mysql_dsm/se-2n-diag --nodes 2 --contexts 96 --timeout 120 --observe
```

`se-2n-a1` 使用相同mysqld路径、`a2` 使用各自独立内容相同的副本，均在
**31.26–31.37 wall秒，tick2750380500** 失败：

```text
prepare/sim.log:275
src/sim/faults.cc:103: panic ... Page table fault when accessing virtual address 0x1138
Program aborted at tick 2750380500
```

诊断运行：`se-2n-diag/prepare/sim.log:365-366`，在tick约2e9两个mysqld仍在ld.so：
cpu0/pid100、cpu1/pid1100，PC均 `0x400000efd4`；`:469` 同样page fault，tick2750379000。
只有3个活主线程、149次P3 metadata/read完成、0 fsync，尚未进入 SQL/XA，不是容量/并发事务失败。
不把“独立exe副本无效”推断成已确定的根因；目前故障范围是**同System两个动态mysqld并行加载**。

下一步精确动作（约1–3人日调试，不含模拟排队）：
1. 用两个动态 `thread_probe` 或 `mysqld --version` 复现并行loader问题，记录faulting CPU/PC、
   VA→PA和PT_LOAD/库映射；重点对照 `gem5/src/sim/process.cc:553-575` interpreter bias、
   `syscall_emul.hh:2100-2174` 多进程库mmap及 `mem_state.cc` lazy填页。
2. 隔离 guest address spaces/必要时每节点一个System但同event queue，保留明确共享DSM PA映射；
   在定位前不修改 P1/P2，也不直接将两实例host-socket独立时钟结果冒充统一时间。
3. 两节点loader小探针通过后再跑当前 `--nodes 2`；该路径含两mysqld、两个128MiB plane、
   每节点双agent/双coordinator lane及真正跨片partial-commit fixture。

## 7. 复现与证据

所有命令在标准Docker中。容器仅增装cmake/libmariadb-dev（原生回归使用后者）；
ARM connector源码由固定revision构建，不依赖宿主工具链执行。

```sh
docker run -d --name p5-se-20261109 \
  -v /mnt/data2/cgc/cc-ep:/work -w /work ubcc-dev:ubuntu20.04 sleep infinity
docker exec -u 0 p5-se-20261109 bash -lc \
  'unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY ALL_PROXY all_proxy; apt-get -o Acquire::http::Proxy=DIRECT -o Acquire::https::Proxy=DIRECT update && DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::http::Proxy=DIRECT -o Acquire::https::Proxy=DIRECT install -y cmake libmariadb-dev'
docker exec p5-se-20261109 python3 apps/mysql_dsm/build_arm.py
docker exec -d p5-se-20261109 python3 apps/mysql_dsm/run_se.py \
  --out build/mysql_dsm/se-1n-final --observe
docker exec p5-se-20261109 python3 apps/mysql_dsm/se_status.py build/mysql_dsm/se-1n-final 600
docker exec p5-se-20261109 make -C apps/mysql_dsm test OUT=../../build/mysql_dsm/native-se-regression
docker exec p5-se-20261109 python3 apps/mysql_dsm/collect_se.py \
  build/mysql_dsm/se-1n-final build/mysql_dsm/se-1n-a6 \
  build/mysql_dsm/se-2n-a1 build/mysql_dsm/se-2n-a2 build/mysql_dsm/se-2n-diag \
  build/mysql_dsm/se-1n-a1 build/mysql_dsm/se-1n-a2 build/mysql_dsm/se-1n-a3 \
  build/mysql_dsm/se-1n-a4 build/mysql_dsm/se-1n-a5
```

新运行必须更换 `--out`。配置中的server/client完整argv在各阶段 `p5-config.json`；
gem5完整argv和返回值在 `result.json`；`n0/*.tsv`、decision/agent/transaction日志保留SQL证据。
`evidence/se-20261109/summary.json` 汇总线程/设备/时钟、成功和失败、源码/运行库/证据SHA。

## 8. 与QEMU阶段差异及未覆盖项

* QEMU阶段是host monotonic + host mmap；现在所有SQL、XA与队列执行在ARM guest中，
  一次启动共享模拟时间，P3设备延迟/真实fsync可见。
* 最小SE只跑每lane5事务；QEMU为20，不能用总SQL数直接比较性能。
* QEMU用系统libmariadb；SE用固定源码静态connector+rootfs动态C/C++ runtime，认证方案有上述限定。
* 沿用QEMU初始化datadir种子；本次未在SE执行 `--initialize-insecure`。
* 恢复跨两次SE启动，正常shutdown，不含任意时刻掉电；C/A/partial fixture复建Coordinator对象，
  无决定prepared fixture则跨真实进程/模拟器重启。volatile DSM在quiescent后重建。
* classic Atomic内存不覆盖 CHI/UBCC、跨物理节点一致性、HA、网络/磁盘独立节点带宽。
  P3设备当前每System一套，未来两节点正式模型需要设备隔离。
* 两节点SQL/XA未通过；无8节点扩展、无O3 ROI、无QPS结论。

## 9. 两节点加载故障根因（续做完成）

**根因不是 ELF bias 冲突，而是 SE 释放物理页时清零了错误进程的页，导致回收页携带旧文件数据。**

原源码 `gem5/src/sim/process.cc:404-437`，`Process::deallocateMem` 已用自己的pTable解析
`page_paddr`，却在426–429行构造 `SETranslatingPortProxy(system->threads[0], Always)` 并按VA清零。
第二进程释放与第一进程相同VA时：错误写入第一进程的PA，自己的PA仍脏；随后MemPool将该脏PA
分配给另一进程的匿名BSS。`mem_state.cc:398-403` 按零页合同不再清零，libc状态因此被污染。

### 9.1 最小复现 / 控制矩阵

脚本 `apps/mysql_dsm/loader_config.py`、`loader_matrix.py`：同一个System、相同binary/rootfs，
不使用datadir、不运行P5事务或DSM。二进制、参数、返回值和逐进程stdout都在每矩阵 `result.json`。

| 程序 | 原版单进程 | 原版双进程 | 修复双进程 | 修复双进程但禁用清零 |
|---|---|---|---|---|
| 动态四线程程序 | PASS | FAIL：执行零指令 | PASS，两份 THREAD PROBE PASS | FAIL |
| `mysqld --no-defaults --version` | PASS | FAIL：VA0x1138 | PASS，两份8.0.46 | FAIL |

矩阵：`build/mysql_dsm/loader-{original,diag,fixed,clean-fixed}/`。
无P3 device的双动态线程对照也PASS：`loader-no-device/guest{0,1}.log`。
这说明P3延迟改变了两进程页回收/分配的交错，触发既有SE页归属错误，**不是禁用P3作为修复**。

另有不依赖动态加载的静态双进程定向测试 `page_owner_probe.c`：在两个独立地址空间映射
同一VA `0x1000000000`，分别填0x5a/0xa5，第二进程munmap；第一进程检查原页未被改写，
第二进程重新分配并检查全零。
原版明确输出 `FAIL other process zeroed my page byte=0 got=0`；修复版两role均PASS。
证据 `build/mysql_dsm/page-owner/result.json`。这直接验证修复的隔离与零页语义，不仅是启动成功。

### 9.2 fault PC、映射与字节因果链

`build/mysql_dsm/loader-calls.log:41882`（最小version复现）：

```text
[P5-FAULT] tick=2738895000 cpu=0 pid=100 pc=3fff4f55e4 va=1138
x23=1130
```

libc映射基址 `0x3fff466000`，PC偏移 `0x8f5e4` = `sysmalloc+0x5e0`：

```asm
8f5e4: f90006e1  str x1, [x23, #8]  // 0x1130 + 8 = 0x1138
```

`readelf -Ws` 确认 `__curbrk` 位于libc `0x1a7710`，guest地址 `0x3fff60d710`。
完整链（最小version运行，原完整2节点配置的tick略有不同）：

| tick | 动作 / 映射 |
|---:|---|
| 4998000 | pid1100 `/etc/ld.so.cache` VA0x3fffffe000 → PA0x6f80000；pid100同VA→PA0x6f81000 |
| 2737284500 | pid1100 munmap cache，原代码通过global TC pid100清零PA0x6f81000，未清PA0x6f80000 |
| 2737295000 | pid100匿名libc BSS VA0x3fff60d000 → 回收PA0x6f80000 |
| 2738831000 | pid100调用brk的参数已为0x22121，而非正常堆顶；正确pid1100堆顶约0x3bcf000 |
| 2738895000 | sysmalloc用污染状态计算的x23=0x1130，访问VA0x1138并fault |

`ld.so.cache` 文件偏移0x710的8字节小端值**恰好为0x1121**；回收后它落在
`__curbrk` 地址，该变量本应初值0。于是sbrk绕过初次 `brk(0)` 获取合法堆顶，使用残留地址；
`0x1121 + 0x21000 = 0x22121` 与实际syscall参数吻合。
证据：`loader-analysis/stale-cache-word.json`、`libc-symbols.txt`、`corruption-chain.txt`。

修复版定向记录 `loader-free-proof.log:41559`：
`owner=1100 global_tc_pid=100 va=3fffffe000 owner_pa=6f80000 wrong_pa=6f81000`，
证明旧代码会写到哪个不同PA。该诊断只是记录旧目标，不执行错误写入。

### 9.3 排除项与尚存的非阻塞问题

* ELF/库加载记录：`loader-analysis/*.elf.txt` 包含mysqld、ld.so、libc、动态小程序的
  ELF header/PT_LOAD/PT_INTERP/NEEDED；`loader-events.txt` 包含全部 mmap 的pid/VA/size/offset/path。
* fault页表全量导出 `fault-page-table.txt`。分配检查未发现同时存活的跨进程PA重叠；
  重用发生在munmap后，MemPool重用本身合法，错误是清零对象。
* lazy-fill诊断未出现owner与actual_pid不一致。BSS匿名页不走文件fill，因此脏页残留生效。
* 两进程interpreter bias均 `0x4000000000`；独立pTable允许相同VA。未启用ASLR。
  既有 `ElfObject::mapSize()` 报0（ldMin/ldMax未更新）是另一个潜在问题，
  本次未改：PT_LOAD实际加载、单进程和修复后的双进程都通过，不能误认它为本次根因。
* P3开启/关闭只改变交错；独立mysqld副本、相同rootfs对照排除了文件名对象复用。
  `mysqld --version` 不涉及datadir，因此原加载故障与per-node数据目录无关。

## 10. 最小修复与影响范围

持久交付补丁：`apps/mysql_dsm/se-page-owner.patch`。仅替换SE页回收清零的4行：

```diff
- SETranslatingPortProxy virt_mem(system->threads[0], SETranslatingPortProxy::Always);
- const std::vector<uint8_t> zero_page(page_size, 0);
- virt_mem.writeBlob(page_vaddr, zero_page.data(), page_size);
+ system->physProxy.memsetBlob(page_paddr, 0, page_size);
```

使用已由本进程页表解析出的PA；保留 `zeroPages` 默认开启、清零时机、页大小、
unmap和dealloc次序。影响范围是SE `deallocateMem` 的回收清零，未改ELF、mmap策略、
MemPool分配算法、CPU/O3、一致性协议。完整FS页表路径不经过该SE Process回收函数。

`build_se_fixed.py` 从既有P3源码/构建复制到 `build/mysql_dsm/se-work/gem5/`，
只应用上述补丁并在Docker构建；原 `gem5/`、P3源码/二进制及单节点PASS证据不变。
调试构建曾加P5诊断，最终构建已经去掉全部诊断代码，仅留此修复。

最终gem5：`build/mysql_dsm/gem5-se-fixed.fast`
SHA256：`4a8133102fa0b52b734bd38e9029a15906cb68f0eb62797bffb20ab7a0d7acff`。
ARM P5仍为原 `c2ceb58468e8ebc832d33c4385a79133f4081a5b0ba3da155607ae66704d1eaf`，SQL/XA未重写。

附加配置修复：`se_config.py:37` 起将总内存改为 `nodes * 4GiB`。
第一次越过loader后，`se-2n-fixed1/prepare/sim.log:93228` 在总4GiB配置下
`mem_pool.cc:100 Out of memory`；这是独立容量错误。双节点8GiB后通过，
DSM两个128MiB保留在总内存末尾，普通SE分配池截止PA `0x1f0000000`。
`se-2n-final` 是已发现4GiB不足后人工提前停止的重复运行，**不计PASS**。

## 11. 两节点完整闭环结果

**`build/mysql_dsm/se-2n-8g/result.json: passed=true`**，独立重跑 `verify_se.py` 同样PASS。
两台未修改mysqld、各自datadir/socket；同一System/事件队列，96 Atomic contexts、8GiB。
P5线程组包含每节点双agent/双coordinator，classic模拟内存上两个P2 DSM plane。

| 阶段 | exit | sim tick | sim秒 | wall秒 | device完成 | fsync | 采样活线程峰值 |
|---|---:|---:|---:|---:|---:|---:|---:|
| prepare | 0 | 1626507048000 | 1.626507048 | 1439.677 | 9231 | 1515 | 73 /96 |
| recover | 0 | 1544076050000 | 1.54407605 | 1383.609 | 7067 | 478 | 67 /96 |

总wall **2823.286秒（47.05分钟）**，包含两次加载、SQL、shutdown，不是ROI/QPS。
两阶段最后device完成均 `outstanding=0`；仅出现已知syscall439探测248/150次，无其他deny。
ready wall n0/n1：prepare 1174.36/1201.39秒；recover 1208.40/1233.43秒。
每阶段同一event queue时间可比较，跨两次启动依旧分stage、不能相减。

* **24事务：18 commit /6 abort；192数据SQL：96读＋96写**。
* 每节点48读48写，返回SELECT值、最终balance/version、每节点余额16000守恒、
  各18条commit receipt/6条abort tombstone精确匹配；每节点两个并发lane及SQL fragment重叠均true。
* 正常20事务每个8数据SQL，恢复4fixture也各8；XA/去重/receipt元数据SQL另计。
* 两节点 `xa-before-restart.tsv` 和 `xa-after-restart.tsv` 完全一致，
  各保留 `p5_50901_0_0_900000000`；新模拟器从持久账本恢复presumed abort。
* 持久COMMIT未执行、持久ABORT未执行、重复prepare及aborted迟到prepare均覆盖。
* **真正跨片partial commit**：`n0/xa-cut2.tsv` 为空，`n1/xa-cut2.tsv` 有1个prepared XID；
  新coordinator依据持久C对n0校验receipt、对n1提交，最终双方 `xa-final.tsv` 为空。
* prepare阶段各request/response head==tail：n0 lane0 22/24、lane1 20/20；
  n1 lane0 22/20、lane1 20/20（数值指各ring累计消息数，各ring内部头尾相等）。
  recover重建plane后n0 lane0 13/25，n1 lane0 12/0，其余0；所有ring排空。
* 四个mysqld stage均正常Shutdown complete；不能以tick增长替代这些状态证据。

保留边界：classic Atomic + P2原语功能仍不等于CHI/EP/UBCC多节点一致性实测；
每System一套P3设备，两个节点当前共享设备FIFO；无O3、无正式QPS、无8节点扩展。

## 12. 复现、证据与后续

```sh
# 全部在既有标准Docker容器内；不commit
docker exec p5-se-20261109 python3 apps/mysql_dsm/loader_matrix.py --out build/mysql_dsm/loader-original-new
docker exec p5-se-20261109 python3 apps/mysql_dsm/build_se_fixed.py
docker exec p5-se-20261109 python3 apps/mysql_dsm/loader_matrix.py \
  --out build/mysql_dsm/loader-fixed-new --gem5 build/mysql_dsm/gem5-se-fixed.fast
docker exec -d p5-se-20261109 python3 apps/mysql_dsm/run_se.py \
  --out build/mysql_dsm/se-2n-new --nodes 2 --contexts 96 --timeout 3000 --observe \
  --gem5 build/mysql_dsm/gem5-se-fixed.fast
docker exec p5-se-20261109 python3 apps/mysql_dsm/verify_se.py build/mysql_dsm/se-2n-8g
docker exec p5-se-20261109 python3 apps/mysql_dsm/collect_loader_fix.py
```

精确成功命令在 `se-2n-8g/result.json`；原始gem5日志、PC/寄存器/页表在build目录。
小证据归档：`apps/mysql_dsm/evidence/loader-fix-20261109/`，保留全部控制结果、
压缩原始诊断、ELF/反汇编/残留字节证据、最小构建manifest和成功两阶段SQL/账本/统计。
`manifest.json` 给逐文件SHA。此前单节点 `se-1n-final` 和第一版失败证据保留。

下一步接口：可将该SE页归属补丁在独立评审后推广到公共gem5源码；本次未自动修改共享树。
P5后续仍需每节点独立System/持久设备、真正CHI/UBCC DSM地址映射与协议责任检查；
当前已闭合双mysqld的SQL/XA功能，不据此启动正式O3 ROI。P4 baseline保持litmus之后。
