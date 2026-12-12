# R2 第二步：新增日志与远端实采

## 交付与复现范围

- 远端主机：`cgc@10.129.163.38`。
- 仓库：`/mnt/data-xfs/cgc/cc-ep-remote/se-phase1`。
- 实采目录：`logs/r2-debug-collect`；本地镜像：`/mnt/data2/cgc/cc-ep/logs/r2-debug-collect`。
- 容器：`r2-debug-collect-run`，镜像 `ubcc-dev:ubuntu20.04`；已结束。
- 只运行归因的 **33 个失败项**：E=12、F=13（含 HA TC250 LSE fatal）、G=6（含 HA TC255 LSE fatal）、H=2。没有重跑原 PASS 项。
- 所有项 `rounds=50, seed=101`，同一份 gem5/ubio/networksim，各项 ELF SHA 保存在 `matrix_item.json` / `result.json`。
- `summary.json`：`total=33 completed=33 pending=0 PASS=0 FAIL=33`。这是日志步骤复现原失败，不是修复失败。
- `collection-audit.json`：12 panic / 2 fatal / 19 verify；全部子进程退出码与 guest 目录齐全，只有一套 build，采集结束二进制未变化；19 项诊断 verifier 重放仍全部退出 1。
- 未改协议判断、原证据计数更新、fatal 或通过条件；未 commit/push。

## 构建与冻结二进制

所有编译、参考测试、脚本测试在本地 Docker 中；全部仿真在远端 Docker 中。
构建首次遇到新增打印的 `cmdString()` 字符串类型错误，修正 `.c_str()` 后续编完成，最终只产生并部署一套二进制，采集中未重建。
构建原始日志：本地 `logs/r2-debug-build.log`；4 个参考测试通过，26 个 SE/矩阵脚本测试通过。
远端脚本测试结果：实采目录的 `script-tests.log`，`Ran 26 tests ... OK`。

| 文件 | SHA256 |
|---|---|
| `build/ARM/gem5.opt` | `23faf4b016ced222e2b0690a6d3c86f85356ecbf2c62074bb40de4fee8f962da` |
| `build/bin/ubio` | `16a6d242aec080c6d6aa4a25b5ee3b3e2464ed8efb94183d813690910375a6ea` |
| `build/bin/networksim` | `1ad3c660d3e9c60d890143b4e537d52946d1c50bfc9863c618bc2e01abbde750` |

本地 `build/m1/SHA256SUMS` 与远端 `logs/r2-debug-remote-SHA256SUMS` 一致。已同步相关源码、`build/ARM/gem5.opt`、`build/bin/*`、`build/m1`、scripts/tests/configs/tools/protocol/modules。

## 本步骤改动文件与插桩位置

以下行号对应本次最终源码，不是归因表旧行号。

| 文件 | 日志点 |
|---|---|
| `gem5/src/mem/ruby/system/Sequencer.cc` | 115 模式 manifest；1380 首次 context 映射；247 HA 类型不匹配 fatal 前打印；517/549 legacy LL/SC；616 真实失效；1442/1459 token LL/SC 回调；1762 eviction；1794 token revoke；1846 ISA 本地失败（含 guard 不满足）；1876/1896 取消前后；1937 公共 cause 输出；1956 控制关联；1972 无阈值退出汇总 |
| `gem5/src/mem/ruby/system/Sequencer.hh` | 观测接口、独立诊断计数；不供协议/验收判定使用 |
| `gem5/src/arch/arm/isa.cc` | 728 LOCKFLAG hook；1860/1908/1924 区分真实 snoop 与显式清除；1949 ISA 本地 SC 拒绝参数 |
| `gem5/src/mem/ruby/protocol/chi/ep/EPBackend.cc` | 456 HA cache callback；1916/2233 recall 开始/结束；2885/2965 invalidate 开始/结束；3640 仅目标行控制日志关联 |
| `gem5/src/mem/ruby/protocol/chi/ep/EPBackend.hh` | 仅用于日志的控制回调关联表 |
| `gem5/src/mem/ruby/protocol/chi/ep/UBAdapter.cc` | 2460 release wire 已解析的 session/LL req ID；补齐 pending LL 在 CPU 尚无 token 时的身份 |
| `modules/ubiomodule/UBCCController.cc` | 6134 ATOMIC 扩充提交状态/credit；6225/6237 准入；6285 release 匹配与 cancel 前后 |
| `modules/hamodule/HAController.cc` | 123 准入；812 ATOMIC 扩充提交状态/credit；855 release 匹配与 cancel 前后 |
| `modules/ubiomodule/ubio_main.cc` | 4753 第一代/异常屏障入场 |
| `scripts/run_se_atomic_matrix.py` | 250 实际环境入 result；277/298 原始 fatal/child provenance；417 显式 item list |
| `tests/e2e/run_multi.sh` | 642/696/1209 环境与 launch manifest；1514 首个失败子进程 |
| `tests/e2e/se_primitives_verify.py` | 50/98 失败时实际 evidence 行数、期望轮数和目标计数；原条件不变 |
| `tests/e2e/verify.py` | 74 接收新的 LLSC 诊断行；原验证条件不变 |
| `tests/e2e/test_se_atomic_matrix.py` | raw fatal / first child / watchdog 元数据回归测试 |
| `scripts/collect_r2_debug.py` | 明确的 33 项筛选，调用矩阵资源调度器，50 轮/seed 101 |
| `scripts/extract_r2_debug.py` | 原始行号索引、全量事件数、早退 guest 复制；另存 `verify_debug_replay.log`，不覆盖原 result/verify |

## 如何读日志

先读 `summary.json` / `results.csv`，再读 `decisive.log`；每条摘录都有相对原始文件路径和行号。
`debug-index.json` 给出逐项全量事件数，明细截取不影响累计数。
原始文件包括 `gem5_tc*_node*/{stdout,stderr}.log`、`ubio_tc*_n*_s*/{stdout,stderr}.log`、
`child_status_tc*/*.exit`、watchdog、`simout_tc*.log` 和 `guest/node*/simout_n*`。
`guest/` 包含 panic/fatal 早退项在内的 guest 输出和配置。
`verify_debug_replay.log` 只是对已完成原始日志重放诊断 verifier，未重跑仿真，原 `verify_tc*.log` / `result.json` 均保留。
`result.json` 的 `/work/...` 是容器路径，对应上述远端仓库目录。

```sh
ssh -i /mnt/data2/cgc/.ssh/id_rsa_np -o BatchMode=yes cgc@10.129.163.38 \
  'less /mnt/data-xfs/cgc/cc-ep-remote/se-phase1/logs/r2-debug-collect/decisive.log'
```

## 决定性事实与第三步入口

下文用唯一目录后缀定位项，摘录只省去 gem5 的源文件前缀；字段和数值来自原始日志。

### E：节点 mask 作为 plane mask 被拒绝，12/12

`E-2n2s-tc246-optimized-lse-s101-t1-3bfbebc095/ubio_tc246_n0_s0/stdout.log:537`：

```text
[BARRIER-ADMIT] node=0 socket=0 num_sockets=2 src_gid=2 src_node=1 src_socket=0 mask=0x3 planes=0x3 seq=0 leader_plane=0 from_network=1
```

同项 `ubio_tc246_n1_s1/stdout.log:537` 还显示 `src_gid=3 src_node=1 src_socket=1 mask=0x3`。
leader 的 stderr 为 `PANIC: invalid barrier source=2 mask=0x3`；首个子进程 `ubio_n0_s0=134`，verify 未执行。
第三步修节点到 plane 的屏障参与者映射，不改超时。

### HA gate：两项实际均为 Store_Conditional，不是普通 ST

`F-2n1s-tc250-ha-vi-lse-s101-t1-64f4efddce/gem5_tc250_node0/stderr.log:160`：

```text
[HA-GATE-MISMATCH] seq=system.cpu0.data_sequencer line=0x18040000 store_miss=1 expected=ST actual_primary=Store_Conditional actual_secondary=ST packet_cmd=StoreCondReq is_llsc=1 is_atomic=0 queue_depth=1 pc=0x4013a4 context=0
```

`G-8n1s-tc255-ha-vi-lse-s101-t1-797a7ec6d0/gem5_tc255_node0/stderr.log:141`：

```text
[HA-GATE-MISMATCH] seq=system.cpu0.data_sequencer line=0x20040000 store_miss=1 expected=ST actual_primary=Store_Conditional actual_secondary=ST packet_cmd=StoreCondReq is_llsc=1 is_atomic=0 queue_depth=1 pc=0x4013a8 context=0
```

两项 gem5_node0=1；第三步修 HA store-miss gate 对 SC primary / ST secondary 的类型合同，不能删除断言。

### TC253：无关本地读主动释放 token，三臂每轮失败

HA 项后缀 `30863769fa`，`gem5_tc253_node0/stderr.log:106,108,125,131`：

```text
[LLSC-CAUSE] node=0 socket=0 seq_cpu=1 context=0 generation=15 line=0x18040000 session=4337163779762318285 ll_req_id=1 token=1 token_epoch=3 turn_generation=1 pair_id=1 event=ll_return event_seq=2 tick=86440000 mode=token linked=0 linked_pa=0x27fe00 invalidated=0 lockflag=1 success=-1 status=0 cause=token_home counted=-1 skip_reason=none home_pa=0x10018040000 local_pa=0x18040000
[LLSC-CANCEL] phase=before node=0 socket=0 seq_cpu=1 context=0 generation=15 line=0x18040000 session=4337163779762318285 ll_req_id=1 token=1 token_epoch=3 turn_generation=1 origin=unrelated_data pc=0x401324 request_pa=0xabc request_cmd=ReadReq valid_before=1 reserve_pending=0 pending_ll_line=0x18040000 reason=0 old_lockflag=-1 new_lockflag=-1
[LLSC-CAUSE] node=0 socket=0 seq_cpu=1 context=0 generation=15 line=0x18040000 session=4337163779762318285 ll_req_id=1 token=1 token_epoch=3 turn_generation=1 pair_id=1 event=token_revoke event_seq=3 tick=87280000 mode=token linked=0 linked_pa=0x27fe00 invalidated=0 lockflag=1 success=-1 status=-1 cause=token_control_not_cache_invalidate counted=-1 skip_reason=none home_pa=0x10018040000 local_pa=0x18040000
[LLSC-CAUSE] node=0 socket=0 seq_cpu=1 context=0 generation=15 line=0x18040000 session=4337163779762318285 ll_req_id=1 token=1 token_epoch=3 turn_generation=1 pair_id=1 event=sc_return event_seq=4 tick=87427500 mode=token linked=0 linked_pa=0x27fe00 invalidated=0 lockflag=1 success=0 status=0 cause=token_home counted=-1 skip_reason=none home_pa=0x10018040000 local_pa=0x18040000
```

同项 Home `ubio_tc253_n1_s0/stdout.log:64,66`：

```text
[ATOMIC-RELEASE] node=0 socket=0 seq_cpu=1 context=0 generation=15 line=1099914543104 session=4337163779762318285 ll_req_id=1 token=1 token_epoch=3 turn_generation=1 release_reason=0 ll_match=1 monitor_match=1 token_match=1 claimed=0 cancel_pending_before=0 cancel_pending_after=0
[ATOMIC-REVOKE] phase=RESERVATION_REVOKE home=1:0 tick=86862500 line=0x10018040000 node=0 socket=0 child=4611686018427387908 token=1 epoch=3 reason=owner cpu=1 context=0 generation=15 turnGeneration=1
```

HA 汇总 `ll_returns=50 sc_home_return=50 token_revokes=50 owner_releases=50 ll_cancelled=0 causal_pairs=0`；
三臂结果都是 `[SE-RESULT] tc=253 node=0 rounds=50 successes=0 errors=100`。
第三步恢复无关本地读不破坏 LL/SC 的合同；owner revoke 不是外部缓存失效。

### H/TC249：self-recall 在 LL 返回前取消首轮，后 49 轮成功

Optimized 项后缀 `c796bf865a`，`gem5_tc249_node0/stderr.log:325,331,353`：

```text
[LLSC-CONTROL] node=0 socket=0 seq_cpu=1 context=0 generation=15 line=0x18040000 session=0 ll_req_id=0 token=0 token_epoch=0 turn_generation=0 control_kind=recall_unique control_req_id=4611686018427387904 home_pa=0x10018040000 local_pa=0x18040000 source_node=1 source_socket=0 had_local_copy=1 pending_ll=1 matched_pair_id=0 callback_begin_tick=79542500 callback_done_tick=0
[LLSC-CANCEL] phase=before node=0 socket=0 seq_cpu=1 context=0 generation=15 line=0x18040000 session=0 ll_req_id=0 token=0 token_epoch=0 turn_generation=0 origin=snoop pc=0x40131c request_pa=0x18040000 request_cmd=InvalidateReq valid_before=0 reserve_pending=1 pending_ll_line=0x18040000 reason=0 old_lockflag=1 new_lockflag=0
[LLSC-CAUSE] node=0 socket=0 seq_cpu=1 context=0 generation=15 line=0x18040000 session=1579644141237050402 ll_req_id=1 token=0 token_epoch=2 turn_generation=0 pair_id=1 event=ll_return event_seq=3 tick=80507500 mode=token linked=0 linked_pa=0x27ee00 invalidated=0 lockflag=0 success=-1 status=8 cause=cancelled_ll counted=-1 skip_reason=none home_pa=0x10018040000 local_pa=0x18040000
```

Home 首次 COMMIT `status=8 cancel_pending=1 reservation_credit=0 continuation_credit=0 token=0`。
终值：`rounds=50 successes=49 errors=51`，`sc_local_reject=1 sc_home_return=49 ll_cancelled=1`。
后续 SC 准入为 `continuation=1 credit_acquired=1 ticket=2 queue_depth=0 turn_present=1`，不是 FIFO 饥饿。
第三步区分 LL 获取自己脏行的 self-recall 与 LL 成立后的竞争撤销。

### F/TC250–252 与 G/token：验收前提被 owner release / 在途取消取代

- TC251 Optimized（`bc31c527c0`）Home 50 次 LL COMMIT 均无 token；CPU 汇总：
  `ll_returns=50 sc_seen=50 sc_local_reject=50 sc_home_return=0 cache_invalidations=50 evictions=50 token_revokes=0 owner_releases=99 ll_cancelled=50 causal_pairs=0 pairs=0 invalidated=0 failed=0`。
- TC252 HA（`324cae17e1`）`stderr.log:134` 首个取消是 `origin=unrelated_data pc=0x401358 request_pa=0xac8 request_cmd=WriteReq`；
  首个冲突读 gate `pa=0x18044000` 在其后（139 行）。因此本次 ELF 首先由本地栈写解除 token，不是冲突读导致的 L1 eviction。
- TC255 Optimized token（`ae69916c36`）：50 LL、49 次 ISA 本地失败、1 次 Home SC、1 次 token revoke、49 次 pending LL 取消；`causal_pairs=0`，八节点业务结果均 `errors=0`。
- TC250/251/252 HA token：50 次 LL、50 次 Home SC、仅 1 次 token revoke、49 次 pending LL 取消；不能将这些失败统称为远端写/recall/eviction 的严格因果证明。

第三步明确分离完整 legacy 合同与 token pair 合同，不能伪造外部失效计数使 verifier 通过。

### G/TC255 legacy：真实 50 次撤销；原证据漏首轮，49 达不到 50 的输出阈值

这是对第一步归因的精化：**不能再说本二进制没有任何 legacy 因果计数**。
Optimized 项后缀 `fbb3c1dca0`，`gem5_tc255_node0/stderr.log:332,358,380,433,2272`：

```text
[LLSC-CAUSE] node=0 socket=0 seq_cpu=1 context=0 generation=1 line=0x20040000 session=0 ll_req_id=0 token=0 token_epoch=0 turn_generation=0 pair_id=1 event=ll_return event_seq=1 tick=82504500 mode=legacy linked=0 linked_pa=0x27ee00 invalidated=0 lockflag=1 success=-1 status=0 cause=no_cache_entry counted=-1 skip_reason=none home_pa=0x20020040000 local_pa=0x20040000
[LLSC-CAUSE] node=0 socket=0 seq_cpu=1 context=0 generation=1 line=0x20040000 session=0 ll_req_id=0 token=0 token_epoch=0 turn_generation=0 pair_id=1 event=evict event_seq=2 tick=85730000 mode=legacy linked=0 linked_pa=0x27ee00 invalidated=0 lockflag=1 success=-1 status=-1 cause=evictionCallback_before_clear_no_evidence_update counted=-1 skip_reason=none home_pa=0x20020040000 local_pa=0x20040000
[LLSC-CAUSE] node=0 socket=0 seq_cpu=1 context=0 generation=1 line=0x20040000 session=0 ll_req_id=0 token=0 token_epoch=0 turn_generation=0 pair_id=1 event=sc_local_reject event_seq=4 tick=89090000 mode=legacy linked=0 linked_pa=0x27ee00 invalidated=0 lockflag=0 success=0 status=-1 cause=isa_local_monitor counted=0 skip_reason=not_linked home_pa=0x20020040000 local_pa=0x20040000
[LLSC-CAUSE] node=0 socket=0 seq_cpu=1 context=0 generation=1 line=0x20040000 session=0 ll_req_id=0 token=0 token_epoch=0 turn_generation=0 pair_id=2 event=sc_local_reject event_seq=8 tick=98642500 mode=legacy linked=1 linked_pa=0x20040000 invalidated=1 lockflag=0 success=0 status=-1 cause=isa_local_monitor counted=1 skip_reason=none home_pa=0x20020040000 local_pa=0x20040000
[LLSC-SUMMARY] seq_cpu=1 context=0 socket=0 line=0x20040000 mode=legacy ll_returns=50 sc_seen=50 sc_local_reject=50 sc_home_return=0 cache_invalidations=50 evictions=50 token_revokes=0 owner_releases=0 ll_cancelled=0 causal_pairs=50 pairs=49 invalidated=49 failed=49
```

真实控制同文件 352/360 行：`control_req_id=72057594037927940 home_pa=0x20020040000 local_pa=0x20040000 had_local_copy=1 matched_pair_id=1 callback_begin_tick=85700000 callback_done_tick=85747000`。
eviction 本身不写 `m_seInvalidated`，但紧接着真实 `seInvalidateReservation` 回调；后 49 对在 ISA 拒绝时 `invalidated=1 counted=1`。
第一对 `ll_return cause=no_cache_entry linked=0` 才是本次直接漏计点。两种 UBCC arm 相同。
八节点均 `rounds=50 successes=0 errors=0`；verifier 仍严格失败：`evidence_lines=0 expected_rounds=50 target_counts=[]`。
第三步修复首个 LL 的证据生命周期，保留真实撤销来源和退出汇总，禁止简单降低 rounds 或只补输出冒充完整因果链。
