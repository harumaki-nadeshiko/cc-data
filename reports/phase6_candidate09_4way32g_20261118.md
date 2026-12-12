# P6 candidate09：4路×32GiB复现，压力保护终止

## 结果

已执行6批、24个独立run：**14 PASS、9资源OOM、1 PRESSURE_GUARD停止、0已确认非OOM协议FAIL**。
未达到32个，因为宿主memory PSI升高触发保护；第7/8批未启动。
原18/17 FAIL保持不变，资源OOM和保护停止均不算原失败同根因复现。

配置冻结：candidate09、2n1s、YCSB64tx/节点、cross100、rucomb0、phase-markers、drain、
43200s timeout、32MiB/file、512MiB/run。每run独立workspace/IPC/session/out。
label为`uf09q32-bBB-rRR-64off`，容器名`p6-<label>`。
每批4个cpuset依次0–15、16–31、32–47、48–63。
未操作gunicorn/lab-web/user@1006服务或Tier A清理容器，未改systemd/oomd配置；
未改协议或commit，未跑5-seed。

## 预算及压力保护

|组件|数量×上限|
|---|---:|
|run|4×32GiB|
|sampler|最多2×4GiB|
|controller|2GiB|
|offline|4GiB|
|watcher|512MiB|
|合计配置cap|**142.5GiB ≤160GiB**|

MemorySwap与Memory相同，不以swap扩大额度。本任务自己的容器配置较高oom_score_adj，
没有调整其他进程oom设置；这不是systemd-oomd服务豁免，不能保证外部负载永远不触发oomd。

启动前要求MemAvailable至少200GiB加全部配置预算；执行中每15s读宿主/proc/meminfo和PSI。
保护阈值：MemAvailable<200GiB，或some avg10≥1%，或full avg10≥0.1%。
达到阈值禁止新run，先保存精确PID清单再终止自身campaign活跃run。

6864次压力样本：MemAvailable最低 **784.760GiB**；最大some/full avg10均 **0.65%**。
触发样本timestamp=`1794943823.8788133`：

```
MemAvailable=940539617280 bytes (~875.946GiB)
some avg10=0.65 avg60=0.32 avg300=0.07
full avg10=0.65 avg60=0.32 avg300=0.07
pressure_high=true, reserve_breached=false
```

因为full avg10越过0.1%停止，不是因200GiB保留线被突破。
停止后采样some/full avg10恢复0。没有访问服务，因此不声称独立审计了gunicorn生存状态；
本任务已保留宿主压力/停止证据，未通过服务登录或重启验证。

初期cgroup.events路径遇到namespace相对路径问题；已启动512MiB只读watcher，
在每个run内部读其自身`/sys/fs/cgroup/{memory.events,memory.current,memory.peak,memory.pressure}`，
每30s保存。它只访问本campaign容器，未读取服务cgroup。

## 每label最终收据

下表省略统一前缀`uf09q32-`及后缀`-64off`。PASS的sim取最大drain end_tick/1e12，
其余取最后线程采样tick/1e12，非ROI。所有PASS有64/64、自然退出、ring/WAL/drain等检查。
OOM全部Docker State.OOMKilled确认；终态summary优先Docker证据，修正旧status中的RUNNING。

|label|cpuset|状态|commits0/1|wall(s)|sim(s)|最后保存memory.peak GiB|
|---|---|---|---|---:|---:|---:|
|b01-r01|0–15|OOM|20/29|29971.299|0.342007709|32.00|
|b01-r02|16–31|OOM|62/53|29362.162|0.344007709|32.00|
|b01-r03|32–47|OOM|40/41|29262.392|0.342007709|32.00|
|b01-r04|48–63|PASS|64/64|9904.063|0.105130178|21.08|
|b02-r05|0–15|PASS|64/64|9773.235|0.101172890|19.42|
|b02-r06|16–31|PASS|64/64|9824.167|0.103106431|20.98|
|b02-r07|32–47|PASS|64/64|10250.962|0.108844734|20.05|
|b02-r08|48–63|PASS|64/64|10557.029|0.110674397|18.89|
|b03-r09|0–15|PASS|64/64|9893.589|0.102268352|18.68|
|b03-r10|16–31|OOM|7/8|28601.767|0.336007709|32.00|
|b03-r11|32–47|PASS|64/64|10192.018|0.106552317|21.52|
|b03-r12|48–63|OOM|51/46|29082.683|0.339007709|32.00|
|b04-r13|0–15|PASS|64/64|10073.154|0.105894480|19.70|
|b04-r14|16–31|OOM|53/57|29567.626|0.343007709|32.00|
|b04-r15|32–47|OOM|46/52|29318.857|0.340007709|32.00|
|b04-r16|48–63|PASS|64/64|9322.018|0.096663163|19.77|
|b05-r17|0–15|PASS|64/64|9302.913|0.097618282|18.57|
|b05-r18|16–31|PASS|64/64|10069.787|0.104792822|19.25|
|b05-r19|32–47|PASS|64/64|9695.016|0.103225101|21.09|
|b05-r20|48–63|PASS|64/64|10144.480|0.105490934|20.11|
|b06-r21|0–15|PRESSURE_GUARD_STOP|63/55|28814.481|0.334007709|31.30|
|b06-r22|16–31|PASS|64/64|10489.047|0.108933548|17.80|
|b06-r23|32–47|OOM|12/14|28797.504|0.342007709|32.00|
|b06-r24|48–63|OOM|2/1|27767.928|0.329007709|32.00|

按批：b01=1PASS/3OOM，b02=4PASS，b03=2PASS/2OOM，b04=2PASS/2OOM，
b05=4PASS，b06=1PASS/2OOM/1保护停止。
没有非OOM FAIL，因此不因协议FAIL启动停止流程；实际停止原因只有压力保护。

## 活现场及责任边界

从启动监控成功提交、tick和insts，提交600s不增或tick/insts180s不增时触发只读采样。
最多2个4GiB采样器，map遍历有界，禁止inferior函数调用、pretty-printer和自动Python脚本。
记录精确PID后分别读取UBCC、EP/ORDER、guest提交寄存器及私有/cache页面，离线原ELF解码。

第1批现场已确认重复txn（不是仅报告sleep/yield）：

|run|两次capture|node0 txn/seed|node1 txn/seed|共同字段|
|---|---|---|---|---|
|r01|1794809973 →1794815401|txn22 /25118804315754|txn1099511627807 /268973061214790|commits20/29、pendingResponses0；abort_lock由false转true|
|r03|1794812338 →1794815961|txn42 /99737378992945|txn1099511627819 /32476487763960|commits40/41、pendingResponses0；query/seed不变|

它们此后继续底层操作但提交不再增加，最终资源OOM；不能认定原18/17的唯一根因。
32GiB下正常run峰值约18–22GiB，长期重试run增长到32GiB，说明6GiB确实过低，
但现在也证实问题不是简单提高cap就能消除：活锁与内存增长需要分开诊断。
候选修复方向仍是Executor重试backoff独立RNG/锁释放记账和gem5历史责任/allocator生命周期，
目前没有固定PA/owner及分配调用栈因果链，不应先改协议。

## 压力停止的精确进程

触发时r23已OOM退出，r21仍运行。stop-plan记录：
容器`p6-uf09q32-b06-r21-64off`，宿主init2511454；
仿真host PID：network2511907、UBIO2511917/2511931、gem52511944/2511957。
容器namespace PID：8、10、16、22、28。
先打印并保存清单，再逐个kill -9。runner随后清理并写receipt；stop-verification确认容器退出。
未使用pkill/killall，没有处理其他容器。结束核查本campaign无运行run或sampler，
controller/watcher均自然结束。没有继续第7/8批。

## 证据与SHA

远端根：`/mnt/data-xfs/cgc/cc-ep-remote/p6-ru-fix-20261113`。
本轮目录`until-fail09-4way32g/`：`final-results.json`、`results.md`、
`pressure.jsonl`、`pressure-guard.json`、`cgroup-events.jsonl`、`stop-plan.json`。
每label有真实result、环境/命令、PC/phase/drain、memory-cgroup及退出前captures。
原始bin/core/cache保留远端；封存`until-fail09-4way32g-sealed/`已回拷
`build/tigon/existing-sharer-ru-20261113/until-fail09-4way32g-sealed/`。

- gem5 `17e06989cc86b7f3d964d96a69629f4386588e523f849fe5eb078da0495cd253`
- UBIO `4f2fc05fad59395ae3124f5c70d8c9c0da52d832ce9907f16150b22f05bdba2c`
- guest `4bfa44e8b3e635b7ff6451cccc3c1960d0f95e28f52baea9146bcc7384314b0c`

未宣称gunicorn不会被未来任意外部压力影响；本轮以200GiB保留线、142.5GiB cap和PSI提前停止
减少自身压力。下一步先离线分析已捕获的重试/内存增长现场，不自动恢复大规模复现。
