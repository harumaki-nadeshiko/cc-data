# A end barrier: reuse SyncWaitManager + Barrier*, rerun P0/P1

## 结论

本轮把结尾业务 barrier 从宿主文件轮询改为现有 `sync_wait` /
`SyncWaitManager` / `BarrierReached` / `BarrierRelease` 机制，并取消 runner
写 `snapshot.request`。

结果：

- P1 六格业务 **6/6 PASS**；
- P1 snapshot **6/6 完整**；
- 之前 `YCSB 2n1s 64off` 缺失的 node1 EP/Adapter barrier 文件，本轮为 **24/24**；
- P0 fault injection PASS，真实 post-barrier ReadReq 被捕获；
- P0 32tx regression PASS，24/24 snapshot；
- 所有 P1 均为 `NATURAL_EXIT`，无 OOM gate 失败。

## 实现变化

### guest 结尾 barrier

`apps/tigon/business_barrier.h` 不再写 `nodeN.arrived` 或轮询 `release`，改为：

```text
business_end_barrier(node, nodes)
  mask = (1 << nodes) - 1
  sync_wait(mask, 1)                  // ARM syscall 436
  print P6 BUSINESS BARRIER ... state=enter|released
```

`M1_BARRIER_MASK_KIND=node` 由 runner 设置，2-socket 时由
`normalizeBarrierMask()` 展开为 plane mask。

`apps/tigon/prepare.py` 与 `apps/tigon/build_retry_guest.py` 注入
`business_end_barrier(FLAGS_id, context.coordinator_num)`。

`configs/phase3/syscall_manifest.json` 增加 `sync_wait` 到 allow 列表；否则
SE 返回 `-ENOSYS`。

### runner

`apps/tigon/run_sim.py`：

- 不再设置 `TIGON_BUSINESS_BARRIER`；
- 不再创建 `nodeN.arrived` 或写 `release`；
- 不再写 `snapshot.request-N` / `snapshot.final-N`；
- 只读 `guest.log` 的 `P6 BUSINESS BARRIER ... state=enter|released`；
- 检查 commits、oracle、workers joined、guest error、OOM；
- 记录 `barrier_nodes` / `barrier_released_nodes`，不参与放行。

### snapshot 触发

snapshot 由 barrier 事件本地触发：

- `modules/ubiomodule/ubio_main.cc`：本地 end-barrier `BarrierReached` 进入
  `admitBarrier()` 时，写 host/h64/metarnf/ha 的 `-barrier` 文件；
- `build/tigon/isolated/gem5` 的 `EPBackend` / `UBAdapter`：socket0 在
  `sendBarrierReached()` 前调用 `printOuterOrderState(false, true)`，写
  ep/adapter 的 `-barrier` 文件；
- final snapshot 仍在 exit callback 写；
- 没有外部 `snapshot.request` 触发。

## 候选身份

候选：`build/tigon/existing-sharer-ru-20261113/a-endbarrier-20261129/`

- UBIO `9c78f16eaf4dc6f06d613efc316517d6a001a26c9420627bb724fd47b5c15dab`
- gem5 `c030009fef83e5a5cddcca083dce4ca8518da929928b5d8cdbea517256e5962c`
- TPC-C guest `4744fd87a70e9d89404988e51f5857670e9502f5b067b15065fe4830a64cd09f`
- YCSB guest `ea734104ddfe7a6280c58ecdad1de290cd622ebb45eb3d73c02dfddcc15986a0`

guest 构建目录：

- `build/tigon/endbarrier-tpcc-20261129/`
- `build/tigon/endbarrier-ycsb-20261129/`

P0 fault UBIO：`build/tigon/a-p0-fault-endbarrier-20261129/ubio`。

gem5 的 barrier-trigger 修改位于 `build/tigon/isolated/gem5`（`build_ru_candidate.py`
实际构建树），没有回写 `gem5/` 子模块。

## P1 六格结果

|label|配置|cpuset|commits|wall s|snapshot|结果|
|---|---|---:|---:|---:|---:|---|
|e1a|TPC-C 2n2s 32 off|0-9|64|4454.037|44/44|PASS / NATURAL_EXIT|
|e1b|YCSB 2n1s 64 off|10-19|128|16294.472|24/24|PASS / NATURAL_EXIT|
|e1c|YCSB 8n1s 32 on|20-31|256|34360.731|96/96|PASS / NATURAL_EXIT|
|e2a|TPC-C 2n2s 32 on|0-9|64|4300.210|44/44|PASS / NATURAL_EXIT|
|e2b|YCSB 2n1s 32 on|0-7|64|9012.294|24/24|PASS / NATURAL_EXIT|
|e2c|YCSB 2n1s 64 on|10-19|128|15093.282|24/24|PASS / NATURAL_EXIT|

全部：

- `barrier_nodes` 与 `barrier_released_nodes` 覆盖全部节点；
- `pre_barrier_failures=[]`；
- `oom_gate_passed=true`；
- `post_barrier_status=NATURAL_EXIT`；
- 无 `snapshot.request-*` 文件；
- 无 `business-barrier/nodeN.arrived` / `release` 文件。

`e1a/e2a` 的 44 份为 2n2s 的 EP node 级 + 其余 socket 级组合；`e1c` 96 份为
8n1s 六角色 ×8 ×barrier/final。

## P0 结果

### fault2

`build/tigon/p0f2`：

- `BUSINESS_BARRIER_PASS`
- `POST_BARRIER_NODE_SHUTDOWN`
- wall 4389.892s
- `test_post_barrier_read_hit=true`
- 12 份 barrier snapshot（六角色 ×2 node）完整
- post-barrier 实际 ReadReq：`pa=0x17fff000`, `reqId=1353`,
  `owner=fault-home-response-suppression`,
  `phase=READ_RECEIVED_NO_RESPONSE`, home 0 / requester 0
- `post-barrier-fault.jsonl` 9 条
- final snapshot 只出现 2 份（node1 先退出），node shutdown 时不伪造 final

### regression32

`build/tigon/p0r`：

- `BUSINESS_BARRIER_PASS`
- `NATURAL_EXIT`
- wall 12343.798s
- 24/24 snapshot
- `test_post_barrier_read_hit=false`

## 本轮修复的两个问题

1. `sync_wait` 最初被 Phase-3 manifest 拒绝，guest 返回 `-38 (ENOSYS)`，
   barrier 不释放。已把 `sync_wait` 加入 `configs/phase3/syscall_manifest.json`
   的 allow 列表。
2. 当前 Docker 是 cgroup v1，`business_acceptance.memory_snapshot()` 原先只读
   v2 `memory.events`。已增加 v1 fallback：
   `memory/memory.usage_in_bytes`、`memory.max_usage_in_bytes`、
   `memory.failcnt`、`memory.oom_control`，并标注 `evidence_source=cgroup-v1`。
   这不是豁免 OOM；只修正证据路径。

## 验证

`apps/tigon/verify_endbarrier.py` 在 Docker 内检查：

- 六格 result、barrier 到达/释放、commits、pre-barrier failures、OOM、自然退出；
- 逐角色/节点/socket/stage 的 snapshot 文件完整性；
- snapshot JSON、`total == emitted + truncated`、cap；
- 不存在 `snapshot.request` / `arrived` / `release` 控制文件；
- P0 fault snapshot 与 fault 记录；
- P0 regression 24/24。

输出：`build/tigon/endbarrier-sealed-20261129/summary.json`，`status=PASS`。

`apps/tigon/test_business_barrier.py` 改为契约测试：检查 header 使用
`sync_wait`，runner 不含 `snapshot.request`，并确认只观察 guest marker；
Docker 内通过。

旧 `test_business_barrier.py` 的文件 barrier fixture 不再适用，已替换为上述
契约测试；真正的 barrier 执行由 P0/P1 覆盖。

## 未改变/仍未关闭

- 原始 pre-barrier `18/17` 仍为 `PRE_BARRIER_LIVENESS_OPEN`，本轮未复现也未修复；
- barrier snapshot 仍是 `atomic_barrier_cut=false` 的本地异步观测；
- HA 非空路径仍是合成 fixture，不是 HA 业务验收；
- post-barrier node shutdown 下不写 final，符合“不伪造 final”；
- 本轮是 host 文件 barrier 清理和新机制复跑，不是新协议版本；
- 未 commit/push/reset/checkout，未修改 gunicorn/lab-web/user@1006/systemd-oomd。

## 证据目录

- `build/tigon/endbarrier-sealed-20261129/summary.json`
- `build/tigon/e1a` … `build/tigon/e2c`
- `build/tigon/p0f2`, `build/tigon/p0r`
- `build/tigon/a-endbarrier-20261129`（候选）
- `build/tigon/endbarrier-tpcc-20261129`, `build/tigon/endbarrier-ycsb-20261129`
- `build/tigon/a-p0-fault-endbarrier-20261129`
- `apps/tigon/verify_endbarrier.py`, `apps/tigon/test_business_barrier.py`
