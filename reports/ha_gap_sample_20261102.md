# HA 缺口修复与本地抽样复测

## 结果

本机 Docker `ubcc-dev:ubuntu20.04`；最终第 6 轮 **25/25 PASS**，960.508 秒。
峰值 4 个并发项、27 槽；没有提交或推送。未修改 verifier 判定条件。
本报告不将抽样通过扩展为全矩阵通过。

## 原始证据与改动

通过指定 SSH 读取远端 failing-set.csv、comparison.json、failure-evidence.json，
并读取以下原始日志片段（路径前缀为历史 HA retest 的 runs/）：

* `p1-45c63a3076e1002918a7-ccac21bcc8/ubio_tc254_n7_s0/stdout.log:270-272,604`：
  reqId=14 HA Read，internalId=21 向 requester 自召回，ordinary_pending=1。
  同目录 `gem5_tc254_node0/stderr.log:85783,85806`：B seq=7 store，召回已 drain，原请求持续重发。
* `p1-d8c51aab1235736fd008-55ff5ca5ad/gem5_tc264_node0/stderr.log:179447-179455,445720`：
  stop 已 WRITE_GRANTED/STORE_MUTATE/WRITE_ACK，CPU1 继续对旧 stop acquire load。

历史 18 FAIL：`EPBackend.cc:884-980` base-read → `HAController.cc:281-295`
singleton recall → `CHI-cache-transitions.sm:1033-1049` BUSY demand，形成闭环。
新增 HAReadRecall_Hazard：仅 HA HN 且 backend 有同址在途 base-read 时触发；
独立 snoop TBE 保留 demand 的数据和协议义务，真实上游探测或无持有者证明后响应，
CompAck 后恢复 demand。Home 原有 latest-data/persist/InstallAck 规则未删改。

历史 12 TIMEOUT：`HAController.cc:309` 排除整个 requester node，
`EPBackend.cc:381-397` 又豁免整个 sourceSocket，漏掉同 socket sibling L1。
新增 prepareHAWritePublication，在 store callback 前遍历全部 socket，
仅豁免 writer cache；Busy entry 不释放，暂停新请求并轮询已接纳操作排空；
撤销 non-writer reservation。recordHAInstall 不再直接释放跨 socket entry。

抽样暴露并修复的附加问题：

1. HA 依赖召回提前 blanket 清除 reservation，导致 TC254 B 首轮 SC 失败。
   第 2 轮 `p1-8d85f0880917408c47b8-ed1b03cb42` guest node0 第 8 行 status=1。
   EPBackend 的依赖 base-read 不再执行 blanket 清除；实际 CHI snoop 撤销不变。
2. HA legacy 长等待中，年轻 LL 越过旧 LL/SC 改写 reservation。
   第 4 轮 `p1-6e26926c53186495b6ef-75b48580af` stderr 压缩证据：
   CPU1 generation18 在 tick44500500 返回 0x18040100 的 LL，
   tick44518000 又返回 0x18040000 的 LL，tick46327000 旧 SC success=0。
   Sequencer::makeRequest 仅在 HA legacy 下阻止年轻 LL 越过已在途 LL/SC。
   增补 0x40100 的诊断，不改变判定。
3. 流式 checker 原生 reader 不支持 gzip，输入却包含 `.oev.gz`。
   第 1 轮 verify_tc264.log:1 报 missing actual fence cut histories；
   两个 gem5 压缩日志实际有 106+2538 条 ORDER-FENCE。
   check_streaming_order.py 在真实磁盘无损解压并完成 gzip CRC/EOF 校验后交给原 checker。

## 每轮

|轮|PASS|FAIL|STOPPED|NOT_RUN|首次失败|
|---|---:|---:|---:|---:|---|
|1|8|1|3|13|HA i16 TC264 2n2s，gzip 输入未解码|
|2|12|1|3|9|HA i04 TC254 legacy 2n2s，B 首轮 SC 失败|
|3|15|1|3|6|HA i00 TC254 legacy 2n1s，年轻 LL 替换 reservation|
|4|0|1|2|22|HA i00，补充诊断确认两条 LL 返回顺序|
|5|1|2|1|21|HA i00；并发 i02 同时完成失败，单挡 SC 不足|
|6|25|0|0|0|完整通过|

所有轮次保持独立 manifest/results/summary；首失败后停止接纳并终止其他活跃项。
第 4 轮起仅调整调度优先级，使 legacy 故障先执行，不改变轮数或启动超时。

最终样本（全部 seed101）：

* HA TC254 legacy/token，各 2n1s、8n1s、2n2s，10 轮，共 6 项。
* HA TC264 split-ISH 三拓扑，wide-ISH 2n1s，10 轮，共 4 项。
* HA TC241 lse/llsc、TC242、TC249、TC253、TC246，100 轮，共 6 项。
* HA TC250/251/252 token-cancel-safety，3 轮，共 3 项。
* UBCC 原索引 00/07/12/19/25/57，共 6 项。

各项精确参数、进程合同、退出状态及 checker 收据见最终 manifest/results 和 runs/。

## 单测与文件

Docker 编译 gem5 成功；HA controller reference 单测 PASS（新增自召回不得提前授权、
错误 requestId、持久化与 InstallAck 顺序测试）。gzip/plain/full-reference CLI 等价单测 PASS。
存在原有编译 warning，无编译错误。

改动文件：

* gem5/src/mem/ruby/protocol/chi/ep/EPBackend.{cc,hh}
* gem5/src/mem/ruby/system/Sequencer.{cc,hh}
* gem5/src/mem/ruby/protocol/chi/CHI-cache{,-actions,-ports,-transitions}.sm
* scripts/check_streaming_order.py
* scripts/run_ha_gap_sample.py
* tools/ha_controller_reference_test.cc
* tests/e2e/test_streaming_order.py

## 准入与限制

已达到本任务要求的一轮完整抽样 PASS，可进入全 HA 矩阵验证；尚未获得全矩阵资格结论。
没有重跑全部 195 项、seed202/303、所有历史重复映射项。UBCC 仅做 6 项回归。
HA publication 当前使用稳定私有 cache entry 撤销与 Busy 排空；
同址 sibling TBE 自身等待排在 writer InstallAck 之后的 Home 请求时，仍存在等待环风险，
本样本不覆盖该组合，不能宣称该一般并发情况已解决。
HA recall hazard 的真实 dirty 上游、并发替换和迟到响应组合仍需定向覆盖。
本次未完成 HAController/hamodule 所有错误恢复路径的穷尽审计。

## 输出

`/mnt/data2/cgc/cc-ep/logs/ha-gap-round{1..6}-20261102/`

最终：`logs/ha-gap-round6-20261102/summary.json`、`results.json`、`manifest.json`、`scheduler.json`。
构建日志 `logs/ha-gap-build*-20261102.log`；单测日志
`logs/ha-gap-unit-20261102.log`、`logs/ha-gap-gzip-unit-20261102.log`。
