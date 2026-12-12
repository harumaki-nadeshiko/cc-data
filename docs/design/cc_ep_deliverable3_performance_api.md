# UBCC 性能验收与集成接口说明

## 目录

<!-- WORD_TOC -->

<!-- PAGEBREAK -->

## 术语与缩略语

| 术语 | 说明 | 术语 | 说明 |
| --- | --- | --- | --- |
| UBCC 方案 | 由 Outer 一致性层、Home UBCC 控制器、分层目录和 EP 边界组成的跨节点一致性体系结构 | spill-noopt | 使用 H64 Backstore 且关闭时延优化 |
| UBCC 控制器 | 维护全局目录、串行化同址事务并执行权限仲裁的控制器组件 | optimized | 使用 Backstore 并启用时延优化的 profile |
| Home UBCC 控制器 | 由地址映射选定、负责该地址全局目录和事务提交的 UBCC 控制器实例 | naive | 不使用 Backstore 容量扩展和时延优化的基线 profile |
| HA-VI | 指标 3 使用的 VI 协议可执行参考模型 | 单向完成语义 | 根操作不以同步 ClearResp 作为完成条件的语义 |
| Profile | 一组固定的目录策略与协议优化配置 | 完成边界 | 根操作开始和结束时刻的共同定义 |
| ResidentDir | SRAM 驻留目录 | H64 Backstore | 位于 metadata DRAM、保存冷目录元数据的 64 B bucket 哈希表 |
| 等效追踪容量 | ResidentDir 与持久化 Backstore 元数据的去重覆盖量 | ubsim | 组织仿真模块装载、运行与集成的框架 |
| epoch / reqId | 同址事务世代 / 具体请求编号 | G_I/G_S/G_E/G_M | 全局目录的 I/S/E/M 稳定状态 |
| EP-RNF / EP-SNF | Outer snoop 端点 / 节点内服务请求接入端点 | UBAdapter / EPBackend | 消息适配与事务关联组件 / 跨域身份与完成协调后端 |
| Clear / ClearAck | requester 本地完成后的提交确认 / Home 应答 | LOSS/DELAY/DUP/REORDER | 四类传输故障；对象、结构、并发和拓扑为覆盖维度 |
| 应用实例 | 一个独立的执行/访存实例，每个 worker 一个 | 预置热点行 | 该应用实例在压力阶段前预置的热点行 |

<!-- PAGEBREAK -->

## 1. 执行摘要

### 1.1 三项指标结论

UBCC 的性能评价包括容量效率、适用场景端到端时延和 HA-VI 方案的配对比较。三项指标的核验集合分别为：指标 1 采用 CAP1 + APP1–APP6 × 五种拓扑（3N1S、3N2S、8N1S、8N2S、16N1S）× P175/P200；指标 2 采用 LAT1–LAT7 + APP1–APP6；指标 3 采用 8个场景 × 5种拓扑 × 3种压力配对矩阵。

| 指标 | 验收门槛 | 已核验结果 | 结果范围 |
| --- | --- | --- | --- |
| 指标 1：等效追踪容量 | ≥ 1.500× | CAP1 1.515×；APP1–APP6 1.620–1.853× | CAP1 与 APP1–APP6 |
| 指标 1：附加时延 | < 50.000 cycle | CAP1 21.070 cycle；APP1–APP6 均值为 47.052 cycle | CAP1 与 APP1–APP6 |
| 指标 2：适用场景等权平均降幅 | ≥ 10.000% | LAT1–LAT7 64.759%；APP1–APP6 服务阶段为 37.501%–54.104% | LAT1–LAT7 与 APP1–APP6 |
| 指标 3：UBCC 相对 HA-VI | 全矩阵等权 UBCC 平均时延更低 | 15 个拓扑/压力测试对全部满足 | Read–Catalog 8 场景 × 5 拓扑 × 3 压力 |

指标 1 的 APP1–APP6 覆盖五种拓扑 × P175/P200，容量 Mean 为 1.795×，附加时延 Mean 为 47.052 cycle；APP2（77.848 cycle）、APP4（51.590 cycle）的合并附加时延超过 50 cycle。指标 2 的 APP1–APP6 取服务阶段（service）。

### 1.2 正确性门禁

性能结论以正确性验证为前提：

| 验证矩阵 | 规模 | 结果 |
| --- | --- | --- |
| 指标 1/2 profile 矩阵 | 78 项 | 78/78 通过 |
| 指标 3 配对矩阵 | 240 次仿真运行 | 240/240 通过 |
| 正确性测试(TC1~119) | 84 项 | 84/84 通过 |
| LOSS/DELAY/DUP/REORDER 故障测试 | 52 项 | 52/52 通过 |

## 2. 验收方法

### 2.1 基线方案与 UBCC 方案的行为

两种方案使用相同的处理器、缓存层级、工作负载与完成边界，差别在于目录容量组织及由此决定的协议行为。

**基线方案（naive）**：全局目录固定在片上 SRAM（ResidentDir）；容量满时在 ResidentDir 内替换/逐出条目，被替换行的目录关系随之丢失，之后访问该行需重新建立全局关系（Recall/Invalidate 已有副本后重新授权），并承担重新建立的时延与流量；不启用 Bloom 过滤与 H64 冷元数据后备，也不启用 silent-upgrade 与 batch read-shared。

**UBCC 方案（spill-noopt / optimized）**：在相同 512 KiB 片上预算下，目录分为**热 ResidentDir + 冷 H64 Backstore** 两层；容量溢出时把**冷目录元数据**换入 H64（只迁元数据、不丢行关系），再次访问时按需换入；Bloom 过滤负命中、GroupIndex 定位分组。optimized 在此之上启用 **silent-upgrade**（唯一干净副本本地完成写升级、不产生全局事务）与 **batch read-shared**（同址多读合并授权）。

因此 baseline 的容量溢出代价是“丢失并重建全局关系”，UBCC 的容量扩展代价是“元数据的换出/换入”，热点行关系得以保留；指标 1 度量两类方案的等效追踪容量与目录溢出附加时延差异，指标 2 度量该差异在应用场景下的时延收益。

![图 2-1 naive 与 UBCC 的目录容量行为](figures/ubcc-naive-vs-ubcc-v3_6.png){width=15.5cm}

图 2-1　naive 在 ResidentDir 满载后替换条目并重建全局关系；UBCC 将冷目录元数据换入 H64 Backstore，借助 Bloom 与 GroupIndex 定位，保留热点关系并按需换回。

| 配置维度 | naive | spill-noopt（noopt） | optimized（opt） |
| --- | --- | --- | --- |
| 片上目录预算 | 512 KiB | 512 KiB | 512 KiB |
| ResidentDir 物理容量 | 65,536 条 | 57,344 条 | 57,344 条 |
| Bloom 与 GroupIndex | 不启用 Bloom；4 KiB GroupIndex | 60 KiB 分组 Bloom；4 KiB GroupIndex | 与 spill-noopt 相同 |
| 容量溢出策略 | 在 ResidentDir 内选择替换条目 | 冷目录元数据迁移至 H64 Backstore | 与 spill-noopt 相同 |
| H64 Backstore | 不用于容量扩展 | 启用 lookup、upsert、erase 和按需换入 | 与 spill-noopt 相同 |
| 本地 silent upgrade | 关闭 | 关闭 | 开启 |
| batch read-shared | 关闭 | 关闭 | 开启 |
| direct forwarding | 关闭 | 关闭 | 关闭 |
| 指标 1 职责 | 容量分母 | 容量分子和 spill-512K 时延角色 | - |
| 指标 2 职责 | 时延基线 | 容量机制观察 | 与 naive 形成应用时延比较 |

指标 1 附加时延使用独立的参考角色：

| 角色 | 片上目录预算 | ResidentDir 容量 | 用途 |
| --- | --- | --- | --- |
| spill-512K | 512 KiB | 57,344 条 | 有目录溢出的被测侧 |
| spill-IdealDir | 2 MiB（实验） | 131,072 条 | 保持 spill-noopt 协议设置，提供无溢出的参考路径 |

### 2.2 仿真拓扑与共同配置

本文使用 NnSs 描述逻辑仿真拓扑，其中 N 表示参与跨节点一致性的协议节点数，S 表示每个节点包含的 Socket 数。例如，8N1S 表示 8 个协议节点、每节点 1 个 Socket；8N2S 表示 8 个协议节点、每节点 2 个 Socket。

Pxxx 表示压力档位，含义随指标而不同：指标 1/2 使用 P175/P200，表示目录目标压力为片上目录容量的 175%/200%；指标 3 使用 P0/P50/P100，表示 L3 压力为 0%/50%/100%。不同指标的压力含义不同，比较只在同一指标内进行。

每个协议节点包含处理器与缓存层级、节点内 HN-F，以及连接 Inner CHI 域和 Outer 一致性层的 EP。地址映射为每条缓存行选择 Home 节点和 Home Socket；Home UBCC 控制器负责全局目录查询、owner/sharer 仲裁和目录提交。requester、Home 与数据 owner 可以位于不同节点，跨节点请求、数据、失效和确认均按 node/socket 身份路由。

各对照实验使用相同的处理器模型、缓存配置、workload 输入、逻辑拓扑和根操作完成边界。 拓扑规模变化时，各 testcase 保持其参与者角色、地址映射和发布事件定义。

| 结果范围 | 指标用例 | 拓扑 | 主要作用 |
| --- | --- | --- | --- |
| 指标 1 基础项 | CAP1 | 8N1S | Home 目录服务、catalog 扫描与写权限升级 |
| 指标 2 核心项 | LAT1–LAT6 | 3N1S | owner、sharer、新 requester 与验证者分工 |
| 指标 2 catalog | LAT7 | 2N1S | catalog 提供者与 read-mostly 执行者 |
| 机制与容量支撑 | TC120–TC132、LAT1–LAT6 | 主要为 3N1S | 共享、所有权迁移、换入换出与恢复；与核心计分共用同一批次（同一用例可在计分集与支撑集承担不同职责） |
| 多节点支撑 | TC133 | 8N1S | 多 reader 共享与压力后复用 |
| 多 Socket 支撑 | TC134 | 8N2S | 16 个应用实例和跨 Socket 窗口复用 |
| 指标 1 扩展项 | APP1–APP6 | 五种拓扑 × P175/P200 | 容量及附加时延 |
| 指标 2 服务项 | APP1–APP6 | 3N1S、8N1S、16N1S × P175/P200 | service；不计完整 episode |
| 指标 3 | Read–Catalog | 3N1S、3N2S、8N1S、8N2S、16N1S | UBCC 与 HA-VI 配对比较 |

其中 catalog 指以全局目录/元数据（ResidentDir/H64 中的目录元数据，而非应用数据）为访问对象的批处理模式：访问分散、复用率低、批量发起，用于检验目录容量与查询路径；LAT7 与指标 3 的 Catalog 场景即此类访问。

### 2.3 指标 1 口径：CAP1 + APP1–APP6 × 五拓扑

指标 1 的完整测试集合为 CAP1，以及 APP1–APP6 在 3N1S、3N2S、8N1S、8N2S、16N1S × P175/P200 下的扩展矩阵。两部分共同构成指标 1 的完整集合。

### 2.3.1 等效追踪容量

对于指标1的测量，相同片上预算下，naive 提供容量分母，spill-noopt 通过 ResidentDir 与 H64 Backstore 扩展有效覆盖。按缓存行地址去重，避免重复计数：

```text
C_effective = count(union(ResidentDir_live, Backstore_persisted_live))
capacity_ratio = C_effective_spill / C_effective_naive
```

CAP1 的容量为 99,293 / 65,536 = 1.515×。扩展矩阵使用已有计数口径 `max(spill ResidentDir capacity, Home0/socket0 H64 exact live) / naive capacity`。每个场景对五拓扑 × 两压力的容量比求几何平均，六个 APP 再求几何平均；Mean 为 1.795×。容量门槛为 1.500×。

### 2.3.2 目录溢出附加时延

两侧均保持 spill-noopt 协议策略：spill-512K 为有溢出角色，spill-IdealDir 为无溢出参考角色。CAP1 的参考使用 2 MiB 实验预算、131,072 条 ResidentDir。只统计已经发布完成事件的 Outer 根操作。

```text
delta_outer(r) = mean_outer(spill-512K, r)
                 - mean_outer(spill-IdealDir, r)
delta_CAP1 = mean([delta_outer(r) for r in [0, 1, 2]])
```

CAP1 三对、共六次运行的等权结果为 21.070 cycle。扩展矩阵每个配置先合并各进程 completed Outer 事件，再计算两角色均值差；每个场景对十个测试配置求算术平均，六个 APP 再求算术平均，Mean 为 47.052 cycle。低于 50 cycle 的指标要求。

### 2.3.3 分组报告与资格边界

| 结果组 | 容量 | 附加时延 | 说明 |
| --- | --- | --- | --- |
| CAP1 | 1.515× | 21.070 cycle | 三次重复配对 |
| APP1–APP6 × 五拓扑 × 两压力 | GM 1.795× | AM 47.052 cycle | 六个 APP 的合并 Mean |

### 2.4 指标 2 口径：LAT1–LAT7 + APP1–APP6（service latency）

指标 2 固定包含两个结果组。第一组为 LAT1–LAT7，比较 optimized 与 naive，naive 均值不低于 1,000 cycle 的场景进入等权平均。LAT6 仍属于测试集合，但因 238.418 cycle 低于门槛，作为中性控制项，不进入该组聚合。LAT4 的负降幅完整保留，体现了 UBCC 方案在写密集场景下的性能特征。

第二组为 APP1–APP6 的服务阶段 service，在 3N1S、8N1S、16N1S 和 P175/P200 内，对 naive/spill-noopt 配置分别计算业务操作平均时延。先在每个坐标计算百分比降幅，再对该组拓扑和两档压力等权汇总。

```text
reduction_percent = 100 * (1 - compared_cycle_per_op / naive_cycle_per_op)
group_reduction = mean(per_case_reduction_percent)
```

第一组比较对象为 optimized/naive，等权降幅 64.759%；第二组比较对象为 spill-noopt/naive，六个 APP 的两压力等权降幅依次为 44.332%、48.743%、37.501%、42.314%、46.940%、54.104%，均超过 10% 参考门槛。

### 2.5 指标 3 口径：全矩阵等权

采用固定 256 KiB L3，五种拓扑 × P0/P50/P100 × 八场景，共 120 对、240 次运行。先求两方案各自的绝对时延均值，再计算降幅。HotKey 主值采用固定 2/3 读 + 1/3 写；ProdCons 为服务主值，Token 为交接端到端，Catalog 为批处理端到端。辅助事件不增加权重。

### 2.6 完成边界

所有比较遵循发布事件原则：只统计满足正式完成条件并已经发布完成事件的根操作。开始点为 workload 发起目标操作，结束点为数据和权限满足该 workload 的可观察完成条件。其中，指标 2 的 APP1–APP6 明确以已完成的业务 service 为计时边界。service 只包含业务操作及其 completion barrier，不包含逐批压力写入与压力阶段屏障，因而直接度量应用可见的服务路径；完整 episode 覆盖准备、压力写入和同步屏障，作为测试矩阵表格文档的支撑观测单独报告。这样的边界保留了业务访问的真实复用收益：热目录关系和已建立权限在 service 内被重复使用，而压力构造成本由 episode 观测承载。

三项指标的绝对时延统一以 2 GHz 处理器的 cycle 数（1 cycle = 0.5 ns @ 2 GHz）展示；每操作与完整场景分别使用 cycle/op、cycle/场景（其中指标 2 的 APP1–APP6 服务阶段绝对时延以 ns/op 报告），完成边界与分母保持不变，时基及换算规则见附录 A。

### 2.7 运行环境与依赖版本

下表记录交付实验的运行环境与依赖版本；逻辑仿真拓扑另见 §2.2，文档生成容器不替代该实验环境。

| 项目 | 版本或配置 |
|---|---|
| 操作系统 | openEuler 24.03 |
| kernel | 6.6.0-132.0.0.111.oe2403sp3.aarch64 |
| CPU | Kunpeng 920 7270z ×2 |
| gcc | 12.3.1 |
| g++ | 12.3.1 |
| make | 4.4.1 |
| cmake | 3.27.9 |
| python | 3.11.6 |
| libzmq | 4.3.4 |
| fmt | 9.1.0 |
| spdlog | 1.11.0 |
| pip 包 | 与 ubsim 要求相同 |
| ubsim commit | `35b0abee173b9706d980be9b8f0a0fa1114f48ef` |

### 2.8 仿真延迟参数配置

本节给出仿真中各部件之间延迟的实际配置值。时延以 2 GHz 处理器 cycle 表示（1 cycle = 0.5 ns）；gem5/Outer 以 ps 记录的时间除以 500 换算为 cycle；guest 计数 CNTVCT 频率为 25,165,824 Hz（约 79.473 cycle/tick）。

- 缓存与 NoC（cycle）：L1D tag/data = 1/2；L2 tag/data = 2/6；HN-F（L3）tag/data = 4/10；NoC router/router_link/node_link latency 各 1；CPU→HN-F 典型 2 跳。
- 内存侧：SN-F→MemCtrl 出向延迟 88 cycle；SN-F 完成入队 response/data latency = 2/1 cycle；DDR4_2400 tRCD = tCL = 13.75 ns。
- 跨 socket NoC 额外延迟 Δ_noc = 10 ns。
- 进程间通信：ZMQ linkLatency = syncInterval = 2.5 ns；nsim 链路延迟 cross-node = 410 ns、cross-socket = 220 ns。
- ubio 后备存储读延迟 = 68 ns（在 `hostIssueBackstoreRead` 以延迟回调注入，替代同步返回）。

据此，各类端到端访存路径的实际配置时延为：core→片上 L3 命中 ≈ 14.5 ns；core→本地 DRAM = 100 ns、同节点跨 socket DRAM = 110 ns；core→DSM DRAM（同 socket / 同节点跨 socket）= 100 ns / 110 ns；UBIO↔UBIO 一跳 = 跨节点 415 ns、同节点跨 socket 225 ns。

## 3. 指标 1：CAP1 与 APP1–APP6 的容量及附加时延

本章完整覆盖 CAP1 + APP1–APP6 × 五种拓扑 × P175/P200；§3.1–3.2 解释 CAP1，§3.3 报告扩展组，§3.4 给出完整集合结论。

### 3.1 CAP1 配对结果

指标 1 的三个实验角色采用以下目录容量：

| 角色 | 片上目录预算 | ResidentDir 物理容量 | Backstore | 指标用途 |
| --- | --- | --- | --- | --- |
| naive | 512 KiB | 65,536 条 | 基线策略 | 容量分母 |
| spill-512K | 512 KiB | 57,344 条 | H64 | 容量分子和附加时延被测侧 |
| spill-IdealDir | 2 MiB 实验角色 | 131,072 条 | 无溢出参考 | 附加时延参考侧 |

spill-512K 的 ResidentDir 物理容量为 57,344 条；CAP1 结束时，ResidentDir 与 H64 Backstore 按地址去重后的有效覆盖达到 99,293 条，因此容量比为 99,293 / 65,536 = 1.515×。

| 子项 | 比较角色 | 配对结果 | 门槛 |
| --- | --- | --- | --- |
| 等效追踪容量 | spill / naive | 99,293 / 65,536 = 1.515× | ≥ 1.500× |
| Outer 附加时延 | spill-512K mean - spill-IdealDir mean | 21.070 cycle | < 50.000 cycle |

容量按 spill/naive 计算，其中 spill 为 512K 容量约束角色；时延按已完成 Outer 事件的 spill-512K 均值减去 spill-IdealDir 均值计算。

容量与附加时延均见上表，分别使用容量比与 cycle 表示。

### 3.2 CAP1 完成事件与容量解释

spill 的等效追踪容量达到 naive 的 1.515 倍，超过 1.5 倍门槛；该角色采用 512K 容量约束。容量扩展由 ResidentDir 与 Backstore 的分层管理实现，热点元数据保留在 SRAM 路径，冷元数据进入后备存储。

附加时延采用同为 spill-noopt 策略的两个角色隔离容量溢出成本：spill-512K 使用 512K 容量约束，spill-IdealDir 使用实验性超大 ResidentDir 作为无溢出的反事实基线。对每次实验全部已完成 Outer 事件求均值后作差，等权均值为 21.070 cycle。

CAP1 两个时延角色的全部可用发布事件统计如下；表中为每轮已完成 Outer 事件的统计值：

| 统计量 | spill-512K | spill-IdealDir |
| --- | --- | --- |
| 完成事件数／轮 | 111,182 | 111,184 |
| 均值（cycle） | 339.538 | 318.470 |
| P50（cycle） | 22.000 | 22.000 |
| P95（cycle） | 3,440.000 | 3,440.000 |
| P99（cycle） | 3,465.000 | 3,445.000 |
| 最大值（cycle） | 5,234.000 | 5,203.000 |
| ResidentDir 条目数 | 57,344 | 131,072 |

spill-512K 每轮观察到 186 次 Backstore found fill；该附加时延矩阵中的最大精确 live 覆盖为 99,291。容量计分矩阵使用的正式容量分子为 99,293，两组观测分别服务于容量和附加时延子项。 spill-IdealDir 不发生 Backstore fill。两角色的均值差为 21.070 cycle。

### 3.3 APP1–APP6 × 五拓扑 × P175/P200 结果

APP1–APP6 的三角色观测覆盖 175% 和 200% 两档目录目标压力，以及五种拓扑，共 60 个坐标、180 次运行。五种拓扑为 3N1S、3N2S、8N1S、8N2S、16N1S。P175/P200 表示目录目标压力；180 次为三角色矩阵规模，§1.2 的 78 项 profile 门禁按其独立集合报告。

容量与附加时延均**按场景合并**：每个场景内对五种拓扑 × 两档压力求合并值，容量用几何平均（GM），附加时延用算术平均（AM）。图 3-3 绘制六个 APP 的合并柱，并在末尾追加一根 **Mean** 柱（容量为六个 APP 的 GM，附加时延为六个 APP 的 AM）。

容量柱为 max(spill ResidentDir capacity, Home0/socket0 H64 exact live) / naive capacity， 以两者的最大值表示既定容量观测。Delta 为每个实验配置合并所有进程 completed Outer 事件后的均值差，单位为 cycle。参考线分别为 1.5× 以及 0、50 cycle。

| 用例 | 容量 GM | 附加时延 AM（cycle） |
| --- | --- | --- |
| APP1 | 1.843× | 29.936 |
| APP2 | 1.620× | 77.848 |
| APP3 | 1.853× | 39.606 |
| APP4 | 1.812× | 51.590 |
| APP5 | 1.849× | 37.794 |
| APP6 | 1.807× | 45.532 |
| Mean | 1.795× | 47.052 |

![图 3-3 指标 1 按场景合并的容量与附加时延（末柱为 Mean）](figures/ubcc-metric1-extension-matrix.png)

图 3-3　指标 1 按场景合并的容量与附加时延（cycle）；末柱为六个 APP 的 Mean（容量 GM、时延 AM），参考线 1.5× 与 50 cycle。

### 3.4 完整集合的结论

CAP1 的容量提升 51.509%，容量 1.515×、附加时延 21.070 cycle 均满足门槛。APP1–APP6 × 五拓扑 × P175/P200 的容量 Mean 为 1.795×，附加时延 Mean 为 47.052 cycle，也满足合并均值门槛。但 APP2/APP4 的附加时延分别为 77.848/51.590 cycle，超过 50 cycle。

## 4. 指标 2：LAT1–LAT7 与 APP1–APP6 服务阶段

本章测试集合固定为 LAT1–LAT7 + APP1–APP6（service）。前组保留 optimized/naive 及中性控制项，后组保留 service 的 spill-noopt/naive 观测；两组分别汇总。

### 4.1 LAT1–LAT7 场景结果

本节及图 4-1 比较 optimized 与 naive，覆盖指标 2 的 LAT1–LAT7 结果组；APP1–APP6 服务阶段结果在 §4.5 单列。

| 场景 | naive cycle/op | spill-noopt cycle/op | optimized cycle/op | optimized 降幅 |
| --- | --- | --- | --- | --- |
| LAT1 preserved sharer revisit | 4,688.898 | 79.472 | 79.472 | 98.305% |
| LAT2 preserved owner store | 4,768.372 | 158.946 | 158.946 | 96.667% |
| LAT3 new requester load | 4,768.372 | 3,576.278 | 3,576.278 | 25.000% |
| LAT4 dirty owner handoff | 4,768.372 | 5,404.154 | 5,404.154 | −13.333% |
| LAT5 mixed batch | 47,127.406 | 1,271.566 | 1,271.566 | 97.302% |
| LAT7 catalog batch | 8,265.178 | 1,271.566 | 1,271.566 | 84.615% |

LAT6 的 naive、spill-noopt 和 optimized 均值均为 238.418 cycle，低于 1,000 cycle 适用门槛， 因此作为低时延中性控制项，不进入指标 2 聚合。

六个适用场景按 case 等权聚合，LAT6 保留为中性控制项。

![图 4-1 指标 2 适用场景端到端时延](figures/ubcc-metric2-reductions.png)

图 4-1　适用场景 naive / optimized 时延比（对数轴）；虚线表示 10% reduction。聚合采用各 TC 百分比降幅的算术平均。

### 4.2 LAT1–LAT7 聚合结果

六个适用场景的等权算术平均降幅为 **64.759%**。

LAT4 展示了写密集负载下 dirty owner handoff 场景数据回收与权限迁移的机制权衡，其结果完整纳入等权平均。聚合结果仍显著超过 10% 门槛，说明 optimized profile 在适用场景集合中形成稳定的总体收益。

### 4.3 优势来源

指标 2 的主要收益来自：

- 已有目录关系的直接复用；

- 热点 owner 和 sharer 状态的保留；

- 批量场景下跨节点控制消息的摊薄；

- 分层目录减少容量替换与后续重建；

- 权限路径与数据路径按实际状态选择，避免不必要的全流程重建。

### 4.4 真实容量压力支撑结果

真实容量压力支撑集合 使用更大工作集和多节点拓扑，展示目录压力后状态复用的场景价值（各场景对应的开发编号见测试矩阵表格文档）：

| 场景与计量操作 | naive（cycle/op） | spill-noopt（cycle/op） | optimized（cycle/op） |
| --- | --- | --- | --- |
| 热点复用（96 次） | 8,792.878 | 3,720.920 | 3,720.920 |
| catalog 复用（8,192 次） | 519.752 | 508.626 | 510.216 |
| 独占升级（256 次） | 743,770.600 | 749,382.178 | 749,423.504 |
| 检查点恢复（8,192 次） | 3,872.712 | 5,401.770 | 5,402.566 |
| 图前沿复用（4,096 次） | 563.462 | 524.520 | 522.932 |
| 窗口复用（4,096 次） | 3,311.634 | 777.244 | 781.218 |

该表报告业务路径的归一化时延；包含准备、压力写入及同步的完整场景总耗时见测试矩阵表格文档。热点复用场景、窗口复用场景的完整场景降幅分别为 16.28%、20.37%，两项均按完整场景边界报告。

热点复用场景、图前沿复用场景 和 窗口复用场景 表明 UBCC 在目录压力后仍能保留有价值的热点元数据，收益在滑动窗口和高复用场景中最为突出。检查点恢复场景 负责验证脏数据恢复路径。

检查点恢复场景的恢复路径成本增加，CAP1 的独占升级也略有增加，展示了共享元数据复用、脏数据恢复和权限迁移各自的成本特征。

### 4.5 APP1–APP6：服务阶段 service 结果

APP1–APP6 分别模拟 OLTP 缓冲池、索引页访问、WAL、租户热调用、图 frontier 和 feature store。每批访问配比分别为 28R/4W、60R/4W、32W、56R/8W、60R/4W、56R/8W。各应用实例的预置热点行数分别为 32、137、192、136、192、136。（应用实例指一个独立的执行/访存实例，每个 worker 一个；预置热点行指该实例在压力阶段前预置的热点行）

计时以**服务阶段**为区间：从业务操作序列开始到该阶段业务操作及其 completion barrier 完成，分母为该阶段的操作数（每应用实例 1024 或 2048）。因此该量表示应用业务路径上每个操作的平均时延（**ns/op**），不含实验的逐批压力写入与屏障；容量压力对整体的影响另由完整 episode 观测（测试矩阵表格文档）说明。

对每个实验配置，先将计时寄存器结果换算为 **ns/op**，再对应用实例等权平均。对每个场景、拓扑、压力坐标计算降幅，然后按拓扑等权算术平均。

全局目录目标 T = 65,536 × 压力百分比，压力写入量 Q = T − 应用实例数 × 预置热点行数，压力行由各应用实例分摊，业务地址均指向 Home0/socket0。8N2S 的两个 worker 共享节点内资源，16N1S 为每节点一个 worker；16N1S 的 naive/spill ResidentDir 容量为 55,296/49,152，其余已测拓扑为 65,536/57,344。因此跨拓扑结果同时反映并行组织和资源预算，配对降幅在相同拓扑内计算。

| 用例 | P175 降幅 | P200 降幅 | 两压力等权降幅 |
| --- | --- | --- | --- |
| APP1 | 43.084% | 45.579% | 44.332% |
| APP2 | 50.500% | 46.985% | 48.743% |
| APP3 | 36.260% | 38.742% | 37.501% |
| APP4 | 42.688% | 41.940% | 42.314% |
| APP5 | 48.238% | 45.641% | 46.940% |
| APP6 | 51.880% | 56.328% | 54.104% |

本节按 3N1S、8N1S、16N1S 三种单 Socket 配置报告 service；3N2S、8N2S 的 service 绝对时延见测试矩阵表格文档的四拓扑扩展性数据。P175/P200 和两压力均值均由最新完整数据独立计算后显示至三位小数，六项均 ≥10%。service 是同一 APP 用例中的业务测量阶段。

![图 4-3 指标 2 APP 服务阶段降幅](figures/ubcc-tc142-147-applications.png)

图 4-3　指标 2 APP 服务阶段降幅（%）；底层绝对时延以 ns/op 计，降幅不随单位换算改变。分别展示 P175/P200，末柱为六个 APP 的等权 Mean，无缺失或估计填充。

服务阶段的计时边界、参与者、配比和分母均保留；完整 episode 仅在测试矩阵表格文档说明，不进入本组指标 2。

### 4.6 结论

指标 2 包含 LAT1–LAT7 与 APP1–APP6（service）。前组适用场景等权平均降幅为 64.759%，LAT6 保留为控制项；后组六个 APP 的两压力等权降幅为 37.501%–54.104%，分别见 §4.5。

## 5. 指标 3：UBCC/HA-VI 全矩阵配对比较

本章覆盖五拓扑 × 三档 L3 压力 × 八场景 = 120 对、240 次运行。

### 5.1 场景与路径族

| 场景编号 | 场景 | 路径族 | 主要一致性操作 |
|---|---|---|---|
| Read | 远程读（Remote Read） | 提供数据 | 数据源回收、共享授权 |
| CleanRead | 干净共享读（Clean Shared Read） | 提供数据 | 干净共享关系复用 |
| Writer | 共享转写者（Shared-to-Writer） | 权限获取 | 精确失效、Ack 收敛、写授权 |
| HotKey | 热点读写（Hot Key） | 权限获取 | 固定 2/3 读 + 1/3 写 |
| Handoff | 所有权迁移（Ownership Handoff） | 所有权迁移 | 最新数据回收、旧权限释放、新权限授予 |
| Token | 排队交接（Queued Token） | 所有权迁移 | 排队、写入、有序观察 |
| ProdCons | 生产者—消费者（Producer–Consumer） | 完成与批处理 | 发布、读取、服务完成 |
| Catalog | 批量目录查询（Catalog Batch） | 完成与批处理 | 查询更新、批次同步、完成 |

### 5.2 假设与公平性边界

**HA-VI 参考方案特征**：采用 **VI 有效性状态**（只区分副本有效/无效，不表达独占、共享或脏）；权限与数据责任由 Home 侧参考完成链维护，节点本地不保留 E/O 独占语义；**无 dirty bit**，最新数据位置由 bitmap 与 holder 确认共同判定（多持有者时必为 clean 且 Home 数据为最新，唯一写者后仅存一个潜在最新持有者，其他读取须联系该持有者）；每次写入都触发一次 invalidation/HA 事务，每次重新取得写权限；完成语义为**单向完成**。HA-VI 以可执行参考模型实现，采用与 UBCC 相同的 workload 与根操作完成边界。

| 维度 | 统一参考条件 |
| --- | --- |
| 系统与处理器 | 五拓扑、O3；配对两侧使用相同处理器与缓存条件 |
| workload | 相同 testcase、输入及对应的 P0/P50/P100 压力 |
| 完成与计量 | 相同根操作完成边界和单向完成语义 |
| 可靠性假设 | 假设网络提供可靠性，没有丢包等情况；在此假设下 UBCC 侧可少一次多余握手 |

该比较在共同输入、共同完成边界和统一参考假设下保持公平。

### 5.3 理论分析

使用结构量 K 表示 requester 可见完成路径的串行跨节点消息段数，D 表示同一条数据线跨节点遍历次数。K 计至 requester 获得数据或授权，随后为完成通知阶段；Writer 按并行失效、最慢 Ack 收敛的一轮计数，requester 已有最新数据。Home 最新且干净共享的读路径可取 K≈2、D=1；ProdCons 箭头表示服务阶段，按批次 b 或操作 i 的实际 k、d 累计，再除以相同服务笔数得到摊销量。图 5-1 将四类生命线压缩为四个子图；每行保留请求、数据/权限和完成的编号箭头，并在行末给出 K/D。单操作 K/D 只刻画一次操作的基本路径：两方案都走“请求→Home→（持有者）→数据→Home/requester”，因此用于确认两侧基本路径对齐。

![图 5-1 四类单操作路径（2×2）](figures/ch5-path-summary-v3_6.png){width=15.5cm}

图 5-1　四个子图分别展示提供数据、权限获取、所有权迁移和批处理生命线；每行标注代表性 K/D，D 以数据线跨节点遍历次数计。

### 5.4 优势来源的理论分析

单操作路径的 K/D 结果说明 UBCC 的基本路径与 HA-VI 结构对等；实际性能优势来自 K/D 之外的状态表达、权限复用和批量摊薄机制。

1. **HA-VI 的 dirty bit 缺失。** 位图仅表达副本有效性；唯一 holder 的干净副本与最近一次 unique write 留下的最新数据呈现相同的位图状态。读或迁移时需要额外联系 holder 或执行 probe；UBCC 的精确目录直接给出 owner 和数据责任。
2. **HA-VI 每次写都重取唯一权限。** 每次写都发起一次 Home 事务，完成 unique ownership 申请与失效，即使 requester 已是唯一 holder，也要经历 requester–Home 往返。UBCC 持有 E/M 后可连续本地写，首次取权限后的新增全局事务为 0。循环和批量 workload 会反复放大这一差异，构成主导优势来源。
3. **批量摊薄。** 复合场景中 UBCC 按批次建立并复用目录与权限关系，一次全局事务服务整批操作；HA-VI 逐笔推进，每笔都要承担一次全局事务。批次越长，UBCC 分摊到每个操作上的控制开销越低，累计收益越明显。

同时，两个方案的容量组织另有差异：HA-VI 使用位图存储状态，要求地址空间连续，因此在对应片上预算下覆盖 128 MB@2Nodes、64 MB@4Nodes；UBCC 存储地址 Tag，支持稀疏大地址空间，使其更加灵活。

**理论与仿真对应。**

重复写和批量访问中的权限复用使 UBCC 的累计控制开销增长更慢，理论方向与全矩阵结果一致。15 个拓扑/压力坐标的 8 个场景等权均值降幅为 11.599%–24.631%，全矩阵等权降幅为 15.016%。

### 5.5 仿真结果

每个拓扑/压力坐标对 8 个场景绝对时延等权求均值；全矩阵再对 15 个坐标等权求均值。

| 拓扑 | L3 压力 | UBCC（cycle/op） | HA-VI（cycle/op） | 降幅 |
|---|---|---|---|---|
| 3N1S | 0% | 5155.022 | 5831.386 | 11.599% |
| 3N1S | 50% | 5438.984 | 6233.668 | 12.748% |
| 3N1S | 100% | 5456.866 | 6323.704 | 13.708% |
| 3N2S | 0% | 5874.418 | 6798.094 | 13.587% |
| 3N2S | 50% | 5531.074 | 6452.878 | 14.285% |
| 3N2S | 100% | 5927.120 | 6857.348 | 13.565% |
| 8N1S | 0% | 5469.106 | 6529.636 | 16.242% |
| 8N1S | 50% | 6086.622 | 6975.856 | 12.747% |
| 8N1S | 100% | 6094.356 | 7062.296 | 13.706% |
| 8N2S | 0% | 6679.954 | 8045.498 | 16.973% |
| 8N2S | 50% | 5799.510 | 6873.248 | 15.622% |
| 8N2S | 100% | 5799.078 | 6938.120 | 16.417% |
| 16N1S | 0% | 5595.202 | 7423.752 | 24.631% |
| 16N1S | 50% | 6842.538 | 7908.504 | 13.479% |
| 16N1S | 100% | 6848.952 | 7999.132 | 14.379% |
| 全矩阵等权 | 120 对 | 5906.586 | 6950.208 | 15.016% |

服务主值合并参与者计时和操作数后归一化；HotKey 使用固定 2:1 读写主值；Token 和 Catalog 保持完整端到端边界。

120 对逐场景结果中仍有 7 对负降幅（−0.107% 至 −3.370%），各配对结果与全矩阵结论同时报告。原始逐对数据不变，开发编号映射见测试矩阵表格文档。

### 5.6 结论

固定 L3 与既定 HA-VI 参考边界下，全矩阵 120 对等权汇总的 UBCC 平均时延低于 HA-VI，指标 3 通过；15 个坐标的 8 个场景均值亦均改善。

## 6. 正确性与回归结果

### 6.1 基础正确性

基础正确性由 BASIC、ADVANCED 和 FAULT_INJECTION 测试用例集合中选定的 84 项用例验证，84/84 通过。实际执行集合成员见 §7 表格及测试矩阵表格附件；基础正确性与性能运行各自完成独立验证。

### 6.2 性能运行门禁

| 验证矩阵 | 规模 | 结果 |
| --- | --- | --- |
| 指标 1/2 profile 矩阵 | 78 项 | 78/78 通过 |
| 指标 3 配对矩阵 | 240 项 | 240/240 通过 |
| 正确性测试(TC1~119) | 84 项 | 84/84 通过 |
| LOSS/DELAY/DUP/REORDER 故障测试 | 52 项 | 52/52 通过 |

指标 1/2 的 78 项沿用原门禁口径，包含原报告的 72 项 profile 运行及 6 次指标 1 时延角色运行。性能运行测试中会检查校验数据读回、目标阶段、受管模块退出及 profile 身份。

### 6.3 故障资格的引用范围

LOSS/DELAY/DUP/REORDER 共 52 项、52/52 通过，覆盖消息丢失、重复、延迟、乱序、组合故障与多拓扑。其结果和适用实现版本由交付件2（正确性报告）统一报告。

## 7. 测试脚本使用指南

### 7.1 脚本参数

UBSIM 仓库根目录下的 `parallel_test_v2.py` 用于高效的并发进行若干相互隔离的测试。以下命令是 UBSIM 仓库根目录下的调用示例。

| 参数 | 含义 |
| --- | --- |
| `--test=<expr>` | 用例集合；接受 Python 表达式，可预处理用例集合 |
| `--affinity` | 启用测试亲和性，将线程绑定固定核心；同一测试的仿真器线程不跨 NUMA |
| `--nprocs=<count>` | 最多使用 count 个线程 |

用例集合类型 `TestcaseMatrix` 支持 `+`、`*`、`filter`、`map` 等运算，并预定义用例集合及其生成函数。

启动 BASIC 用例集合，最多使用 252 个核心，并启用 CPU 核心亲和性：

```sh
python3 parallel_test_v2.py --test="BASIC" --affinity --nprocs=252
```

执行一遍 BASIC、两遍 ADVANCED，且只测试 TC 编号不大于 90 的测试（原示例条件为 `<= 90`）：

```sh
python3 parallel_test_v2.py \
  --test="(BASIC+ADVANCED*2).filter(lambda t: t.tc_id <= 90)"
```

### 7.2 用例集合

| 用例集合名称 | 测试编号 | 概述 |
| --- | --- | --- |
| BASIC | TC1~64 | 基本正确性测试 |
| ADVANCED | TC80~116 | 更多正确性测试 |
| FAULT_INJECTION | TC47~49,117~119 | 故障注入用例集合 |
| FAULT_Q | TC151~159 | 故障注入用例集合（增强） |
| PERF_A | TC120~129 | 性能测试1 |
| PERF_B | TC130~134 | 性能测试2 |
| PERF_G | TC135~140 | 性能测试3 |
| PERF_R | TC142~147 | 仿应用访存模式的testcase |
| PERF_M1 | TC131,142~147 | 指标1测试 |
| PERF_M2 | TC135~140,217, 142~147 | 指标2测试 |
| HA_EXT | TC228~235 | 指标3仿真测试 |

## 8. 总结

指标 1 的 CAP1 为 1.515× / 21.070 cycle；APP1–APP6 的容量 Mean 为 1.795×、附加时延 Mean 为 47.052 cycle。APP2/APP4 合并附加时延为 77.848/51.590 cycle。指标 2 的 LAT 适用场景等权降幅为 64.759%，APP service 两压力降幅为 37.501%–54.104%，六项均 ≥10%。指标 3 全矩阵等权降幅为 15.016%。


## 附录 A 指标口径

统一以 cycle 展示；1 cycle = 0.5 ns（2 GHz）。guest CNTVCT 计数按 `counter_ticks × 2,000,000,000 / 25,165,824` 换算为 cycle（约 79.473 cycle/tick）；业务路径再除以其操作数，报告 cycle/op，完整场景报告 cycle/场景。gem5 tick 为独立时基，不等同于处理器周期；以 ps 记录的 gem5/Outer 时间除以 500 换算为 cycle。

| 指标 | 计算方式 |
| --- | --- |
| 指标 1 容量比 | spill 等效追踪容量 / naive 等效追踪容量（spill 为 512K 容量约束角色） |
| 指标 1 时延差 | 已完成 Outer 事件的 spill-512K 均值 - spill-IdealDir 均值 |
| 指标 2 case 降幅 | (naive - compared) / naive × 100%；LAT1–LAT7 的 compared 为 optimized，APP1–APP6 service 为 spill-noopt |
| 指标 2 聚合 | 适用 case 降幅的等权平均 |
| 指标 3 delta | HA-VI 平均时延 - UBCC 平均时延 |
| 指标 3 通过 | 全矩阵等权 mean(HA-VI) − mean(UBCC) 严格大于 0 |

## 附录 B 接口速查表

| 模块 | 主要入口 | 主要输出 |
| --- | --- | --- |
| UBCCController | read、upgrade、clear、writeback、evict | grant、target set、commit result |
| ResidentDir | lookup、insert、erase、waiter | directory entry、capacity status |
| H64 Backstore | lookup、upsert、erase | persisted directory metadata |
| EP-RNF | read shared/unique、clean unique、snoop | data、snoop response、completion |
| EP-SNF | request service | CHI data/response |
| UBAdapter | send、receive、retry、callback | Outer message、local completion |



