# YCSB 8n A-barrier pre-barrier NONPASS：停止原因复核

## 唯一可证结论

**原run在持续提交期间被手工提前停止，不是已证实的pre-barrier死锁/活锁。**
原FAIL不改判PASS，但原因应记为`MANUAL_STOP_INCOMPLETE_WITH_PROGRESS`，不能继续
称作“已确认18083s stall”。一次同配置同三项binary SHA重跑，未改协议/A语义，
23617.424s完成32×8、barrier8/8、BUSINESS_BARRIER_PASS，全部gem5/UBIO自然exit0。
没有证据表明barrier控制消息丢失，也没有证据要求协议修复。

另纠正前报告：17份pre-barrier-pid-*.bt.txt全部是`ptrace: Operation not permitted`，
不是成功线程栈。旧文件保留，不能凭文件名宣称已有栈证据。

## 1. 精确输入与位置

原容器`p6-a-barrier-ycsb-8n-on0`，远端campaign根
`/mnt/data-xfs/cgc/cc-ep-remote/p6-ru-fix-20261113/`下
`business-barrier-matrix-20261124/a-barrier-ycsb-8n-on0/`；
run=`sim-8n1s-1795603628181297676`。

配置：8node×1socket，每node1worker，32tx，TwoPLPasha，keys16/query=rmw/
read_write_ratio50/cross_ratio100，ru_combine0，markers/drain，timeout43200；
P6_ACCEPTANCE_SCOPE=business_barrier；64GiB，cpuset0–127，与当时另6个case共用。
不是8n64tx，也不是此前2n1s64的18/17输入。

* gem5 SHA `6ab4135da00c606bb63f32413df9f0e582d69998ce2c314fca0557793034959c`
* UBIO SHA `e67b384a7c3b62ca6f9ef3bc5a681a22570c4a6b2a9760233501374118781672`
* barrier guest SHA `3b7f5ea878b263c3731ab0c37b7c92c2bde42788d96347e565ed156c58e52077`

停止前namespace PID：network10，UBIO0–7=12/30/36/42/50/54/60/66，
gem5 0–7=73/78/80/82/84/86/88/90。容器OOMKilled=false，最终exit1；
原stop ps显示全部进程尚在，不是节点提前正常退出。result部分exit=-9源自手工
kill，不能当作自然崩溃。原观察期没有完整PSI/调度证据，不能把慢速唯一归因CPU争用。

## 2. 逐节点真实协议/业务进展

由phase_stats.jsonl实际事务事件和PC sidecar计算，不以tick增长替代提交证明。
最后PC统一采样tick=68008226000，live更晚约688004e5；两种时间点不混用。

|node|最后commit|commit tick|commit wall秒|距停止秒|末phase|CPU3 insts|CPU3最后PC|
|---|---:|---:|---:|---:|---|---:|---|
|0|29|67443762500|17665.717|417.374|run_begin|21270072|0x42913c|
|1|29|67775507000|17764.846|318.245|run_begin|20128281|0x424544|
|2|32|62353373500|16185.997|1897.094|run_end|25951401|0x4b73e4|
|3|32|64426404500|16782.608|1300.483|run_end|24920234|0x4f6a48|
|4|28|68395831000|17941.910|141.181|run_begin|18321449|0x41635c|
|5|27|68282367500|17908.723|174.369|run_begin|19223284|0x41635c|
|6|32|61018647500|15821.461|2261.630|run_end|25654354|0x4b73e4|
|7|26|68260150000|17901.231|181.860|run_begin|18646043|0x416358|

例如node4最后五笔24→28分别在16088、16977、17280、17598、17941s；node7
22→26分别在15879、16556、17126、17567、17901s。最后18083s停止显然不能证明
长时间全局无提交。60e9→68e9窗口每个CPU3 insts都增长，增量约231万–575万。

所有node均无`P6 END BARRIER`，control目录没有arrived/release。未完成节点还在
业务，已完成2/3/6处于Coordinator join或worker process_request尾流，而非进入
business_end_barrier后丢消息。不能只根据32tx推断worker已join。

ELF匹配addr2line：CPU0 PC0x573940=__pthread_clockjoin_ex；CPU3 0x4b73e4=
Executor::process_request（private source/core/Executor.h:353）；0x42913c=
platform::load（apps/dsm/platform.h:60）；0x424544=load_byte(:131)，
0x41635c=store_byte(:134)。PC抽样不是完整guest栈，也不能命名锁owner。

## 3. 最后责任状态不是持久孤儿证明

|node|EP ordinary/children/clear|Home outstanding|Home live ordinary/clear/permission|
|---|---|---:|---|
|0|69/1/0|0|0/0/0|
|1|32/0/0|0|0/0/0|
|2|3/0/0|0|0/0/0|
|3|40/0/0|1|1/1/0|
|4|3/1/1|1|1/0/1|
|5|37/0/0|1|1/1/0|
|6|23/0/0|0|0/0/0|
|7|17/1/0|0|0/0/0|

全部Home pending_requesters/resident_waiters/tombstones/atomic_active/waiters/
tokens/turns/continuation credits均0。Home3/4/5 oldest_order_age分别205000、
815000、845000 tick，不能把一次短龄活动快照称永久WAITING_CLEAR。
目标PA/reqId并未记录在这三条live摘要，BT失败且已停止，不能补造身份。
node0残留的最近RU日志为PA0x1002a0c0、parent9280，阶段complete且
local_publication=1，不是blocked；各node blocked计数均0。

## 4. 与a06 8n32 PASS及独立重跑对照

|run|guest|off/on|wall秒|结果|
|---|---|---|---:|---|
|a06m-8n1s-32off /1795416437052058671|旧a06 997e0e28…|off|20622.083|原完整PASS|
|a06m-8n1s-32on /1795416437498916540|旧a06 997e0e28…|on|20112.495|原完整PASS|
|原A /1795603628181297676|barrier 3b7f5ea8…|off|18083.091|手工中止NONPASS|
|诊断重跑 /1795623624166166611|同barrier 3b7f5ea8…|off|23617.424|BUSINESS_BARRIER_PASS|

历史两PASS也是32tx、cross100、keys16等相同业务参数，所需wall本已超过原A停止
时刻；不同调度/guest不能严格性能比较，但反驳“18083秒已足以判stall”。
未证明与8n64旧liveness同根因；未证明barrier引入了回归。

重跑容器`p6-a-ycsb8-diagnosis-r1`，目录`a-ycsb-8n-diagnosis-20261124-r1/`。
三binary SHA、runner/sim_config从原输入复制不修改；64GiB/cpuset0–127/43200s，
仅额外允许SYS_PTRACE与seccomp=unconfined便于必要时采集，未附加实际trace改变协议。
本次独立运行，没有重建。监控每180s检查真实commits，持续增长至32×8；全员
barrier到达，pre_barrier_failures=[]。8 gem5及8UBIO自然exit0，八份drain均true；
network在runner清理前为None，不声称其自然退出。容器最终exit0/OOMKilled=false。
没有手工停止新run、没有新失败栈可采集；不为制造证据延长正常运行。

## 5. 代码定位与原因分类

* barrier入口：apps/tigon/business_barrier.h::business_end_barrier；私有
  business-barrier-ycsb-20261124/source/bench_ycsb.cpp中位于c.start返回之后。
* Coordinator/Executor等待发生在此调用之前，32提交不等于所有join和清理完成。
* 原runner timeout43200并未到期；外部手工kill导致result FAIL。原18083s不是
  程序自报stall阈值。唯一确定的终止原因是外部提前中止，而不是协议或barrier失败。

建议只修诊断/停止判据：逐节点未达目标commit的无进展时间、phase和责任年龄
结合判断；已达目标的node应按join/清理状态判断。不要按总wall或某node停在32
触发全局kill。此建议本轮未实施，A语义与协议未改。

## 6. 证据和风险

原始封存不变：business-barrier-sealed-20261124/a-barrier-ycsb-8n-on0。
新增审计：`build/tigon/a-prebarrier-audit-1795623623228677726/audit.json`，包括
完整last-five事务时间线、逐worker窗口inst delta、17个ATTACH_DENIED标记。
新增对照封存：`build/tigon/a-prebarrier-diagnosis-sealed-20261124/`，298文件SHA
全部验证通过，含rerun/a06-off/a06-on的result/phase/PC/live/配置/前后ps。

原run被kill后无法证明“若继续一定PASS”，故旧FAIL保留；独立重跑PASS只能证明
当前输入可完成，不证明所有交错无故障。旧run缺成功BT和完整资源时间序列，
无法给短期延迟唯一微架构原因；无证据需要强清锁或修改协议。
原18/17未复现/未证明修复，A验收不改变其状态。
本轮仅新增只读分析/封存脚本及报告，无协议/A修改，无commit/push/reset/checkout，
Docker-only，未修改禁止操作的服务。
