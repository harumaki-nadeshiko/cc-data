# Phase 1 继续收尾：修复、成功构建与真实失败结果（2026-10-29）

## 结论

**checker、herd 和编译阻塞已经修复，新 gem5 已成功链接并实际运行；Phase 1 验收未通过。**

本轮不是“只重建一次”：首次成功构建后的真实 smoke 暴露 O3 段错误和证据链错误，追加了三次修复构建，共四次 gem5 构建，全部编译/链接成功。没有隐藏返工，没有使用旧 R2 gem5 代替新产物。

最终本地 9 项 smoke：**2 PASS / 5 FAIL / 2 ERROR**。远端完整 DAG 启动后因短门禁真实失败停止：**0 PASS / 52 FAIL / 3344 BLOCKED**，其中实际启动69项，17项启动后中止、没有终态判定，不能算 FAIL 或 PASS。随后独立执行原精确48项回归：**9 PASS / 13 FAIL / 26 TIMEOUT**，48项全部取得运行收据。

短门禁558配置未通过，正式2790项未获授权；**100k正式litmus启动0项，正式迭代0**。不能声明完成全558短门禁、3396项扫表或180M目标。

没有 Git commit/push。未回退其他既有工作树改动。所有构建、参考程序、Python测试、herd、仿真和结果分析均在 `ubcc-dev:ubuntu20.04` 中执行。

## 已实施修复

1. `tests/e2e/litmus/scope_reference.py`：`full_cycle_covered` 增加可选 `location_nodes`；split-ISH 的覆盖判断同时纳入角色和实际位置端点。拒绝显式空位置映射，保留 LDAR RCsc、OSH/SY、wide-ISH 语义。
2. `scripts/test_phase1_scope_reference.py`：补充同节点角色访问跨节点内存位置等定向测试。原memory-order 33个方法的37个失败断言和1个error全部消除。
3. `scripts/phase1_herd_gate.py`：官方pinned模型在ISH/OSH全域查询中会输出 `Flag Assuming-common-inner-shareable-domain`。仅对这些精确程序接受这一官方标记；Loop、Undef、未知Flag仍拒绝。运行和只读receipt复核使用同一规则。没有改CAT、结果白名单或放松split-ISH门禁。
4. `gem5/src/cpu/o3/dyn_inst.hh/.cc`：初始化原始 `savedRequest`；fence完成时保留真实共享Request，退休时只消费该fence Request，避免无条件退休回调读取未初始化/已释放LSQ指针。首轮TC256–264日志实际复现的段错误栈为 `DynInst::retireOuterFence → Commit::commitInsts`。
5. `Sequencer.cc::outerFenceRetired`：只选择有dcache且绑定EPBackend的真实数据Sequencer；删除指令Sequencer产生的 `node=-1` 伪退休证据。
6. `EPBackend.cc`、`UBAdapter.cc`：将新增架构/队列/最终端点证据中的 `%zu` 改成gem5格式化器支持的 `%lu`，消除 `pending=<bad format>u` 等无法解析的真实输出。旧诊断消息中的 `%zu` 未做范围外统一重写。
7. `EPBackend.cc::cancelOuterAccess`、`protocol_watchdog.py`：输出并消费精确CPU取消终态。取消CPU调用不代表publication完成；pending-publication子责任继续等待真实完成，直接取消只终结自己的local child；取消不刷新业务进度。
8. `tests/e2e/run_multi.sh`：将watchdog最终检查移到UBIO/Home quiesce和真实子进程回收之后，避免gem5退出后立即停止造成缺Home最终快照。
9. `scripts/run_phase1_wrapup_matrix.py`：SIGKILL后轮询精确PID最多5秒，等待异步线程退出；不把刚收到SIGKILL、短暂显示R状态的进程误报为幸存者。新增回归测试通过。
10. `scripts/phase1_recheck_gates.py`：新增不编译的checker/model复核入口；保留原始失败epoch与日志，验证编译输入和既有二进制不变，重跑独立验证门禁后冻结新收据。运行脚本/checker修复不冒充新的C++构建。

## herd：选择实际执行，不跳过

- root容器执行（`-u 0`），固定herdtools7 **7.58**、commit `1ca343e16a2038e406d1ac674e7e3a1b722b36c7`。
- 首次root容器因镜像回环代理 `127.0.0.1:19973` 不可达而apt失败；改为root + host网络，完成固定OCaml/opam工具链和herd构建。
- 官方archive运输证明未通过后，脚本自动改走同一官方Git commit/tree，未替换版本/模型。
- **32/32精确程序完整结果集与冻结表匹配**；receipt包含源树、CAT依赖闭包、二进制、原始stdout/stderr和程序哈希。
- `build/m1/litmus/model-verification.json` 为 VERIFIED。split-ISH作用域仍明确为独立scope参考及TC264证据门禁，不能用stock CAT假装已经验证。
- herd二进制SHA256：`d91caf1add9c270a4db8fb4c43f38cfc50f58007cae43b23ebdd51ac7831f0f7`。

## 构建与自验

| 本轮构建 | gem5门禁耗时 | 结果 |
|---|---:|---|
| `epoch-20261028-212743-9` | 640.519s | 编译/链接PASS；当时model代理失败且checker修复期间源码发生变化，整体epoch FAIL |
| `epoch-20261028-214822-9` | 109.873s | O3 Request生命周期修复，整体PASS |
| `epoch-20261028-215550-9` | 49.335s | 退休端点与数字格式修复，整体PASS |
| `epoch-20261028-220336-9` | 74.222s | 取消终态修复；gem5 PASS，构建期间运行脚本修改导致source_unchanged FAIL；随后仅重跑验证，不再编译 |

容器UTC日期为10月28日，对应本地10月29日。最终收据 `build/m1/recheck-20261028-222431/epoch.json`：**169个门禁PASS**。这不是169项仿真。

- 69/69 workload ELF编译、反汇编、SHA sidecar通过。
- 7/7 C++参考程序实际执行通过。
- Python合计 **135方法通过**：atomic12、watchdog34、SE8、旧matrix22、memory-order34、新matrix20、scope5。
- 最新epoch SHA256：`a104c23e3d676fdc519b8ad7037aba4e8377fa6911e5fb0cf182dd2392f5e5e3`。
- 最新冻结源码SHA256：`90f016868734a4940587dab61ac47180547357c40a14813ec71edd396f94fb60`。
- 一次checker复核因宿主根分区满导致容器`/tmp`无法创建测试临时目录失败，使用Docker tmpfs `/tmp` 后重跑全过。删除本轮已停止构建容器释放其可写层，未删除其他任务容器；构建/模型/测试日志均在工作区保留。
- 完成本轮后通过Docker root恢复 `build/ARM` 属主为1031:1031；未遗留本轮新建root-owned ARM产物。

### 最终二进制SHA256（本地/远端一致）

| 产物 | SHA256 |
|---|---|
| `build/ARM/gem5.opt` | `a17b188f74254e5dc436b6bd65692d06d937b25d71b7094565be43d1c0eaea0a` |
| `build/bin/ubio` | `70d89a31e29f052f1bf5a3dbfe0de3f9431d9f4af8ba0cc0f60a03d82c91bbff` |
| `build/bin/networksim` | `94f3e65cb2ce20257611eab1cff2b4f80d7ef70e10b1a0f5af2ec6367d401b89` |
| `build/bin/barrier_manager` | `ee203c5f325fd320f328bf5e009556887f6c05619772e5bc6a071719a8bd1a13` |

## 最终本地smoke

目录：`logs/phase1-repair-local-smoke-v4-20261029/`。全部2n1s、optimized、10轮，使用同一冻结新gem5；墙钟 **433.516s**。

| TC/variant | 结果 | 原始原因 |
|---|---|---|
| 256/ar | ERROR | 180s冻结墙钟到期；SIGKILL后立即检查误报幸存者，已补有界退出轮询，但未用新脚本重跑本项 |
| 257/dmb-osh | **PASS** | 10/10迭代、架构结果、模型receipt、完整端点排空、真实子进程退出及watchdog全部PASS |
| 258/relaxed | ERROR | 同256，未取得完整终态 |
| 259/dmb-sy | **PASS** | 10/10迭代、四实际角色、严格verifier和watchdog全部PASS |
| 260/dsb-osh | FAIL | 退出仍有7个CPU调用及9个transaction责任未终结 |
| 261/store-order | FAIL | `missing actual same-value architecture stores`；watchdog PASS不等于store历史通过 |
| 262/queue-capacity | FAIL | summary缺少 `independentProgress`，不伪造覆盖；watchdog PASS |
| 263/release-relay | FAIL | `missing/extra cumulative causal histories`；watchdog PASS |
| 264/split-ISH | FAIL | node1的Home/EP/CPU/Node最终退出快照缺失 |

watchdog：9启动、5 PASS、1 protocol-stall、1 observation-fail、2只保留RUNNING。业务完成计数总1499，不以tick增长宣称通过。

前三轮诊断目录 `phase1-repair-local-smoke[-v2/-v3]-20261029` 保留。它们包含修复前段错误、格式/身份失败和被后续修复取代的中止记录，不计最终smoke通过数。

## 远端同步与并行扫表

目标：`cgc@10.129.163.38:/mnt/data-xfs/cgc/cc-ep-remote/se-phase1`。源码、gem5源码配置、framework、thirdparty、scripts/tests/tools、build/bin、build/ARM/gem5.opt、完整build/m1已同步；最终源码/二进制/模型哈希复核PASS。没有远端隐式编译。

主扫表：`logs/phase1-repair-final-sweep-20261029/`。

- 完整558配置/3396项manifest落盘。
- 权重：2n1s=5、8n1s=17、2n2s=7；384槽、jobs上限76、RAM准入699GiB。
- **峰值384槽，未超384；峰值29并行run、准入RAM560GiB**。
- 资源实测705样本、5s采样；平均354.553核、最高5s样本384.306核（采样边界值，容器配额384）、峰值内存503.858GiB；累计CPU throttled约38613.090s（cgroup跨核累计，不是墙钟）。
- 主DAG实际运行墙钟 **3518.051s（58分38.051秒）**；资源采样生命周期3525.434s。
- 实际启动69项。停止前41项已有逐项result，另11项由真实FAIL watchdog/runner退出摘要恢复FAIL；17项虽启动但无终态，恢复为BLOCKED并明确标注 `started; aborted before a terminal verdict`。没有把中止项补成仿真FAIL。
- 短门禁出现确定失败后停止本轮；精确PID枚举和停止前后进程快照保留。未运行的项全部BLOCKED。完整失败集合：`results.json`、`results.csv`、`phase1-audit.json`；本地镜像 `logs/phase1-repair-final-sweep-20261029-remote/compact-audit.json`。

### 远端主DAG计数

| 阶段 | PASS | FAIL | BLOCKED |
|---|---:|---:|---:|
| short 558 | 0 | 52 | 506 |
| formal 2790 | 0 | 0 | 2790 |
| DAG内regression48 | 0 | 0 | 48 |
| 合计3396 | **0** | **52** | **3344** |

52项实际失败集合按TC/拓扑聚合：TC254/8n1s 24项；TC260/8n1s 10项；TC260/2n2s 10项；TC264/8n1s 6项；TC264/2n2s 2项。逐项variant/arm/seed的完整集合以JSON为准，不以聚合替代逐项记录。

### 主扫表watchdog

69启动，69份收据；**1 PASS、8 FAIL_LIVENESS_STALL、4 FAIL_OBSERVATION、3 FAIL_PROTOCOL_STALL、53 RUNNING/未最终确认**。53不是PASS。策略固定5s/120s。可见失败包含120秒无逻辑进展、真实责任超时及缺端点退出；tick/重试继续增长未放行。

主调度存在严重尾部回收/审计吞吐问题：部分runner已写失败摘要，result迟迟未落盘；最后1712秒时刻的scheduler遥测此后未更新，不能拿这份旧遥测的98.86%利用率代表全场。最终使用原始cgroup资源采样报告，不伪称全场槽利用率达标。

## 同一新二进制独立48回归（实际跑完）

目录：远端 `logs/phase1-repair-regression48-20261029/`，本地 `logs/phase1-repair-regression48-20261029-remote/`。原 `r2_fix_retest.gate(1000)` 精确48项、没有扩大矩阵，使用本轮最新退出轮询脚本。**9 PASS / 13 FAIL / 26 TIMEOUT / 0 ERROR / 0 BLOCKED**；墙钟 **742.797s（12分22.797秒）**，最终哈希PASS。

| TC | PASS | FAIL | TIMEOUT |
|---|---:|---:|---:|
| 241 | 0 | 0 | 6 |
| 242 | 0 | 5 | 1 |
| 246 | 0 | 0 | 12 |
| 249 | 3 | 3 | 0 |
| 250 | 0 | 0 | 3 |
| 251 | 0 | 0 | 3 |
| 252 | 2 | 0 | 1 |
| 253 | 3 | 3 | 0 |
| 255 | 1 | 2 | 0 |

通过项：TC249/253三臂legacy各3，TC252 vanilla/optimized legacy共2，TC255 ha-vi legacy共1。其余39项失败/超时的精确item_id在 `audit.json::failing_set`，完整reason和模式在 `results.json`。

回归watchdog：48启动、9 PASS、14 protocol-stall、25只保留RUNNING。某TIMEOUT项此前watchdog已失败，因此watchdog失败14与最终FAIL13不是一一对应。明确残留包括 `result_ack_streams=1`、`pending_requests=1999`，没有把ACK/replay状态当作无害占用忽略。

回归峰值48个run、360加权槽，低于384；平均275.187核、峰值内存67.403GiB。资源生命周期746.058s。辅助回归脚本容器退出0只说明脚本完整产出，不表示48项通过；最终判定以9/13/26结果为准。

若仅按不同阶段汇总，short+formal+独立regression共3396个目标位置：**9 PASS / 65 FAIL / 26 TIMEOUT / 3296 BLOCKED**。这是两个独立执行阶段的汇总，不冒充一轮完整3396扫表。

## 仍失败的根因与交付边界

1. TC254真实控制在TimingSimple cold阶段执行drain后提前activate，下一次DrainManager resume触发 `TimingSimpleCPU::drainResume: !fetchEvent.scheduled()` 断言。未修复、未降低为skip。
2. HA TC260首次带顺序身份的写permission被Home以InvalidArgument拒绝（`Sequencer.cc:731`）；未用忽略状态或伪ACK绕过。
3. TC260部分事务/本地publication取消终态仍未闭合；即便Home已空，CPU/子责任不清不能PASS。
4. TC261缺真实ARCH/ENQUEUE/APPLY store序列，TC263缺真实reads-from/parentAcquire与对齐时钟历史。既有实现不满足严格checker，不伪造日志。
5. TC262缺独立进展字段和真实data-reorder/ack-loss覆盖；没有填非零计数冒充注入。
6. TC264部分节点退出不完整；完整作用域/非集合fence证据未验收。
7. 新ACK/replay退休路径导致旧token回归退出残留；26项达到冻结墙钟。48回归未通过，正式litmus不得解锁。
8. 主扫表未完成所有558短配置；正式100k未执行。后续需要先修上述运行时与证据责任，再重建/短门禁/48回归，通过后才允许正式运行。

从本轮首次构建容器启动到48回归结束，已测执行窗口 **6940.132s（1小时55分40.132秒）**，不含前置代码检查和本文整理。实际本轮构建4次，不写成一次完成。
