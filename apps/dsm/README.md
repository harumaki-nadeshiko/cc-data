# Phase 2 DSM 运行库

## 状态

**基础验收（2026-11-03）**：原生单测、ASan/UBSan、128MiB 两节点 O3 gem5
smoke、2GiB 两节点 smoke、缺省 128MiB 兼容回归全部通过。完整根因、对照实验和
证据见 `reports/phase2_dsm_acceptance_20261103.md`。

**扩展矩阵（2026-11-03）**：2n1s/2n2s/8n1s × 128MiB/2GiB × split-ISH/wide-ISH
六项 gem5 O3 smoke 全 PASS；原生侧 MCS/RW 各 200k、MPSC 1M、SPMC/MPMC 100k、
barrier 2000 轮、队列容量 8/64/1024 的 full/duplicate/wrap64、分配器碎片合并、
双向跨 home memcpy、越界拒绝，普通与 ASan/UBSan 均 PASS。证据、逐项配置和限制见
`reports/phase2_dsm_extension_20261103.md`。

## 接口与约束

包含 `apps/dsm/dsm.h`，使用 C++17；运行库为 header-only。

```cpp
using offset_t = uint64_t;
ptr ptr::make(unsigned home, unsigned socket, offset_t offset);
space(std::vector<segment>); // segment: home, socket, length, process-local base
void *space::resolve(ptr, uint64_t bytes) const;
allocator(const space&, uint64_t arena_offset = 4096);
void allocator::initialize();
ptr allocator::alloc(uint64_t bytes); // 按注册顺序跨 home 回退
ptr allocator::alloc(uint64_t bytes, unsigned home, unsigned socket = 0);
void allocator::free(ptr);
void dsm_memcpy(const space&, ptr dst, ptr src, uint64_t length);
void mcs_lock::lock(const space&, ptr caller_node);
void mcs_lock::unlock(const space&, ptr caller_node);
void rwlock::read_lock();   void rwlock::read_unlock();
void rwlock::write_lock();  void rwlock::write_unlock();
bool rwlock::try_read_lock(); bool rwlock::try_write_lock();
admission mpsc_ring<Capacity, Producers>::try_push(message);
bool mpsc_ring<Capacity, Producers>::try_pop(message&);
barrier(uint64_t participants);
void barrier::wait(uint64_t &private_sense);
```

- `ptr` 为 8 字节编码，包含 home/socket 和 40 位 offset+1；0 表示空指针。
  offset 的接口、计算和分配元数据均使用 uint64_t。当前支持 128MiB、2GiB 段。
- 分配器元数据位于 DSM 段内，64B 对齐、first-fit、分裂及双向相邻空闲块合并，
  每个 home/socket 一个 CAS 锁；不同进程可以独立 attach 同一 arena。
  `initialize` 必须由唯一初始化者调用，完成后以 release 发布。
  arena 之前的空间保留给应用控制块。free 不支持悬空引用检测、ABA 代际或崩溃恢复。
  空间不足返回空 ptr，非法范围/重复释放抛出异常。
- `dsm_memcpy` 检查两侧 plane 和范围，拒绝重叠；不替代发布同步，也不等于持久化。
- MCS 每个在途调用使用独占的、已分配且尚未释放的 DSM node；解锁完成后才能重用。
  锁对象本身也必须位于所有参与者映射的同一 DSM 位置。
- RW 锁采用等待写者优先策略，不保证 FIFO 或读者无饥饿。不使用全局 barrier。
- 队列支持 MPSC，也支持需求中另外列出的 SPMC，以及 MPMC。
  它是**有界、短临界区串行化的环，不是 lock-free 队列**；CAS 负责入场/reservation，
  release/acquire 负责发布。返回 accepted、duplicate、full、busy、out_of_order、invalid；
  full/busy 不消耗序号，调用者决定重试或 admission-reject。
  容量为 2 的幂，head/tail 使用无符号差值，支持 64 位溢出。
  每个 producer 使用从 1 开始、连续且不回绕的消息序号；同一 producer 由一个有序源驱动。
  last 水位在消费后仍保留，重复请求不会再次入队。相同 ID 以第一次 payload 为准。
  producer ID 不能在队列生命周期内重用；不是持久化 exactly-once，也不是任意乱序去重。
- barrier 的每个参与者保存私有 sense，初始为 0；固定参与者数量，禁止漏参与或重复并发进入。

## Phase 1 解耦

`dsm.h` 不包含或调用 e2e、TC、矩阵、watchdog、checker、测试 syscall。
`platform.h` 是地址布局与硬件原语边界：ARM 使用 ldar/stlr、ldaxr/stlxr、clrex、
dmb/dsb；fetch_add/exchange 构建于真实 LL/SC CAS。原生后端使用编译器原子内建。
ARM 构建固定 `-march=armv8-a -mno-outline-atomics`，不采用 LSE 替代库内原语。
当前 SE 适配在 CAS 的 LL 前执行 `dmb sy`，要求使用支持外层 fence 的 O3。
共享对象初始化使用 `platform::initialize(&object, args...)`：私有构造后逐字节
发布，避免共享地址上的 libc memset/DC ZVA 特殊路径。仅支持 trivially-copyable 类型；
初始化仍须唯一初始化者并通过 release 发布给其他参与者。

`configs/dsm_smoke.py` 直接使用生产 CHI 配置，不导入 Phase 1 harness。
启动器设置当前模拟器的 SE 原语、token LL/SC 和外层内存序开关；这些是模拟器功能开关，
不是测试库依赖。模拟器接口变更由 platform 和独立启动配置适配。

## 段配置

`configs/DsmSegment.hh` 是模拟器公共配置入口：
`DSM_SEGMENT_BYTES=134217728`（缺省）或 `2147483648`。
gem5 VA/PA 布局、三个 EP 地址映射构造点、UBCC home 范围和 UBIO 数据后端使用同一值。
启动器给所有子进程传递相同环境值。无环境值时保留 128MiB。
启动器同时设置唯一非零 `M1_SESSION_ID`，确保 Sequencer 父访问与 EP child 身份一致；
此变量是现有模拟器会话 ABI，不引入 Phase 1 harness 或 TEST-ONLY syscall。
UBIO 数据后端为直接索引 mmap、按需物理提交，valid 数组仍独立维护。
没有改动协议算法或 Phase 1 测试逻辑。HA 模式未在本次验收，不能声明 HA 通过。

## 复现（全部在本地 Docker）

```sh
docker run --rm -v /mnt/data2/cgc/cc-ep:/work -w /work ubcc-dev:ubuntu20.04 \
  bash -lc 'make -C apps/dsm test sanitize arm'
docker run --rm -v /mnt/data2/cgc/cc-ep:/work -w /work ubcc-dev:ubuntu20.04 \
  bash -lc 'bash scripts/build_ubio.sh && scons -C gem5 /work/build/ARM/gem5.opt -j8'
# 基础回归
docker run --rm -v /mnt/data2/cgc/cc-ep:/work -w /work ubcc-dev:ubuntu20.04 \
  python3 apps/dsm/run_smoke.py --bytes 134217728
docker run --rm -v /mnt/data2/cgc/cc-ep:/work -w /work ubcc-dev:ubuntu20.04 \
  python3 apps/dsm/run_smoke.py --bytes 2147483648
docker run --rm -v /mnt/data2/cgc/cc-ep:/work -w /work ubcc-dev:ubuntu20.04 \
  python3 apps/dsm/run_smoke.py --default-segment
# 扩展矩阵示例
docker run --rm -v /mnt/data2/cgc/cc-ep:/work -w /work ubcc-dev:ubuntu20.04 \
  python3 apps/dsm/run_smoke.py --topology 8n1s --bytes 2147483648 \
    --domain wide-ISH --queue-capacity 64 --producers 1 --messages 16 \
    --barrier-rounds 25 --timeout 3800
```

`run_smoke.py` 暴露 `--num-nodes {2,8}`、`--num-sockets {1,2}`（或
`--topology 2n1s/2n2s/8n1s`）、`--domain split-ISH/wide-ISH`、
`--queue-capacity {8,64,1024}`、`--producers {1,2,4}`、`--messages`、
`--barrier-rounds`、`--bytes {128MiB,2GiB}` 与 `--timeout`。启动器生成全网状
networksim 拓扑，统一设置非零 `M1_SESSION_ID`，启用 `EP_OUTER_ORDER`，把
`EP_ORDER_EVIDENCE_ROOT` 指向证据目录（避免海量 order 记录写 stdout），并只保留
判定所需 gem5 行。进程清理仍按已记录 PID 进行。

启动器保存独立日志、二进制 SHA256、退出码与结果；必须两节点均正常退出且通过精确值检查。
固定墙钟超时只产生失败，不根据 tick 增长声明进展。清理只针对已记录的确切子进程 PID，
先枚举进程，再终止并 wait，最后重新枚举。

## 接手前结果（历史失败证据，2026-11-03）

- 主仓库 HEAD：`c7253b21f533513351de724027046f846723571f`，构建包含已有未提交改动。
- Docker 镜像：`sha256:d16aec7a25204218bf21103e6daaf0032db62e37e5fe1c504df66b236ee46ea6`。
- 原生及 ASan/UBSan：均通过；每种段大小 MCS 40000 次、RW 40000 次、
  barrier 2000 轮；分配/释放、碎片合并、跨 home 回退、越界拒绝、末尾 memcpy 通过。
- 队列：MPSC 1000000、SPMC 100000、MPMC 100000 条唯一消息；逐条检查身份、payload、
  重复投递、满队列、64 位绕回。无丢失、无重复消费。
- UBIO、ARM workload、gem5 构建通过，构建中存在原工作树编译警告。
- gem5 SHA256：`fe06153a03516bac4059be87aae18698f4bc8637a02b7d5ce29c896f9368e510`。
- UBIO SHA256：`b1db838f0cf51ffbb46066fa7cbc5bb758f0d7bbf4c23379c60c8a8222f26fe5`。
- ARM smoke SHA256：`85e898be1e24c86afe3dc06d062abe5f98b333a1df8ec001b1044573dd758579`。
- 128MiB gem5 **失败**：`build/dsm/smoke-134217728-1793704764213414121/`。
  `gem5-1.log:45639`：EPBackend.cc:4442，`Outer child has no live architectural parent seq=1446`。
- 2GiB gem5 **失败**：`build/dsm/smoke-2147483648-1793704796220202386/`。
  `gem5-1.log:45658`：相同 fatal，seq=1447。UBIO 日志已确认两 home 的 dsmSize=0x80000000；
  应用没有完成末尾访问，所以这不是 gem5 2GiB 边界通过证据。
- 早期未启用外层内存序的 128MiB 尝试超时，保留在
  `build/dsm/smoke-134217728-1793704585590218573/`，不计通过。

## 扩展限制

- 当前 SE token LL 的每次 `dmb sy` 会枚举该 generation 的既有访问，跨节点 CAS
  的代价随访问数增长。因此 gem5 集成 smoke 的消息预算保持为 16/64；100k/1M
  的队列计数只在原生压力中执行，不能据此声明 gem5 端到端跑过 1M 消息。
- gem5 六项均跑 25 个应用轮（每轮 2 次 barrier）；2000 轮在原生测试中覆盖。
- 8n2s、HA、写满 2GiB、持久化/故障恢复未在本次矩阵范围。
- `[ORDER-STATE]` 的协议责任计数在退出时全部为 0；`[NODE-STATE]` 的
  `pending` 还包含 terminal-retirement inflight，本矩阵为 2（个别 6），
  不作为零责任声明的一部分。

## 后续

Phase 3+：持久块设备/flush/FUA、网络和 syscall 延迟标定、QPS 口径；
后续 FS 驱动/mmap、epoch 回收、失败恢复、应用事务与 MySQL/Tigon 接入不属于本库当前实现。
