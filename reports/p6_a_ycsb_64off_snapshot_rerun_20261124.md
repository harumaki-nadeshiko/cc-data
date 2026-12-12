# s05 YCSB 2n1s 64off barrier snapshot 重跑

## 结论

原 P1 的 `p1s05-ycsb-2n1s-64-on0` 缺 node1 两份 barrier snapshot，**重跑同配置后未复现缺失**。

重跑结果：

- `BUSINESS_BARRIER_PASS`
- barrier `2/2`
- commits `64/64`
- wall `9156.09s`
- `post_barrier_status=NATURAL_EXIT`
- `pre_barrier_failures=[]`
- `oom_gate_passed=true`
- responsibility snapshots：**24 个文件**（12 barrier + 12 final）
- 缺失的 `snapshot-ep-1-0-barrier.jsonl` 和 `snapshot-adapter-1-0-barrier.jsonl` 均已生成

## 缺失原因判断

原失败不是文件被删除，也不是协议失败：

- `snapshot.request-1` 存在；
- node1 的 host/H64/MetaRNF/HA barrier snapshot 存在；
- node1 EP/Adapter 的 final snapshot 也存在；
- 只有 node1 EP/Adapter 的 barrier snapshot 未落盘。

最符合证据的解释是 **barrier snapshot 请求与 gem5 侧 EP/Adapter 退出/最后一次轮询的竞态**：

- runner 观察到 node1 到达 barrier 后写 `snapshot.request-1`；
- UBIO host 侧轮询到了并落盘；
- EP/Adapter 侧在请求被观察到之前已经走到 final/exit；
- 因此 final 有，barrier 没有。

这是观测触发/落盘竞态，不是业务事务失败，也不是 coherence 责任丢失。重跑成功说明它不是确定性协议问题，但原失败收据仍保留，不能改成 PASS。

## 证据

远端重跑：

```text
/mnt/data-xfs/cgc/cc-ep-remote/p6-ru-fix-20261113/p1-s05-rerun-20261124/p1s05-rerun-64off/
```

真实 result：

```text
.../build/tigon/sim-2n1s-1795881232270947311/result.json
```

原 P1 失败：

```text
reports/p6_a_p0_p1_20261124.md
build/tigon/p1-s05-sealed-20261124/p1s05-ycsb-2n1s-64-on0/
```

## 验收边界

- 原 P1 六格仍记录为业务 6/6、snapshot 5/6。
- 重跑 64off 为 24/24 snapshot，但不覆盖原 run。
- 若验收允许“重跑替代”，则当前 s05 业务与 snapshot 都可达到 6/6；若不替换，原批仍是 5/6。
- 仍需决定是否修复 snapshot 触发/退出竞态，使同一 run 稳定产出全部 barrier 文件。
- 原始 18/17 仍为 `PRE_BARRIER_LIVENESS_OPEN`，不受本重跑影响。
