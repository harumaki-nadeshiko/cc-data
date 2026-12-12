# P6 2n1s YCSB 32tx CHI panic 诊断（2026-11-13）

## 结论

1. **已确认运行输入错配**：原 32tx 实际调用未含 P6 hazard 修复的 P3 `apps/phase3/transparent/gem5.opt`，不是已验证的 `gem5-validate.fast`。`run_sim.py:52–53` 对 benchmark 默认仍选择 P3，只有显式 `--gem5` 才覆盖；没有按 P6 profile/SHA 拒绝旧二进制的检查。
2. **正确二进制单次同配置对照仍为 FAIL/TIMEOUT，不是 PASS**：3600.530s 墙钟内未出现原 CHI panic，但未完成两节点全部事务和退出/drain。node0 的采样提交累计32且有 `average commit: 32`，node1采样累计22。不能据此宣布所有问题已修复，也不能凭 tick 增长宣布协议前进或死锁。
3. **没有取得“正确二进制上的新 CHI hazard”证据**。原 `SnpRespData_I_PD / BUSY_INTR` 与已定位的旧端口误路由缺陷一致；补丁明确覆盖该消息类型。但原运行没有 TBE/目录现场，尚不能证明本次 0x9c6040 的完整同址因果链。

原 FAIL 和新增 TIMEOUT 均独立保留。本次未改协议、transition、runner 或现有补丁，未编译、未 commit；只新增本报告和重跑产物。未跑 5-seed、16tx/8tx 或其他矩阵。

## 1. 原始失败证据

目录：`build/tigon/sim-2n1s-1794471706104055477/`。

- `result.json`: `passed=false`，wall=869.074881865s；gem5-0自然退出码 -6，gem5-1在清理前仍存活。
- `gem5-0.log`：

```text
build/ARM/mem/ruby/protocol/CHI/Cache_Transitions.cc:3053: panic: Invalid transition
system.cpu0.l2 time: 18461404 addr: 0x9c6040 event: SnpRespData_I_PD state: BUSY_INTR
Program aborted at tick 9230702000
```

- 两节点 `drain_metrics={}`，`global_drained=false`；没有进入退出后的 drain，不能归为 drain 实现失败。
- `node*/guest.err` 中 `Coordinator.h:311] commit:` 的窗口累计分别10/9；两节点 `guest.log` 为空，不能补造逐事务精确序列。
- 两节点最后 UBCC 周期采样四项责任为0，但这不等于 panic 时完整协议/节点终态已排空。
- 原日志为 stream-summary，无该地址的完整 snoop/demand/home 事件链；没有保存可供事后转储的 TBE 现场。

## 2. 二进制和历史 8tx 对照

| 输入 | 路径 | SHA256 |
|---|---|---|
| 原32tx gem5 | `apps/phase3/transparent/gem5.opt` | `1e875131c25809d954db6a930507d6c0eb11cf5811125bc2d109d910b2bf83e0` |
| 本次正确gem5 | `build/tigon/stability-study/gem5-validate.fast` | `25ceda152e41e2f167760e090c2d8be6da35bc9ce367f35487a02be1bf1efaff` |
| 原32tx及本次guest | `build/tigon/bench_ycsb.elf` | `9ddc24928afa7e117f32e6915ab8b69dbb8df0f07ae8137e998d7b7ad6857970` |
| 历史8tx guest | 当时的 `build/tigon/bench_ycsb.elf` | `f3b195206bb6d9f50655c74b1a688240b0d5c7f6a432763381cc08ec0c033aa9` |

以上原32tx输入的当前SHA均与原receipt一致。正确gem5 SHA同时匹配 `build/tigon/hazard-validation/inputs.json` 和历史PASS receipt。

历史同拓扑 validate 8tx PASS：`build/tigon/sim-2n-1794329496156339158/result.json`，wall=2049.434s，使用相同 `25ceda15…` gem5，但 **cross=100、guest SHA=f3b19520…**。更早三个 hazard.fast 8tx PASS 为 `1794283963071970869`、`1794285565098579331`、`1794289777752227259`，gem5 SHA=`30edfdede417b6acd2d033cbbeccd865af2d3fa985984192c787c0f91b40cf13`，同样cross=100、旧guest。不能把这些与原32tx称为“只改变事务数”的对照。

P6报告第12.7及13.1节和冻结清单记录：validate版本包含 hazard routing、snoop response validation、stale-clean copyback，以及既有隔离drain修复；它不是相对P3只改一处路由的二进制。因此本次是**已验证P6输入纠正对照**，不是单补丁因果消融实验。

原receipt虽然列出两个补丁文件的SHA，但 `run_sim.py:266–279` 会无条件哈希 `apps/tigon/` 下文件；**补丁SHA出现在receipt中并不证明运行的gem5包含补丁**。实际依据是 commands 中的可执行文件路径及其SHA。

## 3. 正确二进制的单次32tx重跑

容器 `p6-tigon-20261108`，镜像 `ubcc-dev:ubuntu20.04`，inspect确认cpuset=`12-31`，仓库挂载 `/work`。启动前容器无其他活跃仿真。

```sh
docker exec -w /work p6-tigon-20261108 \
  python3 apps/tigon/run_sim.py \
  --nodes 2 --sockets 1 --workload ycsb --transactions 32 \
  --ycsb-cross-ratio 50 --binary build/tigon/bench_ycsb.elf \
  --gem5 build/tigon/stability-study/gem5-validate.fast \
  --drain --timeout 3600
```

新目录：`build/tigon/sim-2n1s-1794498071460317615/`。

核对两次receipt：除gem5外，所有共同SHA条目完全一致，包括guest、UBIO、networksim、run_sim.py、sim_config.py、dsm_smoke.py；topo.json相同。规范化输出路径后，两节点guest参数完全相同。协议环境变量相同，仅独立IPC/session ID与shell环境有差异。原receipt未记录runner timeout；本次明确设墙钟上限3600s。

| 项目 | node0 | node1 |
|---|---:|---:|
| `no_fatal` | true | true |
| 清理前gem5退出码 | null（未退出） | null（未退出） |
| Coordinator窗口提交累计 | 32 | 22 |
| `exact_values` | false | false |
| WAL bytes | 157964 | 107377 |
| `fsync` / `wal_nonempty` | true / true | true / true |
| 最后ORDER采样 ordinary_pending | 65 | 12 |
| 最后UBCC采样四项责任 | 全0 | 全0 |
| `global_drained` / `drain_once` | false / false | false / false |

总wall=3600.529686913s，`passed=false`，`observation_errors=[]`。所有仿真进程清理前均未退出；runner到达deadline后按自身Popen精确子PID清理，`processes-before.txt`/`processes-after.txt`保留，无 `pkill -f`。

node0 `guest.err` 在guest时间 `01:46:40.038226` 输出 `average commit: 32 abort: 109`；node1最后一次正提交窗口在 `01:46:40.039662`，最后采样至 `.040045`。末尾fence日志tick约 `40128e6`，已经越过原panic tick。业务提交和UBCC原子累计是真实操作证据，但node1尚未达32，无法据此判定本次会最终结束或属于死锁。`guest.log` 仍为空，缺少精确1..32序列及ring终态，不能将窗口计数替代runner验收。

本报告直接记录tick，不把tick数未经频率换算写成模拟秒数。

## 4. CHI机制判断与证据边界

`chi_hazard_routing.patch` 修复两个端口的过宽重定向：

- 原data端口在活动TBE满足 `is_snp_tbe && is_req_hazard` 时，无条件选择 `getHazardTBE(dtbe)`，把本应属于活动snoop的回复送入被冻结demand。
- 补丁将14类snoop data排除；其中明确包含 `CHIDataType:SnpRespData_I_PD`（补丁第31行）。响应端口另排除10类snoop response。
- 活动snoop拥有expected_snp_resp责任；冻结demand可能处于BUSY_INTR且没有该责任。错误目标自然触发Invalid transition，并不意味着应给BUSY_INTR添加接受snoop data的新transition。
- validation补丁在接收处检查expected计数、responder属于dir_sharers；I_PD还要求owner存在且等于responder。它是错误归属/目录状态的校验，不是宽容处理。

历史直接现场：`sim-2n-1794281875639890521`（P6报告12.7）中 `SnpRespData_SC_PD` 从活动 `SnpSharedFwd/BUSY_BLKD/expectedSnp=1` 错投到 `CleanUnique/BUSY_INTR/expectedSnp=0`。这是已证明的机制参照，**不是本次0x9c6040的TBE快照**。

本次确认的是旧binary输入与该缺陷签名相符，正确binary在有界运行内未复现panic。没有证据给本次0x9c6040指定具体demand类型、responder、home或目录owner/sharer，也没有证据宣布32tx触发了新hazard。

## 5. 下一步建议（本次未实施）

1. 优先修运行入口：为P6显式固定已验证gem5路径和完整SHA，启动前拒绝错误/缺失产物；不要让benchmark静默回退P3。receipt应单列“选中构建清单”，与工作区补丁文件SHA区分。
2. 保留原FAIL与本次TIMEOUT。32tx完整验收仍未完成；若继续，依据已观察到的node1提交进度，安排**一次**固定同输入、合理有界预算的32tx完成性验证，过程中记录提交/退出阶段及责任变化，而非扩大seed或拓扑矩阵。
3. 只有正确binary再次出现CHI panic，才按异常前短窗口或只读gdb抓取：incoming类型/responder、活动与冻结TBE的reqType/state/is_req_tbe/is_snp_tbe/is_req_hazard、expected_snp_resp/expected_req_resp、dir_sharers/owner、home侧同址请求与snoop身份；先证明消息所有权再讨论修复。
4. 不建议为 `BUSY_INTR + SnpRespData_I_PD` 增加宽松transition，不删除validation、不丢回复。当前证据支持先修输入选择，而不支持新增协议修改。
