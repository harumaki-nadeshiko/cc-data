# gem5 stable → v6：仅 UBCC 方案的 CPU Home Agent（HN-F）修改报告

## 1. 结论与范围

**仅考虑 UBCC，v6 没有新增 Ruby CHI HN-F 的一致性状态枚举，也没有扩展持久化 `CacheEntry`、`DirEntry` 的字段。修改主要集中在事务上下文（TBE）、CHI 消息旁带，以及 EP-RNF 参与目录、失效、召回、升级和写回完成的处理。**

本报告依据当前工程 gem5 子仓库的源码差异，比较 `stable` 与时间轴最新的 `v6`，按照实际用途排除 HA-VI 专属逻辑。即使提交标题包含 `ha-vi`，其中承担 UBCC 功能的修复仍纳入统计。

### 1.1 版本基线

| 项目 | 版本或核对结果 |
|---|---|
| 报告整理日期 | 2026-10-13 |
| 工程主仓库 HEAD | `cc38016234` |
| gem5 `stable` | `9196dd8a3b4f5e5c43a3522411affe92c473e647` |
| gem5 最新 `v6` | `669f9e46a189f275d46dd618d1a75803eb097995` |
| v6 提交时间 | 2026-09-30 19:17:53 +08:00 |
| v6 最新性核对 | 分析时，本地 `v6`、`origin/v6`、远端 `v6` 均指向上述提交 |
| stable 与官方 release 的关系 | 相比 `v25.1.0.1`，本地 stable 只有 README 增加一行，协议代码相同 |

本报告中的 stable 指上述固定提交，不表示对未来更新后的上游 stable 自动成立。源码行号对应上述 v6 提交。

### 1.2 统计边界

`CHI-cache*.sm` 是 L1、L2、HN-F 共用的状态机源码。因此，本报告区分：

1. HN-F 本体修改。
2. UBCC 端到端正确性所需的 L1/L2 配套修改。
3. HA-VI 专属修改。
4. 时序参数、公共支撑、日志与实验统计。

字段数按源码声明计数，不等同于硬件位宽；EPBackend、UBCC 外层目录、EP-RNF 和 EP-SNF 自身的数据结构不计入 HN-F 字段数。对这些组件的引用仅用于说明 HN-F 接口语义。

本次为静态源码审计，未运行构建或仿真。已存在的声明不自动等同于可达且完整的运行机制。

## 2. 修改数量总览

| 修改对象 | 仅 UBCC 的统计结果 |
|---|---:|
| 新增 `State` 枚举值，包括稳定态和瞬态 | **0** |
| 新增 `CacheEntry` 字段 | **0** |
| 新增 `DirEntry` 字段 | **0** |
| 新增 UBCC/EP 相关 TBE 字段 | **21**，其中 2 个属于第 7 节的 hazard 实现 |
| 新增 `CHIRequestMsg` 字段 | **10** |
| 新增 `CHIDataMsg` 字段 | **6** |
| 新增 `CHIResponseMsg` 字段 | **0** |
| 新增 `CHIRequestType` | **0** |
| 新增 `CHIDataType` | **0** |
| 新增 `CHIResponseType` | **1：`Comp_UC_NoData`** |
| 新增内部代理操作枚举 | **1 个枚举，4 个值** |
| 新增 UBCC 相关 `Event` | **6**，其中 2 个属于 hazard 路径 |
| 新增非 HA 的 UBCC 相关 `transition(...)` 声明 | **8**，含 2 个 hazard 声明、1 个迟到 CompAck 兼容声明 |
| 新增 UBCC/EP 配置参数 | **3** |

**21 个 TBE 字段、6 个 Event 和 8 个 transition 是源码声明口径。** 第 7 节指出 hazard 入口未触发其专用 Event、redrive 标志没有消费者，不能将这些声明全部描述为已生效功能。

## 3. 状态与事务字段

### 3.1 一致性状态和持久化目录结构不变

HN-F 继续使用原有状态：

- 本地状态：`I / SC / UC / SD / UD / UD_T`。
- 上游副本状态：`RU / RSC / RSD / RUSC / RUSD`。
- 本地与上游组合状态：`SC_RSC`、`UC_RU` 等。
- 事务状态：`BUSY_INTR / BUSY_BLKD`。

没有新增 `UBCC_SHARED`、`REMOTE_OWNER` 等状态，也没有在 `DirEntry` 中增加独立的跨节点 sharer bitmap 或 global owner 字段。

**UBCC 复用既有 sharer 集合，将 EP-RNF 的 MachineID 登记为代理 sharer。** 这是目录字段使用语义的扩展，而非新增一套 HN-F 外层目录。

源码依据：

- [CHI-cache.sm:248：状态声明](../gem5/src/mem/ruby/protocol/chi/CHI-cache.sm#L248)。
- [CHI-cache.sm:619：CacheEntry、DirEntry](../gem5/src/mem/ruby/protocol/chi/CHI-cache.sm#L619)。
- [CHI-cache-actions.sm:2956：代理 sharer 注册](../gem5/src/mem/ruby/protocol/chi/CHI-cache-actions.sm#L2956)。

### 3.2 新增 21 个 UBCC/EP 相关 TBE 字段

声明位置：[CHI-cache.sm:680](../gem5/src/mem/ruby/protocol/chi/CHI-cache.sm#L680)。

| 分组 | 字段 | 数量 | 用途 |
|---|---|---:|---|
| 来源路由 | `ubccIngressSocket` | 1 | 保留原始请求或控制消息的入口 socket |
| 写入授权与写回分类 | `ubccStoreAuthValid`、`ubccInternalWriteback`、`ubccStoreRequester`、`ubccPermissionEpoch`、`ubccWriteDisposition` | 5 | 区分授权 StoreCommit 与 HN 内部写回，携带 requester、epoch、处置语义 |
| EP 身份与代理操作 | `epRnfMachineID`、`metaRnfMachineID`、`epProxyOp` | 3 | 识别 EP-RNF、MetaRNF 和失效/召回代理操作 |
| 分离式写完成 | `defer_writenosnp_comp` | 1 | 区分收到 DBIDResp 与数据持久化后的 Comp |
| sole-EP 升级回退 | `epReadUniqueFallback` | 1 | 标记先取共享数据、再走全局升级屏障的路径 |
| hazard 上下文 | `ubccDemandFrozen`、`ubccDemandRedrive` | 2 | 设计上用于冻结 demand 和标记需要重发；实际接线情况见第 7 节 |
| retry 快照 | 下列 8 项 | 8 | 重发实际发出的旁带，避免从原始请求类型重新推导导致语义变化 |

8 个 retry 字段：

```text
pendReqUbccNeededPerm
pendReqUbccWriteIntent
pendReqUbccPublishOnData
pendReqUbccStoreAuthValid
pendReqUbccInternalWriteback
pendReqUbccStoreRequester
pendReqUbccPermissionEpoch
pendReqUbccWriteDisposition
```

原有 `defer_expected_comp` 的使用语义被收窄为 WriteUnique/atomic 的延迟 Comp；WriteNoSnp 使用新字段单独处理。

HA-VI 专属字段 `haStoreExternalHit`、`haStoreMissFill` 不计入以上 21 项。

## 4. 消息字段与消息类型

核心声明文件：[CHI-msg.sm](../gem5/src/mem/ruby/protocol/chi/CHI-msg.sm)。

### 4.1 CHIRequestMsg 新增 10 个字段

| 字段 | 含义 |
|---|---|
| `ubcc_needed_perm` | 请求 Shared 或 Unique 权限 |
| `ubcc_write_intent` | 区分只取独占权限与实际写意图，即 E/M 区别 |
| `ubcc_ingress_socket` | 原始入口 socket，用于 UBCC 来源路由 |
| `ubcc_publish_on_data` | 在最终数据拍发送后触发指定的 grant 发布流程 |
| `ubcc_store_auth_valid` | StoreCommit 授权有效标记 |
| `ubcc_internal_writeback` | HN 内部内存发布/写回标记 |
| `ubcc_store_requester` | 授权所属 requester node |
| `ubcc_permission_epoch` | 对应权限 epoch |
| `ubcc_write_disposition` | 写入处置，如 `MemoryOnly`、满足条件时的 `DropOwner` |
| `ep_proxy_op` | 区分普通请求与代理失效/召回 |

HN-F 将上层访问转换为 `ReadNoSnp` 时增加如下权限映射：

| 原始请求 | needed permission | write intent |
|---|---|---|
| `Load / ReadShared / ReadOnce` | Shared | false |
| `ReadNotSharedDirty / CleanUnique` | Unique | false |
| `ReadUnique / Store / MakeReadUnique` 及其余落入写类分支的请求 | Unique | true |

来源：[setUbccSideband()，CHI-cache-funcs.sm:781](../gem5/src/mem/ruby/protocol/chi/CHI-cache-funcs.sm#L781)。

其作用是：下游请求虽然都可能转换成 `ReadNoSnp`，外层 UBCC 仍能恢复原始的权限需求。retry 也必须保留实际发送的旁带，尤其不能将“先取共享数据”的中间请求重新推导成 Unique 请求。

### 4.2 CHIDataMsg 新增 6 个字段

```text
m_shared_hint
ubcc_store_auth_valid
ubcc_internal_writeback
ubcc_store_requester
ubcc_permission_epoch
ubcc_write_disposition
```

- `m_shared_hint`：EP-SNF 告知 HN-F 登记 EP-RNF 代理 sharer。
- 其余 5 项：数据拍携带写授权/发布身份，与请求阶段匹配。

`CHIResponseMsg` 结构没有新增字段；既有 `stale`、`txnId`、`dbid` 被用于新增流程。

### 4.3 消息类型变化

没有新增请求 opcode，也没有新增数据 opcode。

新增响应类型：

```text
Comp_UC_NoData
```

其含义是：本地召回成功完成，但该节点没有完整数据可以返回。不能将其编码成普通的“随后还有数据”的完成，否则 EP-RNF 会继续等待不存在的数据。

新增内部枚举：

```text
EpProxyOp:
    NoProxyOp
    InvalidateOnly
    RecallUnique
    RecallShared
```

| 外层意图 | 送给 HN-F 的既有 CHI 请求 | 内部标记 |
|---|---|---|
| 失效本节点副本 | `CleanUnique` | `InvalidateOnly` |
| 召回并放弃独占/本地权限 | `ReadUnique` | `RecallUnique` |
| 共享召回/降级 | `ReadShared` | `RecallShared` |

**EpProxyOp 是 gem5 内部扩展，不能表述成标准 CHI 增加了四种架构消息。**

接口依据：[EPRNFController.cc:1395–1564](../gem5/src/mem/ruby/protocol/chi/ep/EPRNFController.cc#L1395)。

## 5. HN-F 状态机和处理行为

### 5.1 代理请求可靠接收与资源管理

新增 `AllocProxyRequest` Event 和 `AllocateTBE_ProxyRequest` action。代理请求要求 `allowRetry == false`，先检查并预留 request TBE，再进入 ready queue；资源不足时阻塞/回收输入消息等待资源，而非采用普通 demand 的 RetryAck 流程。

`allocateRequestTBE()` 同时增加 reservation 检查。

源码：[CHI-cache-actions.sm:88](../gem5/src/mem/ruby/protocol/chi/CHI-cache-actions.sm#L88)、[CHI-cache-ports.sm:429](../gem5/src/mem/ruby/protocol/chi/CHI-cache-ports.sm#L429)。

### 5.2 EP-RNF 作为非数据承载的代理 sharer

收到带 `m_shared_hint` 的 CompData 后，将 EP-RNF 加入 `dir_sharers`，使 CPU 后续本地升级能够触达 EP-RNF，并由 EP-RNF 执行外层全局升级/失效屏障。

配套修改：

- 新增 `pickSharerForSnoop()`，从普通 forwarding 候选者中排除 EP-RNF。
- 调整 `SnpSharedFwd`、`SnpOnceFwd`、`SnpUnique` 等目标选择。
- 请求者为 EP-RNF 或唯一 sharer 为 EP-RNF 时，相关路径关闭 DCT。
- EP-RNF 不作为可提供 authoritative data 的普通 cache owner。
- 针对 sole-EP 情况区分非 forwarding 控制路径与真实数据获取路径。

源码：[CHI-cache-funcs.sm:1027](../gem5/src/mem/ruby/protocol/chi/CHI-cache-funcs.sm#L1027)、[CHI-cache-actions.sm:2956](../gem5/src/mem/ruby/protocol/chi/CHI-cache-actions.sm#L2956)。

### 5.3 sole-EP sharer 的数据 miss 与升级回退

当 HN-F 无本地数据、无真实 owner、目录只剩 EP-RNF 时，不能将代理记录视为数据命中：

- 普通共享读：移除代理记录，按数据 miss 获取数据。
- `RecallShared`：本地无数据则返回 no-data completion，不重新访问外层 Home。
- 普通 `ReadUnique`：先取共享数据，再走外层升级屏障。
- `RecallUnique`：本地无数据则返回 no-data completion。

普通 ReadUnique 的两阶段路径为：

```text
SendReadNoSnpSharedData
    → SendSnpCleanInvalid
    → CompleteEPRNFReadUniqueUpgrade
    → SendCompData
```

第一阶段强制 `needed_perm = Shared`、`write_intent = false`、`publish_on_data = true`。若升级失败或变 stale，丢弃旧共享快照，重新走普通唯一权限请求。

源码：[CHI-cache-actions.sm:889](../gem5/src/mem/ruby/protocol/chi/CHI-cache-actions.sm#L889)、[CHI-cache-actions.sm:1989](../gem5/src/mem/ruby/protocol/chi/CHI-cache-actions.sm#L1989)、[CHI-cache-actions.sm:2324](../gem5/src/mem/ruby/protocol/chi/CHI-cache-actions.sm#L2324)。

### 5.4 InvalidateOnly：将 CleanUnique 用作本地失效屏障

该流程不是向 EP-RNF 授予 owner，而是完成本节点真实 cache 副本的失效：

1. EP 不必已经在目录中，不能仅因 EP 不在 sharers 中就判请求 stale。
2. requester 不属于 sharers 时，只要有一个真实 sharer 就必须 snoop，不能沿用“sharer 数量大于 1”的条件。
3. 完成路径必须确认 snoop 已收齐、真实 sharer 清空、owner 消失。
4. 若收回 dirty 数据，必须先通过 WriteNoSnp 持久化。
5. 不授予 EP-RNF 本地唯一权限，清除有效数据与 owner 意图后返回完成。
6. 最终收敛到 `I`。

dirty 数据路径：

```text
SendWriteNoSnp
    → SendWBData
    → 等待持久化 Comp
    → CompleteInvalidateOnly
    → Comp_UC / CompAck
```

源码：[CHI-cache-ports.sm:368](../gem5/src/mem/ruby/protocol/chi/CHI-cache-ports.sm#L368)、[CHI-cache-actions.sm:1018](../gem5/src/mem/ruby/protocol/chi/CHI-cache-actions.sm#L1018)、[CHI-cache-actions.sm:1152](../gem5/src/mem/ruby/protocol/chi/CHI-cache-actions.sm#L1152)。

### 5.5 RecallUnique 与 RecallShared 的完成语义

| 操作 | 数据与完成 | 最终权限处理 |
|---|---|---|
| `RecallUnique` | 有数据时相关路径返回 CompData + `Comp_UC`；无完整数据时返回 `Comp_UC_NoData` | scrub 到 `I` |
| `RecallShared` | 有数据时完成共享读取；miss 时返回 no-data | 有数据的完成保留 EP-RNF 代理 sharer，不强制 scrub 到 `I` |

具体修改：

- 对 EP-RNF 的相关 CompData 使用 clean-shared 编码，避免将其作为本地 dirty/unique owner。
- `UpdateDirState_FromReqResp` 不给 `InvalidateOnly`、`RecallUnique` 授权。
- `RecallShared` 明确排除在特殊 scrub 之外。
- 新增 `ScrubEPRNF_ToI`，在最终 cache/directory 更新前清理代理失效类事务。
- `makeFinalState()` 对这些失效类代理返回 `I`。

必须保留有数据 RecallShared 完成后的代理 sharer，否则原 CPU 后续可能认为自己是唯一 sharer，直接本地升级并绕过 UBCC。

源码：[CHI-cache-actions.sm:3151](../gem5/src/mem/ruby/protocol/chi/CHI-cache-actions.sm#L3151)、[CHI-cache-actions.sm:4165](../gem5/src/mem/ruby/protocol/chi/CHI-cache-actions.sm#L4165)、[CHI-cache-funcs.sm:1286](../gem5/src/mem/ruby/protocol/chi/CHI-cache-funcs.sm#L1286)。

### 5.6 写回等待真正发布完成

HN 写回从原有完成处理扩展为同时支持合并响应和分离响应：

```text
CompDBIDResp
```

```text
DBIDResp → NCBWrData → Comp
```

修改包括：

- `Send_WriteNoSnp` 及 partial 版本接受 `DBIDResp`。
- 新增 `defer_writenosnp_comp`。
- `SendWBData` transition 增加 `CheckWUComp`。
- 先排入数据发送，再建立对最终 Comp 的等待，避免“等 Comp 才发数据”的死锁。
- 使用既有 `txnId / dbid / usesTxnId` 区分写事务身份。
- 授权写入、内部写回的 NCBWrData 通过事务身份匹配 EP-SNF。
- 普通 CompData、CBWrData 继续遵守 cache 数据输入侧按地址处理的约定。

写回还增加处置分类：

- 普通内部维护/atomic 发布通常为 `MemoryOnly`。
- replacement 确认真实上游副本已经排空时，可标记 `DropOwner`。
- 非包含式 L3 eviction 仍存在真实上游 holder 时，不能顺便放弃节点外层 custody（副本保管责任）。

源码：[CHI-cache-actions.sm:2184](../gem5/src/mem/ruby/protocol/chi/CHI-cache-actions.sm#L2184)、[EPSNFController.cc:251](../gem5/src/mem/ruby/protocol/chi/ep/EPSNFController.cc#L251)。

### 5.7 跨节点升级竞争与 stale 恢复

需要保留的修复包括：

- EP-RNF 外层升级失败后，用带 `stale` 的 `SnpResp_I` 结束被挂起的本地 snoop。
- HN-F 将对应 CleanUnique 判为 stale。
- 移除旧 requester sharer，清除悬空 owner，避免 `ownerExists && sharers.empty()`。
- 收到 stale completion 后，不继续保留旧数据有效性。
- stale copyback 不再发送旧 dirty-unique 数据。
- L1/L2 收到失败升级结果后重新发起 `ReadUnique`。
- `CheckUpgrade_FromStore` 先解析升级结果，再执行 CPU miss callback，避免先用旧值完成 store。

最后两项属于共用状态机中 requester 侧的配套修改，不能全部归为 HN-F 本体行为。

### 5.8 数据输入与完成兼容处理

其他实际差异包括：

- 输入数据 mask 检查从“不超过 `data_channel_size` 且非空”改为“不超过 `blockSize`”。
- `Send_ReadNoSnp` 新增接受 `CompData_SC`、`CompData_UD_PD`。
- `Send_CompData` 新增完整 cache-line mask 断言。
- 部分 `I`/组合态增加直接消费迟到 `CompAck` 的 transition。
- 未分配 HN cache entry、仅中转 snoop 数据的 ReadUnique 路径设置最终数据失效，避免误认为本地缓存副本。
- 调整代理完成时的目录断言与清理。

允许空 mask、消费迟到 CompAck 等应描述为当前工程的兼容处理，不应表述成 UBCC 协议本身必然要求。

### 5.9 MetaRNF 元数据访问

- 新增 MetaRNF 身份识别。
- MetaRNF 发起 `ReadOnce`。
- HN-F 对这个特定来源允许分配本地 cache line。
- MetaRNF 不因此进入 sharer 目录。
- 普通 DSM ReadOnce 仍遵循对应配置策略。

这部分服务于 UBCC 元数据访问，在仅 UBCC 模式下仍属于集成修改。

## 6. Event 与 transition 统计明细

剔除 HA-VI 后，新增 6 个 Event：

| Event | 用途 |
|---|---|
| `AllocProxyRequest` | 代理请求可靠分配 |
| `SendReadNoSnpSharedData` | sole-EP 情况下先取共享数据 |
| `CompleteEPRNFReadUniqueUpgrade` | 完成或回退 EP 外层升级 |
| `CompleteInvalidateOnly` | 持久化后完成本地失效 |
| `CleanUnique_Hazard` | 设计上的控制请求插入 demand hazard |
| `RestoreDemandHazard` | 设计上的 demand 恢复 |

新增 8 个非 HA 的 `transition(...)` 声明：

- `AllocProxyRequest`：2 个，包含 `UD_T` 专用分支。
- 上表其余 5 个 Event：各 1 个，共 5 个。
- 部分非 BUSY 状态消费迟到 `CompAck`：1 个。

该数量不包含对既有 transition 动作序列的修改，例如：

- `SendWBData` 增加 `CheckWUComp`。
- CompData 接收增加 `RegisterEPRNF_OnSharedHint`。
- `CompAck` 增加 `MaybeRestoreHazard`。
- `Final` 增加 `ScrubEPRNF_ToI`。
- Store 升级检查与 callback 调整顺序。

源码：[CHI-cache-transitions.sm](../gem5/src/mem/ruby/protocol/chi/CHI-cache-transitions.sm)。

## 7. v6 中尚未完整接通的 hazard 逻辑

本节是静态审计发现，不能直接表述为“v6 已实现并生效的 invalidate-first hazard 机制”。

### 7.1 专用 Event 已声明，但入口触发了普通 CleanUnique

在 [CHI-cache-ports.sm:378–393](../gem5/src/mem/ruby/protocol/chi/CHI-cache-ports.sm#L378) 中，检测到符合条件的 pre-grant demand 后，实际调用：

```text
trigger(Event:CleanUnique, ...)
```

而新增 hazard transition 匹配的是：

```text
transition({BUSY_INTR, BUSY_BLKD}, CleanUnique_Hazard, ...)
```

相关 `.sm` 源码没有找到 `CleanUnique_Hazard` 的实际触发点。因此，不能将这一入口算作已接通的“分配 snoop TBE、冻结 demand、执行 invalidate-first”路径。

### 7.2 ubccDemandRedrive 有赋值，但没有重发消费者

`ubccDemandRedrive` 在迟到 response/data 路径中被置为 `true`，但没有找到读取它并执行 demand redrive 的代码。

因此，`ubccDemandFrozen`、`ubccDemandRedrive` 应统计为 v6 已存在的 UBCC hazard 扩展字段，而不能将其注释描述的完整行为视为已实现。

本报告未通过仿真判定这些分支对具体 workload 的影响，也未修改这些代码。

## 8. 配置、时序与公共支撑

### 8.1 新增 3 个 UBCC/EP 配置参数

```text
epRnfMachineVersion
ubccRequesterSocket
metaRnfMachineVersion
```

EP/MetaRNF version 在 HN-F 上配置，用于生成对应 MachineID。`ubccRequesterSocket` 主要由 requester 侧注入请求，HN-F 负责继续传递。

### 8.2 拓扑和缓存策略

[CHI_ubcc_framework.py](../gem5/configs/ruby/CHI_ubcc_framework.py) 配置：

- 每 socket 的 HN-F、EP-SNF、MetaRNF。
- EP-RNF 连接本节点各 HN-F。
- HN-F 地址范围覆盖相应 DSM、private、metadata 区域。
- 关闭 HN-F DMT，使数据回到 HN-F。
- HN-F 各类 TBE 数量配置为 4096。
- DSM 缓存策略如下。

```text
alloc_on_readshared = true
alloc_on_readunique = true
alloc_on_readonce   = false
alloc_on_writeback  = true
alloc_on_atomic     = false
dealloc_on_unique   = false
dealloc_on_shared   = false
```

这些值有的沿用原值，有的覆盖原配置，不能全部视为新增协议机制。通用 HNF 默认值的直接变化包括 `alloc_on_readunique: false → true`。

### 8.3 参数与公共代码

工程还修改了：

- CHI 管线与消息延迟默认值，并引入 `chi_params.json`。
- `CacheMemory` 的可选 L3 占用和替换分类统计。
- `AbstractController` 的路由日志和测试目录接口。
- `TBEStorage` reservation 实现；`decrementReserved()` 从严格断言改为有剩余才递减。
- memory/DVM 数据输入 mask 检查。

这些是当前工程相对 stable 的实际差异，但属于时序建模、公共支撑或测试观测，不属于 HN-F 新增一致性状态。

## 9. 仅 UBCC 时排除的 HA-VI 修改

| HA-VI 专属部分 | 排除内容 |
|---|---|
| HN 观察接口 | `ha_node_backend`、`ha_node_observer`、`ha_home_socket`、`observeHAHomeFinal()` |
| CPU endpoint 标记 | `accepts_cpu_requests`，当前用于安全调用 HA publication 回调 |
| TBE 字段 | `haStoreExternalHit`、`haStoreMissFill` |
| 6 个 HA Event | `HALoadPermission`、`HACompleteLoad`、`HAStoreReadPermission`、`HAAckReadThenStore`、`HAStorePermission`、`HAStoreReinstall` |
| HA transition/action | 上述 Event 对应的 6 个 transition 及 permission/install 动作 |
| Sequencer 门控 | `needsHAPermission`、`requestHAReadPermission`、`requestHAStorePermission`、`completeHAStore` 等 |
| HA 专用可中断逻辑 | `getState()` 将等待 HAStorePermission 的 BUSY_BLKD 视为 BUSY_INTR |
| HA 发布通知 | `Finalize_EndpointPublication`、`notifyEndpointPublication` |

**StoreCommit 授权、内部写回、RecallShared、RecallUnique、InvalidateOnly、sole-EP fallback、stale 升级恢复不能随 HA-VI 一起删除。** 它们也承担 UBCC 路径的功能。

## 10. 文件与原始差异规模

6 个核心 SLICC 文件的 `stable → v6` 原始差异：

| 文件，位于 gem5/src/mem/ruby/protocol/chi/ | 新增行 | 删除行 |
|---|---:|---:|
| `CHI-cache-actions.sm` | 1200 | 112 |
| `CHI-cache-funcs.sm` | 200 | 1 |
| `CHI-cache-ports.sm` | 64 | 8 |
| `CHI-cache-transitions.sm` | 118 | 9 |
| `CHI-cache.sm` | 89 | 15 |
| `CHI-msg.sm` | 43 | 0 |
| **合计** | **1714** | **145** |

**此行数包含 HA-VI、日志、注释和格式变化，不能标注为“纯 UBCC 的 HN-F 修改行数”。** 字段、消息类型和行为清单是剥离 HA-VI 后更准确的统计口径。

相关接口和支撑文件还包括：

- [EPRNFController.cc](../gem5/src/mem/ruby/protocol/chi/ep/EPRNFController.cc)。
- [EPSNFController.cc](../gem5/src/mem/ruby/protocol/chi/ep/EPSNFController.cc)。
- [CHI_config.py](../gem5/configs/ruby/CHI_config.py)。
- [CHI_ubcc_framework.py](../gem5/configs/ruby/CHI_ubcc_framework.py)。
- [AbstractController.cc](../gem5/src/mem/ruby/slicc_interface/AbstractController.cc)、[AbstractController.hh](../gem5/src/mem/ruby/slicc_interface/AbstractController.hh)。
- [TBEStorage.cc](../gem5/src/mem/ruby/structures/TBEStorage.cc)、[TBEStorage.hh](../gem5/src/mem/ruby/structures/TBEStorage.hh)。
- [CacheMemory.cc](../gem5/src/mem/ruby/structures/CacheMemory.cc)、[CacheMemory.hh](../gem5/src/mem/ruby/structures/CacheMemory.hh)、[RubyCache.py](../gem5/src/mem/ruby/structures/RubyCache.py)。

## 11. 可复核方法

以下均为只读 Git 或源码检索操作，不涉及构建、执行测试或仿真：

```bash
git -C gem5 rev-parse stable v6 origin/v6
git -C gem5 ls-remote origin refs/heads/v6
git -C gem5 diff --stat v25.1.0.1 stable
git -C gem5 diff stable v6 -- src/mem/ruby/protocol/chi/CHI-cache.sm
git -C gem5 diff stable v6 -- src/mem/ruby/protocol/chi/CHI-msg.sm
git -C gem5 diff stable v6 -- src/mem/ruby/protocol/chi/CHI-cache-actions.sm
git -C gem5 diff stable v6 -- src/mem/ruby/protocol/chi/CHI-cache-funcs.sm
git -C gem5 diff stable v6 -- src/mem/ruby/protocol/chi/CHI-cache-ports.sm
git -C gem5 diff stable v6 -- src/mem/ruby/protocol/chi/CHI-cache-transitions.sm
```

后续分支变化时，可将 `stable`、`v6` 替换为第 1 节的固定提交哈希，复核本报告对应的快照。

## 12. 设计说明摘要

> 与 gem5 stable 相比，v6 的 UBCC 方案保持 HN-F 原有一致性状态集合以及 cache/directory entry 结构不变，通过在原有 sharer 集合中登记 EP-RNF 代理，连接节点内 CHI 一致性与节点间 UBCC 一致性。实现增加了 10 个请求消息字段、6 个数据消息字段、1 个 no-data 响应类型，以及包含 4 个值的内部代理操作枚举；事务上下文增加 21 个 UBCC/EP 相关字段，其中 2 个属于尚未完整接通的 hazard 实现。状态机修改主要覆盖代理请求接收、权限旁带与重试、真实副本失效、共享/独占召回、全局升级竞争恢复、写回持久化完成及节点权限释放；不依赖 HA-VI 的逐次 CPU 权限门控。
