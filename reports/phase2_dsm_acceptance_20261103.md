# Phase 2 DSM 验收（2026-11-03）

## 结论与范围

用户列定门禁全部通过：原生单测、ASan/UBSan、128MiB 两节点 smoke、2GiB 两节点
smoke、缺省 128MiB 兼容回归。所有执行在本地 `ubcc-dev:ubuntu20.04` Docker；
没有 commit/push，没有远端操作，没有修改 Phase 1 e2e/矩阵/watchdog/checker。

本次改动：`apps/dsm/platform.h`、`smoke.cc`、`tests.cc`、`run_smoke.py`、`README.md`，
`configs/dsm_smoke.py` 及本报告。`dsm.h`、gem5/UBIO 协议源码保持接手时版本。
仓库原有大量未提交改动保留。

## 1. 父子 fatal 的精确根因

不是“child 先于 parent 登记”，而是父子使用不同 session 查找同一序号：

- `gem5/src/mem/ruby/system/Sequencer.cc:100-101`：缺少 `M1_SESSION_ID` 默认 session=0。
- 同文件 `303-376`，特别是 `359-365`：先 `registerOuterAccess`，再写入 request identity。
- `gem5/src/mem/ruby/protocol/chi/ep/EPSNFController.cc:25-34`：`requestOrder` 重建
  child stamp 时，缺少相同变量却默认 session=1。
- `UBAdapter.cc:672-678` 将 Grant/Clear child 绑定父访问；
  `EPBackend.cc:4431-4442` 用完整 stream+seq 查找，0/1 身份不相等而 fatal。
- 原日志 `build/dsm/smoke-134217728-1793704764213414121/gem5-1.log:47-52`
  可见 parent stream session=0；同日志 `45637-45639` 明确先 REGISTER/accept seq=1446，
  再 fatal。`8` 行 EP manifest 却显示 session=1。

### 单变量最小实验

保持 gem5、UBIO、ARM workload 三个 SHA 不变，仅增加 Docker 环境
`M1_SESSION_ID=2026110301`，运行原启动器 90 秒：

`build/dsm/smoke-134217728-1793705891927942219/`

同一 `gem5-1.log:45637-45652`，原 seq=1446：父 REGISTER/accept → child REGISTER
→ `ClearAck` → cpu_return → LoadComplete。两节点进入 READY/round=1，fatal 消失。
该实验随后 barrier 停滞、超时，**结果保留 false，不计 PASS**。

修复在 DSM 启动边界设置统一非零会话，继续使用现有 Sequencer 注册与严格 child 检查。
没有关掉 `EP_OUTER_ORDER`，没有伪造 parent 或绕过注册。

## 2. 暴露出的后续问题与 DSM 侧修复

### 初始化：共享地址上的批量清零路径

`smoke-134217728-1793706090150567342/node{0,1}/guest.log:4`：同一 barrier，
node0 participants=2，node1 participants=0；arrived 已由真实 LL/SC 增至 2，二者仍等 sense。
UBCC 原子日志显示该行首次 token LL 的目录为 G_I、epoch=0，未看到本地缓存初始化内容。
把单个 participants 再写一次 STLR 的实验 `1793706176220874902` 仍失败。

ARM 反汇编显示 `new (&state) shared_state()` 编译为共享目标上的 libc memset 加字段写入；
现有 CHI `CHI-cache-actions.sm:1442-1458` 的 WriteUniqueZero 特殊路径直接置 unique/
WriteZero，没有通常的下游权限请求。DSM 适配规避此类共享批量初始化：
`platform.h:136-144` 私有构造 trivially-copyable 值，逐字节实际 coherent store 发布。
替换后的 `1793706363047912460` 两节点 participants=2，完成八轮，暴露下述计数问题。
这里的 DC ZVA 路径解释来自源码与反汇编；没有宣称做过逐指令 DC ZVA 动态 trace。

### CAS 准入：先前普通写与 token LL 转换

两个不同锁保护的普通计数器共用缓存行。无 LL 前 fence 的
`1793706416688751064/node{0,1}/guest.log` 显示 count=2,3,...,9，writes=2,4,...,16。
改成 LDAR/STLR 更新仍失败（`1793706509539595460`）；把两个计数器放不同缓存行
可通过（`1793706573536583657`），但最终没有保留这一回避覆盖的布局。

最终 `platform::cas` 在 token LL 前加入 `dmb sy`，要求已有普通写先完成受序处理，
再开始可能 recall/publish 整行的 LL/SC。保留原共行布局、原 `++count/++writes`。
O3 下反向实验：移除 fence 的 `1793706722487460366` 失败；恢复 fence 的
`1793706764094111451` 通过。未修改模拟器协议；这是当前 SE 平台的保守适配，
不宣称已经修复底层所有 false-sharing/order 情形，也不据此给出性能结论。

TimingSimple 在显式 fence 路径有独立限制：`timing.cc:1258` 仅接受 HTM/TLBI，
实验 `1793706624967120648/gem5-0.log:53731` 断言。独立 DSM 配置改用 `ArmO3CPU`，
与已支持的受序 CPU 路径一致，无 Phase 1 配置导入。

### 检查加强

- 每节点逐轮精确检查 count/writes=2r，最终 16；队列 producer/sequence/payload、重复拒绝。
- 每轮复制并验证完整 64B，共 512B，包含段最后一个字节；最终边界分别为
  134217664 / 2147483584。
- 2GiB 同时验证低地址和 128MiB+1024 不同哨兵，检测地址截断/别名。
- `segment::contains` 是 `check` 共用的溢出安全判定；guest 验证三项越界拒绝，
  原生测试仍实际调用 resolve/memcpy 并检查抛出异常。
- 曾在 guest 执行三次 C++ throw/catch 的增强实验 `1793706959995908998` 超时，
  不能计通过；最终 guest 使用共用判定，异常路径由原生/ASan/UBSan 覆盖。
- 启动器要求两个正常退出、精确 PASS/八轮值、无 guest.err/fatal、真实 ClearAck/fence，
  最终 EP order 所有责任计数归零。避免 gem5 因 guest assert 退出仍返回 0 的假阳性。
- 环境隔离 Phase 1 注入/HA 参数；无 TEST-ONLY syscall 或伪造协议完成证据。

## 3. 最终验收证据

| 项目 | 结果 | `build/dsm/` 下证据 |
|---|---|---|
| 原生单测，两个段大小 | PASS | `phase2-unit-final.log` |
| ASan+UBSan，同一完整单测 | PASS | `phase2-unit-final.log` |
| 128MiB 两节点 O3 | PASS | `smoke-134217728-1793707106789017242/result.json` |
| 2GiB 两节点 O3 | PASS | `smoke-2147483648-1793707149376342098/result.json` |
| 2GiB 后缺省 128MiB 兼容回归 | PASS | `smoke-134217728-1793707192456674512/result.json` |

三次 smoke 使用同一最终 ELF；每节点 result 的九项 checks 全 true。各有 16 次总锁计数、
8 条队列消息、25 次 barrier、分配/释放与 memcpy，最终两 guest 和两 UBIO 退出码均 0。
network 服务按记录 PID 清理，退出 -9 是清理结果，不是 guest 通过条件。

原生每个段大小：MCS 40000、RW 40000 次操作（其中写 20000）、barrier 2000 轮；
分配/碎片合并/跨 home 回退/范围拒绝/末尾 memcpy。队列 MPSC 1000000、SPMC 100000、
MPMC 100000 条唯一消息，重复/满/绕回/payload 验证。

协议证据：三次最后周期 UBCC-STATE 的 outstanding/pending_requesters/resident_waiters/
tombstones 均为 0；原子计数随轮推进。周期日志不恰好位于退出时刻，部分仍显示在途
atomic waiter/token，不能称它们是最终 drain 快照。最终 EP 退出快照所有责任为 0：
128MiB `gem5-0.log:516646`、`gem5-1.log:161516`；
2GiB `gem5-0.log:541923`、`gem5-1.log:169876`；
兼容 `gem5-0.log:516617`、`gem5-1.log:161509`。
进展依据是逐轮值、ACK、最终责任闭合及正常退出，不是 tick 增长。

## 4. 构建身份

主仓库 HEAD `c7253b21f533513351de724027046f846723571f`；gem5 子模块 HEAD
`4a00c03db230c117168fff38ac1b915a1e4c8f9e`。均有接手前未提交改动，不能把 HEAD 当成
完整工作树身份；每份 result.json 保存实际 DSM/config 源码 SHA256。

Docker image：`sha256:d16aec7a25204218bf21103e6daaf0032db62e37e5fe1c504df66b236ee46ea6`。

| 产物 | SHA256 |
|---|---|
| gem5.opt（复用接手时已构建产物） | `fe06153a03516bac4059be87aae18698f4bc8637a02b7d5ce29c896f9368e510` |
| ubio（复用接手时已构建产物） | `b1db838f0cf51ffbb46066fa7cbc5bb758f0d7bbf4c23379c60c8a8222f26fe5` |
| networksim | `217182a25afd74deb7065f8d7f948ffce3d447408ffa05411d3be688d352b151` |
| smoke.elf（本次 Docker 重建） | `9f842dbdbe9e663c3cf997ace9890591d4f2bfbfbd332248b8bd40d988673f0c` |
| tests（本次 Docker 重建） | `664afb5667c5db49fc721c25bc93e91ffe6c21ea4d3404077fa938e234d45f5e` |
| tests-sanitize（本次 Docker 重建） | `c25f782b06c333b5756b3579756ee8be5265a9eaddab514262f713c83d26cbf9` |

## 5. 剩余限制

本次通过范围是两节点、每节点一个应用参与者、一个 socket、UBCC、O3、8 轮集成 smoke；
不是 HA、多 socket、跨节点长压力或性能验收。2GiB 覆盖映射/分配元数据/高地址/末尾
访问，并非写满 2GiB。当前 SE 共享初始化须使用上述 platform 边界；CAS 的额外全域
fence 有性能成本。Timed guest C++ 异常路径未验收。后续持久化、故障恢复、FS 接入
仍不在本次范围。远端 HA full 完全未操作。
