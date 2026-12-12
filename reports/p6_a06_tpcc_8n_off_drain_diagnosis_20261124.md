# P6 a06 TPC-C 8n1s 32off：退出阶段 Read 服务生命周期诊断

## 结论

一次仅增加日志的独立8n1s/32off复现，**捕获了维持停滞的直接根因**：
home0 本地gem5结束后，UBIO把远端普通ReadReq按`local_cache_plane_exited`丢弃，
请求未进入home controller，没有ReadResp/数据/Clear握手；仍存活requester保留
Grant/ORDER责任并同身份重试，无法排空。**本地cache plane退出不等于home服务
可以结束**，两种生命周期被混用。

`RU-RECOVERY-BLOCKED phase=read`是普通Read重试第9次的通用日志，**不是已经进入
split RS/Upgrade恢复状态的证明**。复现目标实际上neededPerm=0、flags=0、parent=0。
不应继续把问题命名为“已证实split RU恢复死锁”。

本轮未修改任何协议控制流、返回值、模拟延迟或容量；只构建私有UBIO日志版本。
日志开销会影响宿主执行速度/跨进程交错，不声称观测绝对无扰动。

## 原失败与复现严格分开

|字段|原失败|日志诊断复现|
|---|---|---|
|run|sim-8n1s-1795497349395203295|sim-8n1s-1795536027702136209|
|requester|3:0|7:0|
|home PA|0x100214c0|0x100214c0|
|home|0:0（地址布局推导）|0:0（wire实测）|
|reqId|216172782113784493|504403158265496932|
|epoch|原日志未记录，不补造|1380|
|ORDER session|环境1795497349395328047；目标stamp未记录|1795536027702419232|
|ORDER cpu/context/generation/seq|未记录|0/0/19549/11959|
|read subtype / parent|原日志不能确定|Shared，parentReqId=0，parentEpoch=0，phaseGen=0|
|最终业务|8节点均32、phase=exit|8节点均32、phase=exit|
|停滞状态|node3 ordinary_pending15/children1|node7 ordinary_pending15/children1|

原始目标reqId仅在gem5-3.log:15956出现一次；home0/1主日志已约16MiB，原trace采样
也未保存目标wire。原始epoch、after、具体ORDER stamp及确切首次home丢包不能从
现存日志独立还原。新复现证明同PA/同退出阶段/同责任形态的机制，不冒称相同reqId。

原现场node3自己的UBIO全零不是排除home责任的证据：请求home是node0，不是node3。

## 目标时间线（复现可复核）

原始收据位于远端`tpcc-drain-diagnostic-20261124/`；以下来自独立
`drain-trace-0-0.log`，日志点紧邻post-exit判断之前。

1. node0最终EP零责任采样tick=22701218112；之后其本地gem5退出。
2. tick=22747584000，home0实际收到：

```
local=0:0 gem5Done=1 net=1 type=ReadReq pa=0x100214c0
reqId=504403158265496932 epoch=1380 home=0:0 src=7:0 dst=0:0
requester=7 flags=0 stream=1795536027702419232:0:0:19549 seq=11959
perm=0 parent=0 parentEpoch=0 phaseGen=0
```

3. tick=22757584000、22767584000、22777584000、22787584000、22807584000、
22847584000、22917584000、23047584000等继续收到同tuple；后续降频约1e9 tick。
trace末期仍见相同reqId，home0仍gem5Done=1。
4. UBIO源码判定ReadReq不属于homeRecovery，命中continue丢弃，位于controller
dispatch之前。它没有创建outstanding，也不构造RetryLater/SplitRequired响应。
5. node7记录通用read blocked；最后tick74200050010仍ordinary_pending15、
order_children1、pending_clear0。其他7个gem5已退出；network/UBIO仍运行。

因此不是network没有送达、也不是ReadResp后ClearAck丢失，更不是atomic turn孤儿。
普通Read未被home接纳，尚不存在需清除的Clear/grant owner；必须恢复的是home请求
处理能力，不能清requester父责任伪造排空。

## 代码位置与责任链

* `build/tigon/isolated/gem5/src/mem/ruby/protocol/chi/ep/UBAdapter.cc:766–775`：
  保存read descriptor、推进retry、attempt9输出phase=read，之后transportSend。
* `modules/ubiomodule/ubio_main.cc:5552–5568`：homeRecovery白名单只有OuterFence、
  Clear、UpgradeDone、部分ACK；gem5Done且非白名单直接continue。
* 同文件`:6086`：正常handleUbccMessage分发在该gate之后，丢弃路径到不了它。
* 同文件`:3936`起handleUbccMessage、`:4056–4079`：普通read应调用controller，
  并在负grant时生成有名控制响应；本次完全绕过。
* 同文件`:6159–6162,6207–6213,6244–6253`：dataPlaneActive=!gem5Done同时停掉
  H64 retry/deferred、controller/待grant读取及DSM callback；所以**只删drop gate
  不是充分修复**。本地MetaRNF服务退出后也不能盲目继续向已死gem5发metadata请求。

ORDER未完成的直接子责任是读grant；没有证据表明它属于仍执行的TPC-C事务。
原PC采样cpu0停在进程munmap后的清理阶段，worker线程已exit；guest phase=exit
是程序marker，不等于所有模拟/缓存/外层责任排空。
after/predecessor未由本trace输出；它们可能影响未来恢复，但不会改变已发生的
pre-dispatch丢弃条件。不能据parent=0断言after也为0。

## on/off 对照

原8n1s32on `passed=true`，wall4860.294s，8节点phase=exit/32；未见同PA blocked。
原off在home0最后tick≈218e8退出附近，node3从tick21900020010开始稳定children1；
诊断off在不同交错下node7成为最后等待者，仍同PA。
post-exit gate **不判断ru_combine**，on并没有特殊豁免。现有证据说明on该次没有
留下相同退出竞态，不能证明off独有或combined协议能保证避免。on主日志没有
同PA完整wire链，不能臆造其“更早读完”的逐事件时序。

## 构建、复现、停止与封存

私有脚本`apps/tigon/build_tpcc_drain_trace.py`复制ubio_main并插入只读trace；
生产源码/a06二进制未改。运行时P6_DRAIN_TRACE=1，tick>=20e9后最多4096普通
记录，目标PA前64次及2幂采样。单独文件避免主log cap丢失；不打开全量百万行。
诊断UBIO SHA：`41fddc16801ef06e4a0c3cc1ed2686adc421b5e4033c42ff251646f6ab5494be`。
gem5和TPC-C guest分别沿用用户给定6ab4135d…及de79c696…冻结输入，未构建guest。

运行仍64GiB、cpuset192–223、timeout43200，其余参数复用原launch。八节点exit后
观察超过1200s仍未result，保存精确进程表和network PID10、home0 UBIO12、requester
UBIO66、gem5-7 PID90的全部线程栈。其余gem5已退出，不能补造其活栈。
随后只kill -9枚举出的10/12/30/36/45/52/54/60/66/90，保存after ps。
容器最终exited1、OOMKilled=false；这是手工停止诊断STALL，不是自然timeout。

本地封存：`build/tigon/tpcc-drain-diagnosis-sealed-20261124/`，289文件SHA核验通过。
包含original-off/original-on/diagnostic三组timeline、live、guest、退出/配置/结果
及诊断独立trace、BT、停止前后ps；完整主日志仍在远端原目录，不覆盖。

## 修复建议（未实施，等待批准）

应分离local cache endpoint shutdown、Home service drain与transport close：在所有
潜在远端请求者都不再生成请求、且accepted home/IO/replay责任完成之前保持Home
及其必需metadata/data服务可用。需要全局quiesce证明或显式Home服务迁移机制，
不能将一个节点的本地ORDER零责任当成全局不再有请求的证明。
必须同时审查H64/MetaRNF在local gem5结束后的依赖，而非单删ReadReq gate；
不能返回虚假grant、复用过期目录或按timeout清ORDER。

建议最小确定性回归：home本地PE先结束，远端在合法退出清理中再读home PA；
校验home持续接纳、真实数据/Clear、ORDER与最终全局drain。再测读需要H64 fill、
dirty recall、重传和不同退出顺序。当前仅诊断，未执行修复/新PASS验收。

残留证据边界：原node3目标完整身份未找回，new node7 after尚未输出，on未有目标
同阶段逐wire对照；这些不影响本次复现drop机制的直接证据，但不能用于声称所有
退出故障只有这一种原因。未commit/push/reset/checkout，未扩大cap或修改指定服务。
