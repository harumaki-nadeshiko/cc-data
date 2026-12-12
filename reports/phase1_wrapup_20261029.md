# Phase 1 收尾实施与唯一构建结果（2026-10-29）

> 后续继续执行结果见 `reports/phase1_wrapup_continued_20261029.md`：权限/checker/herd阻塞已修复，新gem5成功构建并运行；本报告以下保留首次失败轮次原始记录，不代表最新状态。

## 结论

**Phase 1 未完成；没有交付可运行的新 gem5，也没有完成远端仿真扫表。**

本轮进行了集中源码实施、一次 Docker 统一构建，并将源码、构建产物、完整矩阵及失败收据同步到远端。唯一构建的 gem5、herd、memory-order checker 三道门禁失败。远端完整 DAG 调度入口实际执行后，严格阻断全部 3,396 项：**0 PASS、0 仿真 FAIL、3,396 BLOCKED，仿真启动数 0**。不能把 BLOCKED 算成测试通过、仿真失败或已经运行。

没有第二次构建，没有用旧 gem5 搭配新协议二进制启动仿真，没有 git commit/push。原工作树既有修改未回退。全部编译、链接、参考程序、Python 测试和远端执行均在 `ubcc-dev:ubuntu20.04` 内。

## 本轮源码改动与实现状态

下列条目是本轮实现，不表示 E2E 验收完成；既有 M1/M2 代码和用户其他未提交改动不计作新增交付。

| 文件或文件组 | 本轮改动 |
|---|---|
| `protocol/OuterOrder.hh`（新增） | 有界按 PE/代次的顺序 tracker、完成 holes、父子责任、acquire/release、cut/域/LD-ST 过滤、显式代次退休和结果 ACK 水位参考状态。 |
| `protocol/CoherenceMessage.hh` | 普通请求 order Stamp、append-only `OuterFenceReq/Resp=42/43`、fence 描述符及测试控制位；保留 0–41 编号。 |
| `gem5/src/mem/ruby/protocol/chi/ep/CoherenceMessage.hh` | 同步协议镜像，构建时 cmp 通过；header120/body264/message384 ABI 参考测试通过。 |
| `gem5/src/mem/ruby/protocol/chi/ep/OuterOrderTracker.hh/.cc`（新增） | gem5 接入共享 tracker；加入 EP `SConscript`。 |
| `gem5/src/mem/ruby/protocol/chi/ep/EPBackend.hh/.cc` | 顺序准入、CPU 返回与本地发布分离、Clear/permission/publication/atomic 子责任、非集合 fence、独立 Home 退休控制、命中 store 有界准入及动态注入入口。 |
| `gem5/src/mem/ruby/protocol/chi/ep/UBAdapter.hh/.cc` | 稳定身份重试、完整 Home 路由 ACK 键、HA/Atomic Home 确认、乱序结果水位、reservation release ACK 回调、可靠 fence 和恢复通道。 |
| `gem5/src/mem/ruby/protocol/chi/ep/EPSNFController.hh/.cc` | CHI 顺序身份捕获、DBID 前队列准入、真实下游 store/publication 子事务绑定与完成。 |
| `gem5/src/mem/ruby/protocol/chi/ep/EPRNFController.hh/.cc` | 升级身份传播、Done ACK 等待及避免需求阻塞恢复通道。 |
| `gem5/src/mem/ruby/protocol/chi/ep/M9SelfTest.cc` | fence 枚举、布局与 ABI 静态检查。 |
| `gem5/src/arch/arm/isa/formats/aarch64.isa`、`isa/insts/misc64.isa`、`isa/templates/misc64.isa` | DMB/DSB immediate 保留，真实异步 outer fence 指令入口，DSB 与既有 DVM/TLBI 完成合流。 |
| `gem5/src/arch/arm/isa/insts/amo64.isa`、`arch/arm/mmu.cc` | 原子 acquire/release 属性及 DSM split/wide shareability 配置接线。 |
| `gem5/src/mem/request.hh` | clone/reset 保留顺序身份与 fence 属性；修正 CPU acquire 请求标志读取；记录 squash/代次信息。 |
| `gem5/src/cpu/exec_context.hh`、`cpu/simple/timing.cc` | TimingSimple 异步 fence、等待响应生命周期和实际退休入口。 |
| `gem5/src/cpu/o3/{dyn_inst.hh,dyn_inst.cc,lsq.cc,lsq_unit.cc,commit.cc,cpu.hh,cpu.cc,thread_context.hh,thread_context.cc}` | LDAR 严格顺序重放入口、SC/LL 代次校验、squash 身份、post-SVC drain 边界及迁移前端刷新；未完成 gem5 构建验证。 |
| `gem5/src/cpu/{thread_context.hh,thread_context.cc,simple_thread.cc}` | 真实 suspend/halt/takeover 生命周期清 monitor 和推进代次。 |
| `gem5/src/cpu/{BaseCPU.py,base.hh,base.cc}` | 实际 ThreadContext 暂停/恢复、受控 LL 返回、保留物理端口的上下文迁移及控制状态。 |
| `gem5/src/arch/arm/linux/se_workload.cc` | 注册 syscall438 控制 ABI；保留 437；注入调用真实 EP API，不支持时返回错误。 |
| `gem5/src/mem/ruby/system/{Sequencer.hh,Sequencer.cc,Sequencer.py}` | hit/miss 前顺序登记、真实 Final 发布回调、drain 等待 release ACK、代次隔离、真实控制证据及显式物理 CPU 映射。 |
| `gem5/src/mem/ruby/slicc_interface/{RubyRequest.hh,RubySlicc_Util.hh}`、`protocol/RubySlicc_Types.sm` | Request→Ruby→CHI 顺序身份贯通。 |
| `gem5/src/mem/ruby/protocol/chi/{CHI-msg.sm,CHI-cache.sm,CHI-cache-actions.sm,CHI-cache-funcs.sm}` | TBE/order 属性、下游身份传播和 CPU 侧 Final 发布接线；snoop/proxy 路径仍有未闭合项。 |
| `modules/ubiomodule/{UBCCController.hh,UBCCController.cc,ubio_types.hh,ubio_main.cc}` | Home 有界责任表、真实 Clear/升级/持久化/结果 ACK 终结、普通 fence 路由、非排序退休、注入与 Home/transport 快照；保留 Batch-RS WAITING_CLEAR。 |
| `modules/hamodule/{HAController.hh,HAController.cc}` | HA 同等 cut/InstallAck/publication/atomic ACK 责任与 fence 处理。 |
| `tools/outer_order_reference_test.cc`（新增） | 多 Home holes、命中发布责任、RCsc、域/LD-ST、独立线并行、有界准入、迟到 ACK/代次退休及 CAS failure-order 参考历史，实际执行通过。 |
| `tools/{ha_controller_reference_test.cc,capacity_waiter_liveness_test.cc,coherence_message_abi_test.cc}` | 新 Home/HA fence、迟到 Clear、重复/拒绝发送、退休/代次与 ABI 参考用例，实际执行通过。 |
| `tests/e2e/workloads/e2e_memory_order_common.h`（新增） | 显式 ARM 汇编窗口、runtime rounds/seed/domain/variant、真实角色、分块结果及 TC254/260–264 工作负载。 |
| `tests/e2e/workloads/e2e_tc254_monitor_lifecycle.c`（新增） | context/migration/drain/pending-LL；不以 CLREX 或 sched_yield 代替真实控制。 |
| `tests/e2e/workloads/e2e_tc256_mp.c`、`e2e_tc257_sb.c`、`e2e_tc258_lb.c`、`e2e_tc259_iriw.c`（新增） | MP/SB/LB/IRIW，8 个 split-ISH 加 2 个 wide-ISH 配置，IRIW 每拓扑四个实际执行角色。 |
| `tests/e2e/workloads/e2e_tc260_fence_completion.c`、`e2e_tc261_store_order.c`、`e2e_tc262_store_queue.c`、`e2e_tc263_cumulative_relay.c`、`e2e_tc264_fence_scope.c`（新增） | 完成/同址观察/背压/累计传播/域与非集合屏障工作负载；真实协议覆盖仍未验收。 |
| `tests/e2e/{test_e2e.py,verify.py,se_primitives_verify.py,run_multi.sh}`、`scripts/compile_workload.sh` | 整数编号注册、保留 TC255、runtime argv、预编译 ELF、真实 CPU 控制、域/角色 manifest、严格 verifier/watchdog 接入。 |
| `tests/e2e/{memory_order_verify.py,test_memory_order_verify.py}`（新增） | ARM 允许/禁止结果、迭代角色与因果证据检查、正负例；本轮测试失败，见下。 |
| `tests/e2e/litmus/`（新增，32 个 `.litmus` 及模型/白名单/作用域文件） | 固定 herdtools7 7.58 pin 与完整结果表；未运行官方模型，不能声明模型验证通过。 |
| `tests/e2e/{protocol_watchdog.py,test_protocol_watchdog.py}` | 5 秒采样、120 秒无逻辑进展终止、普通事务/fence/完整端点检查；32 个 watchdog 单元测试通过。 |
| `scripts/{phase1_herd_gate.sh,phase1_herd_gate.py}`（新增） | 同一官方 pin 的 source/archive 验证、Docker bootstrap、原始模型结果及只读远端 receipt 验证；bootstrap 本轮因非 root 阻断。 |
| `scripts/{build_m1.sh,phase1_build_epoch.py,phase1_artifacts.py}` | 单一构建 epoch、独立门禁、完整 SHA/源码冻结；本轮记录 0 次额外构建。 |
| `scripts/run_phase1_wrapup_matrix.py`、`tests/e2e/test_phase1_wrapup_matrix.py`、`scripts/test_phase1_scope_reference.py`（新增） | 558 配置/3,396 项 DAG、五正式种子、精确 48 回归、384 加权槽及 RAM 双准入、八逻辑分片、失败阻断与严格恢复身份。 |
| `tests/e2e/test_se_atomic_matrix.py` | 增加原 48 项合同断言；未扩大 M1/M2 仿真矩阵。 |
| `scripts/{phase1_remote_sweep.sh,phase1_resource_monitor.py,phase1_wrapup_report.py}`（新增） | 远端同步、只读产物、Docker 调度、实测 cgroup 资源及完整失败审计。 |

## 唯一统一构建的真实结果

- 容器：`phase1-wrapup-build-20261029`，镜像 `ubcc-dev:ubuntu20.04`。
- 调用一次 `bash scripts/build_m1.sh --jobs 24 --workload-jobs 8`；实际 gem5 workers16，workload/reference workers8。
- 构建门禁墙钟 **27.837 秒**；容器生命周期约29.57秒；退出码1。
- 总门禁 **166 PASS / 3 FAIL**；该数含编译子任务和汇总门禁，不是仿真 run 数。
- Native framework、ubio、networksim、barrier_manager：通过。
- **69/69 工作负载 ELF 编译通过**，含新 TC 的30个拓扑 ELF；反汇编和 SHA sidecar 已归档。
- **7/7 C++ 参考程序实际执行通过**。
- Python：atomic12、watchdog32、SE8、旧 matrix22、新 matrix19、scope4，合计 **97 个测试通过**。新 memory-order 模块运行33个测试，**37 个失败断言（含 subtests）、1 个 error**，不报全绿。

失败集：

| 门禁 | 原因与证据 |
|---|---|
| `gem5` | SLICC 输出 `build/ARM/mem/ruby/protocol/CHI/Types.hh` 时 `PermissionError: [Errno 13]`。容器继承镜像默认非 root 用户，已有生成文件不允许覆盖；在 C++ 编译/链接前停止。`gem5.log:42`。 |
| `model` | `Bootstrap needs root (or passwordless sudo) inside the Docker build epoch`；未安装/运行 herd，没有成功模型 receipt。`model.log:2`。 |
| `test_memory_order_verify` | `allowed_outcomes` 向 `full_cycle_covered` 传4个参数，`scope_reference.py` 函数仍只有3个参数；所有 litmus 判定路径因此被拒绝。`test_memory_order_verify.log:35–42,340–343`。 |

这些错误均保留原日志。没有重新构建，没有绕过失败门禁。

主要证据：

- `logs/phase1-wrapup-build-20261029.log`
- `build/m1/epoch-20261028-211238-8/`：容器使用 UTC，目录时间对应本地05:12:38。
- `build/m1/epoch.json`、`build/m1/SHA256SUMS`：223 个冻结产物。
- 冻结源码8,456个文件，SHA256：`d4594acf3a4374b901107cc9cfc50f4ca27868e905fd6aff58442d186c8f8bae`。
- 本地与远端最终源码/模型输入/产物哈希复核通过；哈希一致不代表失败构建可运行。

## 二进制 SHA256

| 产物 | SHA256 | 状态 |
|---|---|---|
| `build/ARM/gem5.opt` | `a0ffd3f6619b1fada451eee4d46f019818ae405e8aaa5c6d79c6a4e77bc184a2` | **旧 R2 二进制，本轮未成功更新，禁止作为新协议验收产物。** |
| `build/bin/ubio` | `70d89a31e29f052f1bf5a3dbfe0de3f9431d9f4af8ba0cc0f60a03d82c91bbff` | 本轮编译成功。 |
| `build/bin/networksim` | `94f3e65cb2ce20257611eab1cff2b4f80d7ef70e10b1a0f5af2ec6367d401b89` | 本轮编译成功。 |
| `build/bin/barrier_manager` | `ee203c5f325fd320f328bf5e009556887f6c05619772e5bc6a071719a8bd1a13` | 本轮编译成功，仅测试轮次同步，不是架构屏障。 |

## 远端实际执行情况

- 主机：`cgc@10.129.163.38` / node-6，512核，944GiB总内存、约919GiB可用，无swap。
- 同步到 `/mnt/data-xfs/cgc/cc-ep-remote/se-phase1`：源码、gem5源码与配置、scripts/tests/tools、framework archive、ZeroMQ、build/bin、build/ARM/gem5.opt、build/m1。
- 第一次同步遇到既有 root-owned thirdparty；第一次容器启动遇到既有 root-owned logs。仅用 Docker root 容器修复指定远端目录所有权后重试；没有执行额外编译。
- 调度容器：`phase1-wrapup-20261029-0512`；384 slots，jobs76上限；权重2n1s=5、8n1s=17、2n2s=7；实际 RAM 准入 **699GiB**（700GiB请求经80%cgroup限制下调）。
- 远端输出：**`/mnt/data-xfs/cgc/cc-ep-remote/se-phase1/logs/phase1-wrapup-20261029-0512`**。
- 完整3396项 manifest/结果落盘，**短门禁558 BLOCKED；正式2790 BLOCKED；回归48 BLOCKED**。共同原因：`unified build epoch gates failed`。完整逐项集合在 `results.json` / `results.csv` / `phase1-audit.json`。
- **实际 gem5/ubio/networksim 仿真子进程启动数0，正式 litmus 迭代数0；没有完成180M目标。**
- 调度入口墙钟2.099秒，资源采样器生命周期5.009秒，退出码1。资源样本2个，平均0.926核、最高采样1.206核、峰值内存0.1004GiB、CPU throttled0。没有仿真负载，不能宣称384槽利用率达标。
- 本地结果镜像：`logs/phase1-wrapup-20261029-0512-remote/`。

### Watchdog 统计

watchdog单元测试 **32/32通过**；远端仿真未启动，因此运行级watchdog **0启动、0 PASS、0超时终止**。不能写成“3396/3396 watchdog通过”。5秒采样/120秒停滞策略已接入但本轮没有运行级验证。

## 仍未完成的功能与证据

1. 新 gem5 未编译/链接成功，所有 CPU/ISA/Sequencer/CHI 改动未通过实际仿真验证。
2. 官方 pinned herd 未执行；当前结果表是待核对合同，不是已验证模型成绩。
3. 判定器 scope 接口存在确定性 TypeError。
4. TC260/264 的测量窗口/cut 与已完成前驱终态证明、真实 unrelated progress、DSB退休关联仍未完整对齐严格checker。
5. TC262 cache-hit store 准入已实现，但本地发布证明延时不是真实 DATA 包重排或 ACK 丢失；全命中 burst 的这两种覆盖没有实现，不能填非零计数。默认64容量实际可达性也未验证。
6. TC261 CPU→EP→Home 普通store历史、TC263实际reads-from/parent-acquire累计传播、TC264域/非集合目标集合的完整真实因果证据仍缺。
7. 静态复核还保留 snoop/proxy TBE 身份传播、retryable permission/upgrade旧尝试终态、Home transport/注入排空消费及迁移原LL身份/目的执行证据等未闭合项。

## 时间账与交付边界

- 本轮环境检查从本地03:51:41开始；05:20:15完成最后一轮冻结哈希核对，已测端到端墙钟 **1小时28分34秒**（不含随后报告整理）。
- 统一构建1次、额外构建0次；失败返工没有隐藏成“一遍通过”。
- 本轮只运行构建/参考/脚本门禁和远端失败DAG入口；**没有完成用户要求的完整并行 sweep，也没有达成 working code + real simulation results。**
- 不标记“Phase1收尾完成”。
