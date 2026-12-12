# 第 1→4 类修复与 smoke：失败门停止

## 结论

- 构建成功；单元测试 142/142 通过。**四类没有全绿，smoke 门不通过。**
- 发现真实 FAIL 后停止全部 smoke；没有运行完整 609；没有 Git commit/push。
- 保留全部严格 verifier 判据、scope/terminal/EOF/cycle 检查与 TEST-ONLY primitive gate。
- 远端目录：`cgc@10.129.163.38:/mnt/data-xfs/cgc/cc-ep-remote/remaining-design-smoke-20261101`。

## 真实 FAIL

`short-tc262-ack-loss-split-ISH-ordinary-2n1s-optimized-s101`

- run：`logs/early-tc262/runs/p1-1291e3c862183e87501c-80b79fb4c0`。
- `verify_tc262.log`：`FAILED: 'socket'` / `MISMATCH: 'socket'` / `>>> TC262 FAILED <<<`。
- `EPBackend::noteTestOnlyQueueAck()` 的新增 ACK_DROP/ACK_DUPLICATE/LATE_CLEAR 事件缺少 `socket` 字段。
- 另有未修完的问题：capacity-2/default 汇总 `ackLost=0 ackDuplicated=0 lateClearTicks=0`。
  当前只在 `sendClearReq()` 绑定真实 grant Clear 事务，后续 cached-store 阶段没有触发此路径。
- capacity-1 已真实收到并丢弃 ACK，重发相同 Clear tuple 两次，Home 幂等响应；实测
  `ackLost=1 ackDuplicated=1 lateClearTicks=20000001 oldTombstoneTicks=10000000`。
  这些证据不构成整个 testcase PASS。
- 同期定向 `short-tc262-data-reorder-split-ISH-ordinary-2n1s-optimized-s101` strict PASS，
  run：`logs/early-tc262/runs/p1-73125885d7cb50127b69-94278efe3e`。

## smoke 计数

请求集合 24+12+6+22+36，去重后 93 项。主 smoke 完成 5 PASS；提前定向验证完成
data-reorder 1 PASS、ack-loss 1 FAIL。合计 **6 PASS / 1 FAIL / 32 STOPPED / 54 NOT_RUN**。
STOPPED 与 NOT_RUN 都没有 strict verdict，不冒充 DUT FAIL 或 PASS。

|分组|PASS|FAIL|未取得判定|
|---|---:|---:|---:|
|TC260 OSH/SY 24|0|0|24|
|TC262 data-reorder/ack-loss 12|1|1|10|
|原 6 TIMEOUT|0|0|6|
|原 22 tooling ERROR|0|0|22|
|36 项回归样本|5|0|31|

逐项未通过身份与停止原因：远端 `logs/smoke/failure-gate-nonpass.tsv`。
分组及全部收据：`failure-gate-summary.json` / `failure-gate-results.json`。

主 smoke 已完成的 5 项：

1. `short-tc261-store-order-split-ISH-ordinary-8n1s-vanilla-s101`
2. `short-tc261-store-order-split-ISH-ordinary-8n1s-optimized-s101`
3. `short-tc259-dmb-osh-split-ISH-ordinary-8n1s-optimized-s101`
4. `regression-regression-2n1s-tc246-vanilla-llsc-s101-t1`
5. `regression-regression-2n1s-tc246-optimized-llsc-s101-t1`

主调度峰值 366 槽；提前定向两个 2n1s 项使用 10 槽，总计不超过 384。
watchdog 保持 5s/120s。所有执行都在 `ubcc-dev:ubuntu20.04` 中。

## 构建 SHA256

唯一一次 gem5+UBIO 集成构建，Docker 容器 `remaining-design-build-20261101`，退出 0。

```text
a21c398918582ae4d0347351d36b51e472ca3d8a4de4f14530b0951a926d23dc  build/ARM/gem5.opt
000d37d743344c0459f4f4b4238a0a535a448fbd7158df017a8d364a49742943  build/bin/ubio
94f3e65cb2ce20257611eab1cff2b4f80d7ef70e10b1a0f5af2ec6367d401b89  build/bin/networksim
ee203c5f325fd320f328bf5e009556887f6c05619772e5bc6a071719a8bd1a13  build/bin/barrier_manager
```

后两项复用未修改产物；workload 复用已有 1000 轮冻结产物，负例保持原 3 轮合同。

## 单元测试

`logs/remaining-design-unit.log`：
remaining_design 7、order_injection 8、protocol_watchdog 41、memory_order_verify 37、
phase1_wrapup_matrix 27、compact_evidence 13、closed_evidence 9；合计 142/142。
另通过 `bash -n tests/e2e/run_multi.sh` 和 Python 语法检查。

单元测试成功没有覆盖到 ACK 事件完整 schema 与 cached-stage fault binding；真实 smoke 已揭示此缺口。

## 本次修改文件

- `protocol/TestOnlyOrderFaults.hh`
- `gem5/src/mem/ruby/protocol/chi/ep/{EPBackend.cc,EPBackend.hh,UBAdapter.cc,UBAdapter.hh}`
- `gem5/src/mem/ruby/system/Sequencer.cc`
- `modules/ubiomodule/ubio_main.cc`
- `scripts/run_phase1_wrapup_matrix.py`
- `scripts/checker_admission.py`
- `scripts/stop_logged_processes.py`
- `scripts/run_remaining_design_smoke.py`
- `scripts/finalize_remaining_design_smoke.py`（停止后报告工具，不属于运行中源码）
- `tests/e2e/{memory_order_verify.py,protocol_watchdog.py,run_multi.sh}`
- `tests/e2e/{test_remaining_design.py,test_phase1_wrapup_matrix.py,test_closed_evidence.py}`
- 本报告。

## 实施内容与尚未验收部分

1. 精确注册异步 Clear ownership gate；pending-grant 删除前校验注册状态、完整路由、
   epoch/session/stream/seq。普通 Clear 继续由 polling 独占消费。
2. 真实 STR payload 接收缓冲：后发 payload 先入接收槽，按原架构顺序派送 cache APPLY。
   ack-loss 改为真实收到包的 drop 和真实 Clear transport 重发；**后续阶段未覆盖，事件字段不完整**。
3. TC260 初始 24000s、acquire-rmw-relay 初始 12000s，按并发档位区分 calibration；
   保持 checker/drain 与 120s 无逻辑进展门分离。全长验收未完成。
4. SQLite 实际 VM-work 进度加索引 phase；统一主 DB/外排/DAG scratch；串行 checker 资源准入；
   reader 同时限制压缩与解压工作量；消费进度与 DUT 停滞分离；producer 先停、sink 后收尾；
   临时路径仅 ENOENT 容错。22 项完整验收未完成。
