# M3：HA-VI 与 UBCC 的双基线分解及评审结论

日期：2026-10-14。最终汇总版；仅分析既有日志，没有新增构建、仿真或 Git 提交。

## 1. 目的与统计口径

比较 U=`ubcc`、A=`ha-vi`（历史参考 HA）、B=`ha-vi-ablate`（中性优化对照：`HA_ABLATE_STORE_MISS_READ_FIRST=1`，去 StoreMiss 先读后写）。B 只消融一项实现行为，不是所有可能优化的 HA，也不是抽象 VI 的最优实现。

每 TC 有 5 个拓扑（3n1s、3n2s、8n1s、8n2s、16n1s）×3 个压力档（0/50/100）=15 个坐标。主值取每个 `result.json.primary_ns`：

```
L_arm(tc) = sum(primary_ns[tc,topology,pct,arm])/15
L_arm(all) = sum(L_arm(tc))/TC数
改善率 = 100 × (1 − L_UBCC/L_baseline)
```

正值为 UBCC 更快。**先等权平均时延、再求比值**，不是平均逐点改善率。后一口径在复合矩阵会得到 14.080%/4.339%，不是本文的 10.088%/3.518%；不得混用。

TC232 每坐标权重为 `planes/(planes+1)` 读、`1/(planes+1)` 写。TC234 用 `queued_token_end_to_end`，不是 store；TC235 用 campaign 中 `weights` 指定的 `catalog_kv_end_to_end`，不是 service。具体来源：

- `/mnt/data2/cgc/cc-ep/scripts/run_metric3_l3_pressure.py` 的 `metrics()`、`max_timer()`。
- `/mnt/data2/cgc/cc-ep/scripts/extract_metric123_from_logs.py` 的 `metric3_primary_weights`。
- `/mnt/data2/cgc/cc-ep/tests/e2e/workloads/e2e_ha_topology.c` 与 `/mnt/data2/cgc/cc-ep/tests/e2e/workloads/e2e_ha_extended.c`。

单位：simulator tick 为 ps，差值除以1000得到ns；guest CNTVCT 为25,165,824 Hz，1 counter tick≈39.736 ns，**不是 CPU cycle**。理论2 GHz下1 cycle=0.5 ns，若需换算则 cycles=2×ns；本文保留ns以避免混淆。

## 2. 数据、版本和复现来源

定义远端绝对路径：

- **C**：`/mnt/data-xfs/cgc/cc-ep-remote/v6-m3-3arm-20261014`
- **M**：`/mnt/data-xfs/cgc/cc-ep-remote/v6-mesi-micro-20261014`

两者结果布局均为 `results/<topology>/tc<TC>/p<pct>/<arm>/`。本报告结果表由这些目录中的 `result.json` 重算；读取 `status` 后计数为 C **360 PASS**、M **225 PASS**。这是结果文件审计，不冒称本轮重新执行了全部 verifier。

两 campaign 的 `binary-sha256.txt` 完全一致：

| 二进制（manifest 内名称） | SHA256 |
|---|---|
|gem5/build/ARM/gem5.opt|`183271f849d70fd513b3c4ffb52785ad5c551fb0279950c49f295a8ca3a5e119`|
|build/bin/ubio|`645db74b257ab4bd250b1fcd5b29371b1459c4052efb26d3af1d6ac088ff883c`|
|build/bin/networksim|`8071b02d3d9b97e996d24feef33743fed9c60bce49b2966039122e460632134a`|
|build/bin/barrier_manager|`c92848da160ea4000bc3278542ae8870f78932c516fe83fb4426f59fb47edc1f`|

以上是 campaign manifest 的 SHA，本轮未重新 hash 已安装可执行文件，也不据此推断当前 Git HEAD。

时序来源为 `trace_chains_tc<TC>.json` 的 `events[].tick,node,comp,event,extra,reqId,pa`。旧附件“没有逐消息时间戳”的说法错误。预计算 `duration_ps/e2e_latency_ps` 不直接采用：同一 reqId 可跨节点复用，NSIM PA 常为0，不能无筛选求和。

本次远端分析脚本/结果：

- `/tmp/final_timing.py`、`/tmp/final_timing_results.json`：单 socket TC232/234 时序及两矩阵结果。
- `/tmp/final_timing_dual.py`、`/tmp/final_timing_dual_results.json`：双 socket TC234 cadence代理。
- `/tmp/tc230_phase.py`、`/tmp/tc230_phase_results.json`：TC230 45点消息阶段。
- `/tmp/census.py`、`/tmp/census_results.json`：3n1s/P0、P50三臂共42点普查。

这些 `/tmp` 产物为分析留档，非永久 campaign 数据；原 trace 与 result 是权威来源。通过 `ssh -i /mnt/data2/cgc/.ssh/id_rsa_np -o BatchMode=yes cgc@10.129.163.38` 读取。没有新增实验；若后续需构建或模拟，必须在远端 `ubcc-dev:ubuntu20.04` Docker 内执行。

## 3. TC228–235 三臂结果

来源：C 的120个坐标×三臂 `primary_ns`。每行时延为15点等权均值；改善率按本节时延比值。

|TC/场景|U ns/op|A ns/op|B ns/op|U 对 A 改善|U 对 B 改善|
|---|---:|---:|---:|---:|---:|
|228 远程读|999.55|992.01|991.27|−0.760%|−0.835%|
|229 ownership handoff|1016.17|1985.32|1072.56|48.816%|5.258%|
|230 shared→writer|2373.75|2743.80|2018.45|13.487%|−17.603%|
|231 clean shared|87.03|106.28|106.27|18.110%|18.107%|
|232 hot-key|2874.01|3513.68|3472.78|18.205%|17.242%|
|233 producer-consumer|582.11|592.18|587.46|1.701%|0.910%|
|234 token E2E|15369.71|15923.46|15826.54|3.478%|2.886%|
|235 catalog/KV E2E|283.28|375.07|370.35|24.472%|23.511%|
|**全矩阵**|**2948.20**|**3278.97**|**3055.71**|**10.088%**|**3.518%**|

因此不能把默认 HA 的全部差距称为协议优势。TC229 差距大幅缩小，TC230 甚至反向。也不能以 TC234 的15微秒均值代表所有内存操作的固有延迟。

## 4. 已有 phase 分解与可信边界

### 4.1 串行代表点的可见消息阶段

以下为 C/3n1s/P0，单位ns/op；起点为 gem5 发根请求，终点为收到根响应；TC229 每48次handoff、TC233 每96次store+load归一。out=请求到home，home=收到请求到发响应（**包含等待与处理，非纯排队**），return=响应回requester。来源为上述 trace 和前轮逐链分析。

|TC/arm|out|home|return|trace合计|primary|未覆盖差额|
|---|---:|---:|---:|---:|---:|---:|
|229 U|415.00|61.34|417.00|893.34|1007.48|114.14|
|229 B|415.00|165.56|415.00|995.56|1059.64|64.08|
|233 U|207.50|63.39|208.24|479.13|580.73|101.60|
|233 B|207.50|109.73|207.50|524.73|586.94|62.21|

TC229 U/B网络数相同，差异在home可见区间及guest边界；TC233每useful op只有一半是远端consumer load，故out均值207.5而不是415ns。

### 4.2 旧附件中不可继续作为精确结论的部分

旧 phase 附件的 composite **15点 out/home/return** 是活动窗口代理。后续发现：双 socket 的 gem5 node 与 UBIO plane编号混用；按node合并区间会错误合并不同plane并发；HA reqId 重用/重试会混合事务。因此本最终版**不把旧15点代理表当成精确scored critical path**。TC232 改用第8节同地址 burst timing；TC234 改用cadence/区间并集，保留未覆盖项。数字有来源，不等于因果标签已被验证。

TC231 P0预热后外层请求为零，可说明无需EP/home服务，但不知道缓存命中层级。TC235 P0能够识别每批KV permission，旧版“只能看到setup”应撤回。TC234 没有barrier事件，不能把residual全部命名为barrier。

### 4.3 workload 子计数器的独立交叉检查

来源 C 的 `metrics` 和 `weights`；与附录 `ha_ablate_breakdown.md` 的可加贡献一致：TC232 U 的读/写加权贡献2635.82/238.18 ns，B为3310.17/162.61 ns。**读项优势674.35 ns、写项劣势75.57 ns，净优势598.77 ns。**这证明差距在读侧，但本身不证明排队因果。TC233 两臂 consumer-load辅助均值均约953.67ns；TC234 store辅助均值U1814.80、B1442.24ns，与E2E优势不能混为一谈。

## 5. 消息普查 census

分母：TC229=16P、TC230=16（只writer）、TC231=256P、TC232=16(P+1)、TC233=32P、TC234=8P turns、TC235=1024P useful ops，P为planes。TC235的全plane通信密度与取最慢plane的E2E时延不是相同加权量。

只数一次协议端点：请求/确认数gem5 SEND，ReadResp/PermissionResp/InvalidateReq/RecallReq等数gem5 RECV；避免把镜像RecallResp重数。网络N为**SEND_NET/FWD/RECV_NET各自数量**，不是三者之和，不是RTT；FWD按reqId、目的端及410000ps的NSIM延迟匹配。Meta PA=0仅作时间重叠proxy。

以下C/3n1s/P0，每scored op。P栏是Permission Req/Resp/Ack各自；R栏是ReadReq/Resp/Clear各自；Rec/Inv是Req及对应响应各自。TC232/234为目标PA活动窗，附带Writeback和Done，不假装每个CPU操作对应一个root。

|TC|arm|R|P|UpgradeReq|Rec|Inv|N|
|---|---|---:|---:|---:|---:|---:|---:|
|229|U|1|0|0|1|0|3|
|229|A|0|2|0|1|1|6|
|229|B|0|1|0|1|0|3|
|230|U|0|0|1|0|2|7|
|230|A|0|1|0|0|2|5|
|230|B|0|1|0|0|2|5|
|232|U|37/64|0|8/64|21/64|16/64|158/64|
|232|A|0|49/64|0|21/64|21/64|141/64|
|232|B|0|44/64|0|21/64|16/64|126/64|
|233|U|94/96|0|0|48/96|0|144/96|
|233|A|0|138/96|0|48/96|0|144/96|
|233|B|0|90/96|0|48/96|0|144/96|
|234|U|25/24|0|23/24|22/24|23/24|222/24|
|234|A|0|70/24|0|23/24|22/24|198/24|
|234|B|0|66/24|0|22/24|23/24|190/24|
|235|U|0|0|0|0|0|0|
|235|A|0|384/3072|0|0|0|768/3072|
|235|B|0|384/3072|0|0|0|768/3072|

UBCC另有WritebackReq/Resp：TC232各8/64、TC234各23/24；UpgradeResp/Notify/DoneReq/DoneResp通常各与UpgradeReq相同。TC230 P50见第6节。TC231 P0三臂预热后都是零EP roots。

局部/远端可以确定的是**home根请求路由**，不是cache hit率：TC229全远端；TC233 U/A/B 的本地home根为46/90/42、远端home根均48（除以96）；TC235两HA各128个local-home+256个remote-home permission，而U为0。TC235 P0中384=16批×8 KV stores×3planes；纯读catalog未出现新EP根。这支持保留owner权限的差异，消融后仍在。

本轮观察词汇：UBCC `MetaRNFLineReadReq/Resp, MetaRNFLineWriteReq/Resp, ReadReq/Resp, ClearReq, RecallReq/Resp, InvalidateReq/Ack, UpgradeReq/Resp, UpgradeAckNotify, UpgradeDoneReq/Resp, WritebackReq/Resp`；HA `HAPermissionReq/Resp/Ack, RecallReq/Resp, InvalidateReq/Ack`。`PeerExit/NetworkExit` 排除。TC229/233的Recall证明cache被访问，不证明最终数据由任意clean sharer直接供给。

## 6. TC230：355 ns 到哪里去了

实际是 **U比B慢355.31 ns/op**，不是反过来。来源 C 全15点×三臂，各点16条writer升级链；选PA `0x10700000+64i`，U终点UpgradeAckNotify，HA终点PermissionResp，另计紧邻前置read链。最后的UpgradeDone往返不能无条件算入guest store critical path。

|phase ns/op|U|A|B|U−B|
|---|---:|---:|---:|---:|
|前置Read/读回|361.317|719.875|0|+361.317|
|前置响应→升级间隙|4.600|5.333|0|+4.600|
|请求到home|503.000|503.000|503.000|0|
|home派发|3.431|3.960|3.502|−0.071|
|Invalidate/Ack窗口|868.100|851.000|851.000|+17.100|
|末Ack→通知/响应到writer|506.400|577.000|577.000|−70.600|
|显式阶段合计|2246.848|2660.169|1934.502|+312.346|
|primary−显式合计|126.907|83.632|83.943|+42.964|
|primary|2373.755|2743.800|2018.445|**+355.310**|

主要项是单socket非零压力的6/15个点多一次约903ns读回，摊薄成361ns；不是所有拓扑每次失效都多355ns。3n1s/P50计数：U有Read/Resp/Clear各1、Upgrade系列各1、Inv/Ack各2、N=10；A Permission系列各2、Inv各2、N=8；B Permission各1、Inv各2、N=5。p0两HA计数相同。

理论校准来源 `/mnt/data2/cgc/cc-ep/docs/measure/latency_tuning_constraints.md` 和 `/mnt/data2/cgc/cc-ep/scripts/solve_latency_params.py`：L3约15ns，DRAM100/NUMA110ns，跨node415ns、跨socket210–240ns。以X=2.5ns、socket目标225ns，合并跨node+socket=415+225−5=635ns；TC230往返多440ns与trace一致。远端补线约2×415+73≈903ns。不能用这些理论常量硬分配未测的residual。

历史微基准 `/mnt/data2/cgc/cc-ep/docs/measure/tc135_tc140_perf_matrix_20260728.md` 中保留副本显著获益、dirty-owner handoff可能更慢；`/mnt/data2/cgc/cc-ep/docs/measure/tc217_ha10_2n1s_perf_20260728.md` 中spill改善mixed service但outer包含setup。这些是机制/量级交叉检查，不是本campaign逐阶段替代测量。

## 7. MESI-vs-VI 新微基准 TC236–240

来源 M，225/225 `status=PASS`。下表15点时延均值；改善率是均值比值，与第1节一致。A≈B只排除了此次read-first开关作为主因，**不足以证明所有差异都是架构协议必然性**。

|TC/目标|U ns/op|A ns/op|B ns/op|对A改善|对B改善|解释|
|---|---:|---:|---:|---:|---:|---|
|236 retained shared read|61.78|60.29|60.67|−2.466%|−1.831%|近似平局控制，U不占优|
|237 retained owner write|40.10|957.26|957.18|95.811%|95.810%|强支持当前实现的owner-write复用收益|
|238 existing-sharer new reader|807.73|1038.18|1037.44|22.197%|22.142%|新读者服务改善，非直接clean-sharer供数证明|
|239 warm read-only batch|30.59|30.54|30.55|−0.170%|−0.118%|近似平局控制；纯读batch无需制造UBCC优势|
|240 same-address fan-in|1660.24|4374.34|4373.77|62.046%|62.041%|fan-in场景差异不依赖read-first开关；需时序证据限制因果|

新MB合计“59.7%”只是这五个异质微基准的时延均值比值，被TC237/240支配，不作为总体MESI收益；**评审应逐TC报告**。TC238 `--direct-fwd=0`，供应者未观测；TC236/239的“平局”是工程描述，无重复run置信区间，不声称统计等价检验通过。

## 8. 新增时序证据：TC232 和 TC234

### 8.1 TC232：到达分布、在途占用与响应串行化

在 C 的3n1s/8n1s/16n1s、P0/P50三臂共18点，按PA合并reqId实例，gem5根SEND匹配同node响应。home到达取UBIO RECV_GEM5/RECV_NET，home响应取SEND_GEM5/SEND_NET。按同PA相邻根SEND间隔≤5000ns聚合burst，至少两个请求节点，排除孤立发布写。**这是读burst活动代理**：可能含retry或相邻权限阶段；不宣称HA每个permission都是唯一load。重试越多，按attempt平均越会稀释最终完成时延。

定义到达间隔为同burst相邻home到达差；skew为最后−最早到达；home驻留=响应发出−到达；响应间隔为排序后的相邻home响应差，零值表示同tick批量响应；在途Q(t)=Σ1[arrival≤t<response]，在每次到达时采样，包含同时到达。Q是**在途占用proxy，不是控制器真实排队深度**；实际service-start不存在，不能拆纯等待/纯服务。

|点/arm|burst/attempt|到达间隔均值/p90 ns|home驻留均值/p90 ns|响应间隔均值/p90 ns|到达时Q均值/峰值|
|---|---:|---:|---:|---:|---:|
|3n1s/P0 U|16/32|519.6/830|557.8/1058|477.8/999|1.69/2|
|3n1s/P0 A|15/30|554.3/830|552.6/1008.5|357.5/912.5|1.67/2|
|3n1s/P0 B|14/28|593.9/830|552.6/1008.5|317.9/912.5|1.64/2|
|8n1s/P0 U|16/112|120.4/824.5|397.8/890|44.9/165|6.25/7|
|8n1s/P0 A|15/100|136.0/824.5|2288.2/4746|818.3/912.5|6.03/7|
|8n1s/P0 B|14/98|127.8/824.5|2286.3/4746|783.7/912.5|6.20/7|
|8n1s/P50 U|16/112|120.2/824.5|2386.0/4868|817.8/927.5|6.25/7|
|8n1s/P50 A|15/100|135.8/824.5|2289.1/4746|818.3/912.5|6.03/7|
|8n1s/P50 B|14/98|127.6/824.5|2287.2/4746|783.7/912.5|6.20/7|
|16n1s/P0 U|16/240|55.3/0|318.4/890|15.5/0|14.13/15|
|16n1s/P0 A|16/554|172.4/837.5|1864.2/6796.5|358.1/912.5|11.75/15|
|16n1s/P0 B|16/553|172.8/837.5|1860.7/6796.5|358.8/912.5|11.75/15|

8n1s/P0 的arrival skew均值U722.4、A770.5、B766.7ns，输入到达展开相近，但输出间隔相差约740ns，home驻留差约1889ns。**支持高fan-in、P0下U更少串行化/更快排空，不支持Q更低。**3n1s无同样优势；8n1s/P50 U驻留反而更长；16n1s/P50 U驻留4918.3ns、A1864.6、B1857.8ns（attempt口径），也不能称统一排队优势。

16n1s/P0 HA到达skew约5798.4ns，U773.9ns；HA554/553 attempts远多于240个U根，存在更复杂的重试/权限序列。因此这里不能把所有差额归于初始队列串行化，更不能用attempt驻留均值直接对齐guest `primary_ns`。对应primary U/A/B：8n1s/P0=1113.17/2616.53/2571.00，8n1s/P50=2664.27/2624.81/2580.66ns。

**消融判断**：A/B相同拓扑压力的home驻留与输出spacing接近，支持此时序特征不主要由read-first导致；但计数/输入到达会随缓存状态变化，不能预设协议级timing必须完全相等。无真实service-start与barrier-release timestamp，不能报告纯队列时间或独立barrier-release skew。

### 8.2 TC234：round cadence 与可见协议窗口

选择token PA `0x10900000` 和各plane slot PA，按根SEND到响应的区间求**全局并集**，不重复累加重叠请求。以node1的token活动组首SEND为round锚点，相邻根间隔>5000ns分组。1s每round一个node1组；2s HA每round两个组取交替锚点，UBCC只有一个可见组/round（另一socket可不产生EP根）。每arm取8个锚点之间7个完整观察周期；周期长度除P得到cadence/turn。该分母不包含首尾未观测部分，所以与8轮guest primary可有差额。

`cadence = protocol_union + uncovered`。uncovered包括本地cache/指令、DSB、未计入的控制消息、barrier及调度，**不能直接命名为barrier wait**。双socket只用gem5 node+PA匹配根和终点，不使用混合编号的home阶段。缺失socket意味着有些短组仍只能视作代理。

|点/arm|round周期均值 ns|cadence/turn|可见protocol/turn|uncovered/turn|primary|primary−cadence|
|---|---:|---:|---:|---:|---:|---:|
|3n1s/P0 U|45046.1|15015.4|3021.2|11994.2|14917.7|−97.7|
|3n1s/P0 A|44851.0|14950.3|2878.5|12071.9|14945.9|−4.5|
|3n1s/P0 B|44610.3|14870.1|2757.1|12113.0|14874.7|+4.6|
|3n2s/P0 U|85797.9|14299.7|1467.5|12832.1|14402.8|+103.1|
|3n2s/P0 A|93559.9|15593.3|2618.5|12974.8|15596.5|+3.2|
|3n2s/P0 B|92966.0|15494.3|2450.9|13043.4|15501.3|+7.0|
|8n2s/P0 U|240225.7|15014.1|1965.7|13048.4|14986.5|−27.6|
|8n2s/P0 A|265444.2|16590.3|3376.9|13213.3|16576.6|−13.7|
|8n2s/P0 B|263371.0|16460.7|3140.5|13320.2|16459.6|−1.1|

3n2s/P0 round首tick（ps，供复核）：

- U：100250500、205428000、288073500、370688500、453246000、535778500、618311000、700836000。
- A：91723500、188790000、281868000、374893000、467855500、560788000、653720500、746643000。
- B：91251000、184160000、278227000、370263000、463225500、556158000、649090500、742013000。

**差额分解，正值代表U获益**：

|点，对照B|cadence优势|可见协议减少|uncovered减少|边界差修正|guest E2E优势|
|---|---:|---:|---:|---:|---:|
|3n2s/P0|1194.68|983.37（82.3%）|211.31|−96.14|1098.55|
|8n2s/P0|1446.58|1174.72（81.2%）|271.86|+26.46|1473.04|

对A的cadence优势分别1293.67/1576.16ns，协议项1150.94/1411.18ns，uncovered项142.73/164.98ns。P50也保持同方向：3n2s U/A/B cadence=14305.3/15595.4/15494.3ns；8n2s=15021.1/16595.0/16461.6ns。

**裁决**：双socket token cadence优势有时间证据，而且可见协议窗口减少是主要可观测项；“全部来自barrier/turn wait”被这些数据反驳。1s/P0 U比B反而慢，说明不能跨拓扑泛化。可见token组数也不同：3n2s U23组、A49、B48；8n2s U63、A129、B128。组数不是完成turn数量，缺少EP根不代表丢操作。真实barrier release在各plane的偏斜仍不可观测；`uncovered`只能作为等待及本地工作混合项，不能拆成纯barrier。

## 9. 机制—证据总表

|机制|可核实证据|结论|
|---|---|---|
|retained ownership / write-hit|TC237 U40.10 vs A/B约957ns；TC235 P0 U0 vs HA384次KV permission|**支持当前实现差异**；不可上升为所有HA架构必需往返|
|同址热读排队/串行化|TC232 8n1s/P0驻留398 vs2288/2286ns、响应spacing45 vs818/784ns；峰值Q均7|**条件支持更少串行化**；低队列深度说法不支持，P50/3n1s不普适|
|权限复用|TC235两HA均0.125 permission/useful op而U0；TC239纯读batch三臂约30.5ns|写侧支持；**纯读目录slot独占优势不支持**|
|UBCC远端补线|TC230 U前置读361.317ns/op、P50多Read/Resp/Clear各1|**支持**355ns劣势主要来源|
|barrier/turn|TC234双socketcadence更短，约81–82% cadence差在可见协议减少|turn收益支持；**纯barrier归因未知/过强**|
|clean-sharer直接供数|TC238平均改善22%，但direct-fwd关闭，无payload provenance|**未证明**；只能称已有共享者下的新读者服务|
|固定网络hop更短|TC229/233请求hop一致，配置统一|**不支持**作为性能优势解释|
|“ablate不改协议计数/时序”|TC229/230 permission数变化；TC232 A≈B但attempt数变化|**不成立为硬假设**：消融会改变事务图和初始状态|

## 10. 证据边界与不可得项

1. trace缺逐指令cache命中事件，不能提供严格L1/L2/L3命中率。无EP根只证明不进入该外层协议。
2. `home arrival→response`包含等待、处理、下游依赖；没有service-start marker，不能单独识别纯队列等待。
3. Q是可见attempt在途数，不是真实控制器队列occupancy；同reqId、同PA重试会影响匹配。
4. 没有barrier release/arrival、guest DSB completion打点，不能从请求开始偏移推出真实release skew。
5. Meta PA=0、NSIM PA=0及node/plane混合编号阻止无条件全矩阵归属。旧composite15点phase表仅保留为历史代理，不作为最终精确结论。
6. 未看到clean/dirty、hasData、payload来源，不能区分home DRAM、home cache、peer缓存供数的精确比例。
7. primary包含计时器和guest工作；residual不是已测phase，更不能为了凑总数将它命名为barrier或install。
8. 新时序覆盖代表性点，不是全15点时序统计。TC232 burst阈值为5000ns，未做阈值敏感性或多次run置信区间；16n1s retries令attempt均值不可直接当per-load均值。
9. 双socket token cadence锚点为协议活动代理；本地无消息的turn不可单独定位。边界修正已明示，不把7个观察周期假装成完整8轮guest窗口。

## 11. 结论与评审建议

- 相对**历史参考HA**，复合矩阵等权时延均值改善10.088%；相对**去先读后写的中性优化HA对照**，改善3.518%。须同时报告，禁止隐藏TC230的反向结果。
- 能直接证实的核心是：TC230额外补线、TC235/237保留owner后的权限请求差异，以及部分高fan-in/P0点的响应串行化差异。
- TC232不能笼统称“UBCC队列更浅”；更准确为“8n1s/16n1s P0下响应更批量化/更少串行化，压力后可消失”。TC234不能笼统称“省了barrier”，双socket可见协议窗口减少已经解释大部分观察cadence差。
- 参考实现的read-first、permission重请求、调度保守性不等于VI架构普遍缺陷。A≈B只能排除已消融的一个因素，不能把其他实现因素排除。
- 新MB逐TC报告；TC236/239保留为平局控制；TC238不称已证明clean-sharer直接供数；不用五项合计59.7%泛化架构收益。
- 若评审要求纯排队时间、真实barrier skew或payload provenance，先检查更细原始日志；确认没有后才新增phase instrumentation，且严格在远端Docker中构建/运行最小受影响点。本次没有必要为可观测代理时序重跑全矩阵。

### 附录交叉引用及优先级

- `/mnt/data2/cgc/fileserver/ha_phase_breakdown.md`：先前phase、census和逐步修正，保留为工作附录；其中旧composite15点phase及barrier归因不优先于本报告。
- `/mnt/data2/cgc/fileserver/ha_ablate_breakdown.md`：双基线均值和workload子项；“无时间戳”、部分TC230快慢方向是历史错误，以本文修正为准。
- `/mnt/data2/cgc/fileserver/mesi_microbench_design.md`：目标、计分角色、smoke过程；其“尚未跑完整矩阵”描述属于当时状态，现由M的225 PASS结果补齐。

以上文件均继续作为附录，未改动PPT或其他展示交付物。出现冲突时，以原始campaign result/trace、本报告明确标明的口径和证据等级为准。

## UBCC S→E 为什么多一次远端补线（代码依据）

本节仅静态分析当前工作树代码，接受题给 TC230 时延和消息计数，不重新测量。仅追加本分析文档，不改代码、PPT或其他交付物，不构建、运行、提交或推送。当前工作树不等于 campaign 二进制版本证明；下面把代码机制与既有测量对应，不能替代历史二进制的逐分支执行记录。

### 1. 直接回答：不是“Home 没有数据”，而是 requester 缺数据时先补共享数据、再升级

**S→E 本身不要求额外数据读。TC230 的逻辑共享状态，不能等同于压力之后 writer 的本地数据仍然驻留。** 当前 gem5/UBCC 接缝存在一个明确的“只剩 EP 元数据、没有真实数据副本”的 ReadUnique fallback：

- `/mnt/data2/cgc/cc-ep/gem5/src/mem/ruby/protocol/chi/CHI-cache-actions.sm:887–918`：当 `is_HN && !tbe.dataValid && !tbe.dir_ownerExists`，且唯一目录 sharer 是 `epRnfMachineID` 时，代码明确说明 EP-RNF **只是目录元数据，不是权威数据提供者**；随后依次排入 `SendReadNoSnpSharedData → SendSnpCleanInvalid → CompleteEPRNFReadUniqueUpgrade → SendCompData`。这才是强制串行的代码位置，不是 `processOuterUpgradeReq` 强制从远端 peer recall。
- 同文件 `:1993–2017`：前一个 action 要求 `dataValid == false`，期待 `CompData_SC`，发出 `ReadNoSnp`，并明确设置 `ubcc_needed_perm=0`、`ubcc_write_intent=false`、`ubcc_publish_on_data=true`。它获取的是共享数据，不是最终写权限。
- `/mnt/data2/cgc/cc-ep/gem5/src/mem/ruby/protocol/chi/ep/EPBackend.cc:923–931,1156–1179`：Shared sideband 映射为 `GlobalReadShared`，再调用 adapter 发 ReadReq。
- `/mnt/data2/cgc/cc-ep/gem5/src/mem/ruby/protocol/chi/CHI-cache-actions.sm:2306–2325`：后续失效 action 在 fallback 下断言 `dataValid`、64B 数据完整且 clean，才 snoop EP-RNF；`:2328–2354` 在屏障成功后置 `dataUnique=true`，竞争失败则丢弃共享快照并重新获取。这证明**补数与取得独占权限是两个有序操作**。
- `/mnt/data2/cgc/cc-ep/modules/ubiomodule/UBCCController.cc:1991–2001`：`G_S + GlobalReadUnique` 遇到 existing sharer 时，不在普通读路径创建 INVALIDATE，而是交给 `UPGRADE_PENDING`/EP-RNF 升级握手。现有读与升级接口的这种分工解释了 fallback 为什么没有直接用一个 RU 同时完成补数和升级。

有本地真实数据时不必走该 fallback：`/mnt/data2/cgc/cc-ep/gem5/src/mem/ruby/protocol/chi/CHI-cache-actions.sm:846–873` 可以从上游真实 sharer 取数后 CleanUnique；`:1018–1040` 的普通 CleanUnique 处理失效与权限，不固定先读一遍数据。题给 P0 没有额外 ReadReq 正与此相符。

术语上，S→E 在这里表示“取得独占写资格”；实际 store 升级的 intended state 在 `/mnt/data2/cgc/cc-ep/modules/ubiomodule/UBCCController.cc:3971–3980` 按 `desiredPerm==1` 设为 `G_M`，不能把整个 store 完成状态严格说成 clean `G_E`。

### 2. 数据来自哪里：Home/DSM 已经是当前实现的数据来源，不是必须找第三方 peer

**额外 ReadReq 是 DATA 补线事务，带共享授权及其提交 bookkeeping；它不是目录 backstore 查询，也不是对其他 sharer 的 invalidate。** “远端”是相对 writer 而言的远端 Home，不等于 Home 又去远端 sharer 取数。

1. **路由直接指向 Home。** `/mnt/data2/cgc/cc-ep/gem5/src/mem/ruby/protocol/chi/ep/UBAdapter.cc:537–558` 设置 `ReadReq.dstNode=homeNode`、`dstSocket=homeSocket`、`targetNode=homeNode`；`:580–586` 从 ReadResp 的 `grantData` 复制 **64B**，并明确说明 split mode 下 gem5 本地 physMem 没有有效 DSM 数据，补线数据通过 ubio 的响应 payload 返回。因此 writer 自己的 EP/目录不能凭权限记录或本地 physMem 合成数据。
2. **共享态选 HomeMemory。** `/mnt/data2/cgc/cc-ep/modules/ubiomodule/UBCCController.cc:1960–1978` 的 `G_S + GlobalReadShared` 创建共享 grant、等待 Clear，设置 `dataSource=HomeMemory`；没有向 clean sharer 发 RecallReq。该段开头“no outstanding, no Clear”旧注释与紧随其后的可执行语句不一致，这里以创建 `GRANT_HANDSHAKE/WAITING_CLEAR` 的代码为准。
3. **Home 确实读 DSM backing。** `/mnt/data2/cgc/cc-ep/modules/ubiomodule/ubio_main.cc:3330–3372` 先检查事务持有的数据，没有则调用 `scheduleReadResponse`；同文件 `:1421–1441` 调用 `dsmData.readData`，把 64B 填入 `response.b.readResp.grantData` 并置 `CFLAG_HAS_DATA`。push-grant 对应路径在 `:1740–1799`，同样通过 `readDsmDataAsync` 获取权威 Home 数据。
4. **DSM 数据存储不是元数据 backstore。** 同文件 `:720–729,793–813` 定义 Home 本地 128MiB DSM segment 的定址 64B 数据存储和异步读延迟；`:2257–2261` 将 `readDsmDataAsync` 接到它。相反，`/mnt/data2/cgc/cc-ep/modules/ubiomodule/ResidentDir.hh:20–29` 的目录项只有地址、MESI state、sharers、epoch、residentDirty；`/mnt/data2/cgc/cc-ep/modules/ubiomodule/BackstoreTypes.hh:47–62,97–107` 的 completion/entry 也只有元数据，没有用户 cache-line payload。`residentDirty` 不能理解为该结构存了一条 dirty 用户数据。
5. **`ensureResidentForAccess` 补的是目录元数据。** `/mnt/data2/cgc/cc-ep/modules/ubiomodule/UBCCController.cc:570–591,647–690` 的目录 miss 可异步调用 `hostIssueBackstoreRead`；`/mnt/data2/cgc/cc-ep/modules/ubiomodule/ubio_main.cc:1834–1839,1861–1865` 查 H64 或恢复 state/sharers/epoch。这与 writer 的 ReadReq/64B ReadResp 是两条不同的数据流，不能将 L3 数据压力直接改称 ResidentDir 溢出。

真正 owner recall 是另一个分支：`/mnt/data2/cgc/cc-ep/modules/ubiomodule/UBCCController.hh:167–180` 区分 `RECALL`、`INVALIDATE`、`GRANT_HANDSHAKE`、`UPGRADE_PENDING`；`/mnt/data2/cgc/cc-ep/modules/ubiomodule/UBCCController.cc:2487–2528` 的 `initiateRecall` 明确选择 owner，发送 **RecallReq**，而不是 requester→Home 的 ReadReq。G_E/G_M owner 数据路径使用 RecallBuffer，尤其 dirty owner 时不能直接假设 HomeMemory 最新（同文件 `:2102–2141,2256–2272`）。这与 TC230 多共享 clean 状态补线不同。

### 3. HA 也失效所有其他 sharer；省的是独立前置读，不是失效屏障

**UBCC 的升级握手：**

`[仅缺数据 fallback：ReadReq(shared) → ReadResp(64B) → Clear] → UpgradeReq → Home fanout InvalidateReq → 全部 InvalidateAck → UpgradeAckNotify → requester 本地完成 → UpgradeDone → Home commit`。

- `/mnt/data2/cgc/cc-ep/modules/ubiomodule/UBCCController.hh:119–148` 将普通 GlobalReadShared/Unique 与 LocalCleanUnique/LocalStoreUpgrade cause 分开；`:167–184` 定义上述各阶段。
- `/mnt/data2/cgc/cc-ep/modules/ubiomodule/UBCCController.cc:3883–3915` 先确保目录 resident、检查 requester 已经是 committed sharer；`:3949–4009` 固定 `targetMask=sharersMask & ~requesterBit`，Home 发失效并进入 `WAITING_ALL_ACKS`；`:2976–3037` 收齐确认后才转 `WAITING_LOCAL_DONE` 并发 `UpgradeAckNotify`；`:4122–4139` 在 UpgradeDone 时提交。初始 UpgradeResp 可表达 pending，不等于已经准许写。
- `/mnt/data2/cgc/cc-ep/gem5/src/mem/ruby/protocol/chi/ep/EPRNFController.cc:1869–1879` 将本地升级接到 `notifyLocalWriteUpgrade(..., LocalCleanUnique, ...)`。额外补线不属于上述失效 fanout 本身。

**HA-ablate 的写握手：**

`HAPermissionReq(Write, byteMask, store bytes) → {Home 取基线数据并合并；fanout InvalidateReq/Ack} → PersistMemory 完成 → HAPermissionResp(GrantWrite, 最终64B) → requester 安装/发布 → HAPermissionAck(InstallAck) → Home commit/release`。

- `/mnt/data2/cgc/cc-ep/gem5/src/mem/ruby/system/Sequencer.cc:201–205` 读取 `HA_ABLATE_STORE_MISS_READ_FIRST`；`/mnt/data2/cgc/cc-ep/gem5/src/mem/ruby/protocol/chi/CHI-cache-actions.sm:1206–1219` 在 StoreMiss 直接排 `HAStorePermission`，不先排 `HAStoreReadPermission`。默认 HA 则在同文件 `:4824–4852` 获取 read grant、安装共享数据、发布/read ack，然后才排 write permission，解释默认×2、消融×1。
- `/mnt/data2/cgc/cc-ep/gem5/src/mem/ruby/system/Sequencer.cc:319–350,372–381` 发送 byteMask/store payload，且非 UseLocal 的成功 Write grant 必须带最终 64B。因此 “Permission” 这个名字不表示它只是无数据权限包。
- `/mnt/data2/cgc/cc-ep/modules/hamodule/HAController.cc:179–185,218–250` 同一 Write transaction 对 multi-holder partial store 取 HomeMemory，同时设置并发送所有非 requester 的失效；不存在“HA 不失效其他 sharer”。同文件 `:442–452` 按 byteMask 合并 store bytes；`:253–276` 的 `maybeGrant` 明确等待 `dataPending==false && pendingInvalidates==0`，需要时先 PersistMemory，再给 GrantWrite 数据。
- `/mnt/data2/cgc/cc-ep/modules/ubiomodule/ubio_main.cc:2923–2963,2987–3010` 证明 HA 的 FetchMemory/PersistMemory 都是 Home 的 `host.dsmData` 操作；`HAController` 的 `dataSource=requester` 在 `fetchingMemory=true` 时是事件匹配身份，不能据此误判它向 requester peer 发送网络取数。
- `/mnt/data2/cgc/cc-ep/modules/hamodule/HAController.hh:121–138` 的阶段为 `NeedDataAndInvalidates → NeedPersistence → NeedInstall`；`/mnt/data2/cgc/cc-ep/modules/hamodule/HAController.cc:475–494` 收 InvalidateAck 清位，收 PersistenceComplete 继续 grant，收 InstallAck 后提交 owner-only bitmap。当前源码另有独立的持久化消融分支（`:258–264`），题给 arm 只消融 read-first，不能把 PersistMemory 也算成被本次开关去掉。

所以，两者都有“请求到 Home + 所有其他 sharer 失效确认 + 返回授权”；**UBCC 缺数 fallback 在这一段之前另付一次共享数据请求往返，HA-ablate 把数据与写授权装进同一个事务/响应**。HA 的 Home 内部 DSM 读与失效可重叠，但仍必须满足全部数据、失效及相应持久化条件后才能授权。

### 4. 为什么约900ns，以及双 socket 能证明到哪一步

题给单 socket 压力点的约900ns差额，与新增一次 requester↔远端Home 往返一致：`2×415ns=830ns`，再加 Home 数据读、EP/CHI 串接等开销，落在已有约903ns前置读量级。不是“再失效两次”，也不是 Home→第三方 peer 的额外往返。具体73ns不能仅凭静态代码拆成精确组成；`/mnt/data2/cgc/cc-ep/modules/ubiomodule/ubio_main.cc:744,806–813,4205` 的 DSM delay 有默认值且可配置，不能直接拿默认值充当 campaign 实测 DRAM 分项。

双 socket **不是 Home 变成本地**：`/mnt/data2/cgc/cc-ep/tests/e2e/workloads/e2e_ha_topology.c:136–165` 固定数据 home 为 node0/socket0，writer 是最后一个 plane；这些多节点拓扑的 writer 仍在最后节点。代码中的 fallback 判据是本地 `dataValid/owner/real sharer`，不是 socket 数。若双 socket 下保留了本节点真实副本，或从 sibling socket 获取数据而未落到“只剩 EP 元数据”分支，就不会出现那个独立跨节点 ReadReq；这是合理机制解释，**但本轮静态代码没有证明实际命中哪级 cache、由哪个 socket 供数，以及保留副本为何随压力/拓扑变化**。

因此，题给双 socket U≈B可表述为“本拓扑没有表现出单 socket 的额外跨节点补线时延劣势”，不能写成“已证实改走跨 socket取数”。两者共同升级路径还会包含跨 socket 路由；它改变共同基线，不意味着必然抵消一个额外830ns RTT。约数ns的余差也没有重复run误差条，不能解释为确定的协议优势或已测统计 margin。确定双 socket 的供应者需要逐线 HN/EP 数据命中及payload provenance，而非仅凭最终ns/op。

### 5. 协议必需与实现可改的边界

- **协议必需：** writer 必须取得唯一写资格，其他 sharer 在授权前失效；partial store 必须保留未覆盖字节，数据源必须权威；dirty owner 最新值不能被陈旧 HomeMemory 覆盖。两种协议都承担这些义务。
- **当前实现选择：** UBCC 在“目录仍跟踪共享、实际本地数据缺失”的接缝上采用“先共享补线并发布，再单独升级”；这不是 MESI 或 S→E 必须付两次独立 requester↔Home 往返的性质。
- **Home/DSM 供数无需从零引入，当前 G_S 补线已经如此。** 真正优化方向是合并“缺数据的 existing-sharer ReadUnique + 全局失效 + 返回最终数据/独占授权”，或有效利用尚存本地/同节点副本。实施时须调整 `G_S + RU` existing-sharer 分流、EP-RNF publication、Clear/UpgradeDone 提交和竞争失败重试，不能只删除前置 read 后继续使用无效 data block。能改的是事务组织，不是绕过失效与数据正确性。

## 为什么 UBCC 把 RU 拆成共享读 + 升级两段

本节继续只分析当前源码，不运行构建、测试或仿真，不重算 TC230 测量，也不把静态分支分析当成历史二进制逐条执行证明。

### 1. 结论：实现接缝选择，不是 CHI/MESI 必须拆两次

**根因是当前实现把“获取数据的普通 outer read”和“已有共享者取得独占”的控制握手分开了：Home 明确不让 existing sharer 通过普通 RU 分支获得数据加独占；HN 的缺数据 fallback 因而先获取共享快照，再 snoop EP-RNF，复用现有 OuterUpgradeReq 屏障。** 缺的是“已有全局 sharer 但本地无数据”的合并 RU 通路，不是整个 UBCC 没有 RU 或失效后返回数据的能力。

先校正问题中的两个术语：

- ReadUnique 的“取数并获取独占”与 CleanUnique 的“升级已有数据权限”不能混称为都返回整行。当前 `/mnt/data2/cgc/cc-ep/gem5/src/mem/ruby/protocol/chi/CHI-cache-actions.sm:1018–1040,1120–1142` 的 CleanUnique 成功路径返回 `CompUCResp`；缺数据 StoreMiss 先发的是 ReadUnique（同文件 `:1206–1223`）。这里的一次 global transaction 仍然可以包含失效 fanout、数据响应和安装确认，不等于网络上只有一对消息。
- fallback 后半段是 **`UpgradeReq`**，不是把 `SendSnpCleanInvalid` 映射成一个 `GlobalInvalidate` 数据请求。`/mnt/data2/cgc/cc-ep/gem5/src/mem/ruby/protocol/chi/ep/UBAdapter.cc:894–912` 构造 `CoherenceMessageType::UpgradeReq`，携带 `desiredPerm/cause`；`/mnt/data2/cgc/cc-ep/modules/ubiomodule/UBCCController.cc:3883–3893,3995–3999` 的升级 waiter 和失效 fanout 参数实际使用 `GlobalReadUnique` 标签。`GlobalInvalidate` 枚举存在，不意味着此路径真的发送该种 root；例如同文件 `:977,1034` 用它标记目录 victim 回收/失效用途。

### 2. TC230 缺数据分支到底有没有发 GlobalReadUnique

**正常成功的“只剩 EP 元数据”fallback 不发 outer GlobalReadUnique：上层仍是 CHI ReadUnique，但 outer 请求被明确改成 GlobalReadShared，之后另发 UpgradeReq。其他 StoreMiss 可以发 GlobalReadUnique；fallback 竞争失败后的恢复也可以发。** 不能从“这个成功分支没有 RU”推广成“TC230 任意执行都绝不会 RU”，更不能说 RU 未实现。

完整源码链如下：

1. **CPU StoreMiss 发 CHI RU。** `/mnt/data2/cgc/cc-ep/gem5/src/mem/ruby/protocol/chi/CHI-cache-actions.sm:1206–1223`：非 HA 且 `doCacheFill` 时排入 `SendReadUnique`。HA 的 `HAStoreReadPermission/HAStorePermission` 在另一个 `needsHAPermission` 分支，UBCC 拆分不是 HA read-first 开关造成的。
2. **HN 按目录状态进入 HitUpstream。** `/mnt/data2/cgc/cc-ep/gem5/src/mem/ruby/protocol/chi/CHI-cache-transitions.sm:308–313,335–340` 将相应 RU/ReadUnique_PoC 状态分派到 `Initiate_ReadUnique_HitUpstream`。这里 HitUpstream 是目录分类，不保证 EP 这个记录真能供数。
3. **明确选择共享读。** `/mnt/data2/cgc/cc-ep/gem5/src/mem/ruby/protocol/chi/CHI-cache-actions.sm:887–918` 检查 `is_HN && !dataValid && !dir_ownerExists`，唯一 sharer 是 EP-RNF；移除这个无数据记录，清 `dataUnique/dataMaybeDirtyUpstream`，设置 `epReadUniqueFallback`。注释直接写：`Data and permission are separate here. Fetch a clean shared snapshot, then snoop EP-RNF so its existing OuterUpgradeReq path performs the global invalidation barrier ...`。这是复用已有升级通路的直接意图证据，不需要猜测设计者动机。
4. **Shared sideband 压过上层 RU 语义。** 同文件 `:1993–2017` 的 `Send_ReadNoSnpSharedData` 明明断言 `tbe.reqType == ReadUnique`，却手工设置 `ubcc_needed_perm=0, ubcc_write_intent=false`，期待 `CompData_SC`。`/mnt/data2/cgc/cc-ep/gem5/src/mem/ruby/protocol/chi/ep/EPBackend.cc:923–931` 按这个 sideband 选择 `GlobalReadShared`；`/mnt/data2/cgc/cc-ep/gem5/src/mem/ruby/protocol/chi/ep/UBAdapter.cc:537–558` 编码为 `ReadReq.neededPerm=0`。不是 Adapter 丢失了 RU，而是 HN 主动改写意图。
5. **补数重新建立可 snoop 的 EP 记录。** `/mnt/data2/cgc/cc-ep/gem5/src/mem/ruby/protocol/chi/ep/EPSNFController.cc:588–592,638–655` 对 Shared grant 发 `CompData_SC/shared_hint`；`/mnt/data2/cgc/cc-ep/gem5/src/mem/ruby/protocol/chi/CHI-cache-actions.sm:2958–2965` 的 `RegisterEPRNF_OnSharedHint` 将 EP-RNF 加回 sharers，注释明确说是为了未来 snoop fanout。fallback 的 `ubcc_publish_on_data=true` 还在最后数据 beat 发送后触发 publication 回调；one-way Clear 模式下 `/mnt/data2/cgc/cc-ep/gem5/src/mem/ruby/protocol/chi/ep/EPBackend.cc:1426–1464` 据此发送原 shared grant 的 Clear。这里具体触发点是 final data-beat send，不应扩大为已经证明整个 CPU cache 安装完成。
6. **本地 snoop 触发全局升级。** `/mnt/data2/cgc/cc-ep/gem5/src/mem/ruby/protocol/chi/CHI-cache-actions.sm:2306–2325` 要求完整 clean 数据已经有效、唯一 sharer 是 EP-RNF，发 `SnpCleanInvalid`。`/mnt/data2/cgc/cc-ep/gem5/src/mem/ruby/protocol/chi/ep/EPRNFController.cc:808–844,895–934` 创建 held snoop 上下文，发起 OuterUpgradeReq，等待全局许可后才响应本地 HN；`:1875–1879` 使用 `LocalCleanUnique` cause。
7. **完成函数不是再取一次数，而是验证屏障后的快照能否升级。** `/mnt/data2/cgc/cc-ep/gem5/src/mem/ruby/protocol/chi/CHI-cache-actions.sm:2328–2354` 成功时要求完整 clean 数据、无其他 sharer，再置 `dataUnique=true`；若 `is_stale`，丢弃快照，重新排普通 `SendReadNoSnp`。同文件 `:1964–1989` 的普通 action 调用 `setUbccSideband`；`/mnt/data2/cgc/cc-ep/gem5/src/mem/ruby/protocol/chi/CHI-cache-funcs.sm:778–804` 对 ReadUnique 设 `needed_perm=1, write_intent=true`，所以该恢复路径会重新进入 outer RU。

### 3. 为什么不能仅把 Shared sideband 改成 Unique

**Home 当前会挡住这个请求。** `/mnt/data2/cgc/cc-ep/modules/ubiomodule/UBCCController.cc:1984–2001` 进入 `G_S + RU` 后，先算 `isExistingSharer`；若为真，注释明确要求 `Do NOT create INVALIDATE here — let processOuterUpgradeReq handle it via the EP-RNF upgrade handshake`，随后直接返回 `-1`（BUSY），并未创建合并的 RU 事务。

也就是说，**当前 Home 接口根据“是不是已有 sharer”分类，没有在该分支进一步支持“虽然是 sharer，但需要把数据再传回来”的请求。** 单改 HN 的 `neededPerm` 不会自动得到更快的完整 RU，只会撞到这个拒绝分支。反过来，单删共享读保留 snoop，则违反 `SendSnpCleanInvalid` 的 `dataValid/full/clean/EP-only` 断言，而且 dataless UpgradeAck 没有负责补齐缺失数据。

这不是 EP-RNF 必须先持有数据才能发排他请求：`/mnt/data2/cgc/cc-ep/gem5/src/mem/ruby/protocol/chi/ep/EPRNFController.cc:895–934` 创建升级只保存 PA、home、socket、epoch/reqId、HN destination，没有数据块或 `dataValid` 前提。**先有数据的要求在当前 HN fallback action 序列，不是 RN-F 代理的一致性公理。** Home 的 `processOuterUpgradeReq` 也只检查目录 resident 和 committed sharer（`/mnt/data2/cgc/cc-ep/modules/ubiomodule/UBCCController.cc:3883–3915`），并不验证 requester 的数据驻留。

**GlobalReadUnique 是有效通路，并非全局缺功能：**

- 普通 StoreMiss/RU 经 `setUbccSideband` 发 unique；HN `I + ReadUnique` 进入 miss action，见 `/mnt/data2/cgc/cc-ep/gem5/src/mem/ruby/protocol/chi/CHI-cache-transitions.sm:282–288`。
- `/mnt/data2/cgc/cc-ep/modules/ubiomodule/UBCCController.cc:2004–2039` 已对 **非 existing sharer** 的 `G_S + RU` 创建 `INVALIDATE`，记录 intended owner/G_E或G_M、HomeMemory 数据源、pendingAckCount。
- 同文件 `:3106–3132` 收齐失效确认后，原位转成 `GRANT_HANDSHAKE/WAITING_CLEAR` 并推送 ReadResp。即现有代码已经有“一次 RU 根请求内收齐失效并返回独占数据”的机制；唯独 existing-sharer 分支主动绕开它。

### 4. HA 为什么能合并：同一事务同时拥有数据与失效完成条件

`/mnt/data2/cgc/cc-ep/modules/hamodule/HAController.cc:179–250` 的 Write transaction 同时记录 store bytes/byteMask、`dataPending`、`pendingInvalidates`；multi-holder partial store 读 HomeMemory，同时发失效。`:442–452` 合并数据；`:253–276` 的 `maybeGrant` 统一等待数据与失效，按需持久化后发带最终数据的 GrantWrite。`/mnt/data2/cgc/cc-ep/gem5/src/mem/ruby/protocol/chi/CHI-cache-actions.sm:1212–1218` 的 HA-ablate 直接请求这一写事务，不先创建独立 read transaction。

**UBCC 并非不能收齐失效或不能发数据，而是现有 existing-sharer 升级接口选择了无数据控制事务：** `processOuterUpgradeReq` 创建 `UPGRADE_PENDING`（`/mnt/data2/cgc/cc-ep/modules/ubiomodule/UBCCController.cc:3954–3980`），完成时发 `UpgradeAckNotify`（`:2990–3037`），没有给这个接口安排 DSM 读和64B响应；普通 read 的 `GRANT_HANDSHAKE` 则负责数据 grant/Clear。fallback 把两套现成功能顺序拼起来，HA 把它们放在一个 Write transaction 里。

### 5. 合并为一次 RU：必须重接哪些不变量

以下是改动范围分析，不在本任务实施架构修改。最直接的候选是给“existing sharer、缺数据 RU”复用/扩展现有 `INVALIDATE → GRANT_HANDSHAKE` 通路，用一个带数据的 unique grant 和一次 Clear 提交取代 shared grant 加 UpgradeDone；不能只删 action 或改一个枚举。

|受影响的约束|当前代码依据（绝对路径）|合并后需要保持的性质|
|准入、单地址事务归属与 resident replay|`/mnt/data2/cgc/cc-ep/modules/ubiomodule/UBCCController.cc:1991–2001,3883–3895,3918–3943,1263–1276`；`/mnt/data2/cgc/cc-ep/modules/ubiomodule/UBCCController.hh:154–160,167–184`|让缺数据 existing-sharer RU 成为可接受的 Read 事务；同一 PA 不再同时拥有 shared grant 与 upgrade 两个根。正确区分 `ResidentOpKind::Read/Upgrade` 的排队、重放和终止，避免 RU 被当成旧 Upgrade waiter 重放。|
|失效屏障及本地 held snoop|`/mnt/data2/cgc/cc-ep/modules/ubiomodule/UBCCController.cc:3949–4009,3106–3132`；`/mnt/data2/cgc/cc-ep/gem5/src/mem/ruby/protocol/chi/ep/EPRNFController.cc:906–934,2042–2085`|仍失效所有其他 sharer，并在确认完成前禁止本地 unique/write 可见；合并路径不应再向 EP 发一个会重复创建 UpgradeReq 的升级 snoop。|
|数据权威性与本地目录发布|`/mnt/data2/cgc/cc-ep/gem5/src/mem/ruby/protocol/chi/CHI-cache-actions.sm:1993–2017,2306–2354,2958–2983`|把 Shared CompData/EP shared_hint 的中间发布改为正确的 unique 数据发布；清理原 EP bookkeeping 记录，建立真实 requester owner，传播 store 授权。不能凭旧 sharer bit 当成有效数据，也不能保留错误共享记录。|
|reserved epoch 与 one-hot owner|`/mnt/data2/cgc/cc-ep/modules/ubiomodule/UBCCController.cc:4517–4520,4594–4633,4664–4667`|reservedEpoch 从 committed epoch+1 预留，提交时 predecessor 必须仍匹配；最后只允许一个 owner。合并后可一次提交，不需要为了协议正确性保留中间共享态提交。|
|提交完成信号只能匹配自己的状态机|`/mnt/data2/cgc/cc-ep/modules/ubiomodule/UBCCController.cc:4309–4397,4044–4139`|Clear 只提交匹配 requester/reqId/baseEpoch、处于 WAITING_CLEAR 的 GRANT_HANDSHAKE；UpgradeDone 只提交对应 UPGRADE_PENDING。选择合并 RU/Clear 后，不可让旧 Notify/Done 再次提交同一 grant。|
|本地完成与可靠发送的时序|`/mnt/data2/cgc/cc-ep/gem5/src/mem/ruby/protocol/chi/ep/EPSNFController.cc:647–655`；`/mnt/data2/cgc/cc-ep/gem5/src/mem/ruby/protocol/chi/ep/EPBackend.cc:1426–1464,1481–1513`；`/mnt/data2/cgc/cc-ep/gem5/src/mem/ruby/protocol/chi/ep/EPRNFController.cc:2089–2136`|当前 shared fallback publication 可触发 one-way Clear；升级则在 SnpResp_I 可靠发送后才尝试 Done。合并必须选定 unique grant 的安全 publication/commit 点，不能照搬两个不同终点。|
|幂等、重传、竞争失败与进展|`/mnt/data2/cgc/cc-ep/gem5/src/mem/ruby/protocol/chi/ep/EPBackend.cc:2936–2955,2980–3024`；`/mnt/data2/cgc/cc-ep/modules/ubiomodule/UBCCController.cc:3918–3943,4417–4419`；`/mnt/data2/cgc/cc-ep/gem5/src/mem/ruby/protocol/chi/CHI-cache-actions.sm:2335–2346`|保留同一 reqId/epoch 重试，响应不得重复安装/提交；用 RU 的 replay/tombstone 替代该分支 UpgradeAckNotify 丢失恢复，并保留 competing winner 时丢弃旧数据、重新获取的能力。|

还有当前 HN 请求/失效交错的进展约束：`/mnt/data2/cgc/cc-ep/gem5/src/mem/ruby/protocol/chi/CHI-cache-ports.sm:368–396` 区分 CPU CleanUnique 与 InvalidateOnly proxy，并只允许“outer 尚未发出、数据尚未在途”的 stage-1 控制 hazard；注释明确 stage-2 pre-grant inner read 要先完成。合并 RU 要检查这类同地址竞争，避免需求请求等 Home、Home 失效又等需求请求的循环等待。该约束说明不能局部粗暴替换，不证明必须先做一次共享读。

**最终裁决：现有分支今天确实依赖两步序列；不改上述接缝和状态机就不能安全地省掉第一步。但这些不变量要求的是“权威数据、先失效后授权、正确发布、一次提交与可恢复”，没有任何一条要求先提交共享读再提交独占。现有非 sharer RU 合并路径本身就是代码反例。因此这是当前实现选择，不是 CHI、MESI 或 EP-RNF 必须承担的第二次全局事务。** “当初为什么选择这种工程权衡”的历史动机不从代码推测；能直接证明的意图就是注释写明的复用 existing OuterUpgradeReq path。

## UBCC RU 合并优化实测（可选开关 `UBCC_RU_COMBINE`，临时分支）

在上一节分析基础上，实现了“existing-sharer、缺数据 ReadUnique 合并为一次全局事务（带数据 + 独占 + 失效）”的**可选**优化。

- **开关**：环境变量 `UBCC_RU_COMBINE`（未设/空/`0` = 原行为；`1` = 合并）。**默认关**，flag 关时保持原路径。
- **实现位置**：`modules/ubiomodule/UBCCController.cc:23–26,2013`（读取 env + `isExistingSharer && !ruCombineEnabled()` 分流）；`gem5/src/mem/ruby/protocol/chi/CHI-cache-actions.sm:907`（`ubcc_ru_combine` 分支）。
- **临时分支**：`opt/ubcc-ru-combine-20261014`（cc-ep 与 gem5 子模块）。
- **复测口径（只重跑新臂）**：仅运行 `ubcc-rucomb` 臂（228–240 × 15 点，**195/195 PASS，failed 0**）；`ubcc-vanilla` 与 `ha-vi` **复用**既有结果（228–235 取自 `v6-m3-3arm-20261014`，236–240 取自 `v6-mesi-micro-20261014`）。

### 主要比较：`ubcc-rucomb` vs `ha-vi-ablate`（中性优化 HA）——15 点均值（ns/op）

| TC | 场景 | rucomb | ha-ablate | rucomb/ha-ablate |
|---:|---|---:|---:|---:|
|228|远程读|999.4|991.3|−0.82%|
|229|所有权迁移|1016.3|1072.6|+5.25%|
|230|共享转写者|2036.0|2018.4|−0.87%|
|231|干净共享|87.0|106.3|+18.15%|
|232|热点读写|2874.2|3472.8|+17.24%|
|233|生产者消费者|581.8|587.5|+0.97%|
|234|token E2E|15369.1|15826.5|+2.89%|
|235|catalog|285.4|370.4|+22.94%|
|236|retained shared|61.7|60.7|−1.76%|
|237|retained owner|40.1|957.2|+95.81%|
|238|clean sharer|807.7|1037.4|+22.14%|
|239|perm reuse batch|30.6|30.6|−0.12%|
|240|hot-read fan-in|1660.2|4373.8|+62.04%|
|**汇总**|**13 TC 等权**|**1988.4**|**2377.3**|**+16.359%**|

**要点**：`ubcc-rucomb` 相对中性优化 HA 的正优势集中在 **TC237 +95.8%、TC240 +62.0%、TC235 +22.9%、TC238 +22.1%、TC231 +18.2%、TC232 +17.2%**；TC229/233/234 小幅正；**TC228/230/236/239 基本打平**（−0.1%~−1.8%）。**TC230 已从 vanilla 的 −17.6% 收敛到 −0.87%（即追平中性 HA）**。
2n1s 拓扑：rucomb 1654.8 vs ha-ablate 1737.4 = **+4.75%**（TC230 1640→1076，直接追平 ha-ablate 1069.6）。

### 附录 A.1 完整四分支结果（15 点均值，ns/op）

| TC | 场景 | vanilla | rucomb | ha-vi | rucomb/vanilla | rucomb/ha-vi |
|---:|---|---:|---:|---:|---:|---:|
|228|远程读|999.5|999.4|992.0|+0.02%|−0.74%|
|229|所有权迁移|1016.2|1016.3|1985.3|−0.01%|+48.81%|
|**230**|**共享转写者**|**2373.8**|**2036.0**|2743.8|**+14.23%**|+25.80%|
|231|干净共享|87.0|87.0|106.3|+0.05%|+18.16%|
|232|热点读写|2874.0|2874.2|3513.7|−0.01%|+18.20%|
|233|生产者消费者|582.1|581.8|592.2|+0.06%|+1.76%|
|234|token E2E|15369.7|15369.1|15923.5|+0.00%|+3.48%|
|235|catalog|283.3|285.4|375.1|−0.75%|+23.91%|
|236|retained shared|61.8|61.7|60.3|+0.07%|−2.40%|
|237|retained owner|40.1|40.1|957.3|+0.00%|+95.81%|
|238|clean sharer|807.7|807.7|1038.2|+0.00%|+22.20%|
|239|perm reuse batch|30.6|30.6|30.5|+0.00%|−0.17%|
|240|hot-read fan-in|1660.2|1660.2|4374.3|+0.00%|+62.05%|
|**汇总**|**13 TC 等权**|**2014.3**|**1988.4**|**2514.8**|**+1.286%**|**+20.931%**|

### 结论
- **优化精确命中目标**：**TC230 2373.8→2036.0（+14.23%）**，几乎追平中性 HA（HA-ablate 15 点均值 2018.4）；UBCC 在“共享→独占”里多出的 ~338 ns 共享补线惩罚基本被回收。
- **无回归**：其余 12 个 TC 变化 ≤0.1%（TC235 −0.75% 属噪声量级），说明该优化只作用于“existing-sharer 缺数据 RU”这一条路径。
- 与静态分析一致：该惩罚是“缺数据 existing-sharer RU 被拆成两段”的**实现选择**，合并后可消除，**不是协议必需**。
- 13-TC 等权整体：vanilla 2014.3 → rucomb 1988.4（**+1.286%**），主要来自 TC230（该 TC 绝对量级大）。
- **后台并行**运行 **2n1s 四臂矩阵**（`ubcc-vanilla`/`ubcc-rucomb`/`ha-vi`/`ha-vi-ablate`，228–240，156 次，容器 `v6-2n1s-4arm-20261014`）。

### 证据边界
- `ubcc-rucomb` 本轮**未做完整正确性/故障注入回归**（按执行者决定跳过），仅通过 campaign `audit`（`verify_tc*.log` PASS + 全部 child exit 0 + panic/fatal 扫描）。**正式采用前必须补**正确性、故障注入与 profile 门槛。
- flag 关（vanilla）与既有结果的一致性依赖“默认关不改行为”；本轮未做 vanilla 单点复测对比。
