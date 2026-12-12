# Phase 2 DSM 扩展矩阵（2026-11-03）

## 结论

扩展验收完成：6 项代表性 gem5 O3 矩阵全部 PASS，原生压力与 ASan/UBSan 全部
PASS。所有执行都在本地 `ubcc-dev:ubuntu20.04` Docker；没有 commit/push，没有
远端操作，没有修改 Phase 1 的 e2e/矩阵/watchdog/checker，也没有干扰远端 HA full。

本次最终矩阵使用同一 `smoke.elf`（SHA256 `cd9fe95b...14fc9`）和同一
`gem5.opt`/`ubio`/`networksim`。每项均检查锁、队列、barrier、分配、memcpy、
段最后一字节、越界拒绝、EP order 责任计数和干净退出；未跑组合不记 PASS。

最终矩阵总耗时 **6073.085 s ≈ 101.2 min**（仅 6 项 gem5 墙钟，不含原生
24 s 和调试探测）。逐项证据在 `build/dsm/smoke-<topology>-<bytes>-<ns>/result.json`。

## 1. 改动范围

只在 `apps/dsm/` 与 `configs/dsm_smoke.py` 侧扩展：

- `apps/dsm/smoke.cc`：多节点/多 socket/容量/生产者/消息数/轮数/段大小参数化；
  分块队列压力；每轮锁/RW/barrier/分配/memcpy/哨兵/边界检查。
- `apps/dsm/run_smoke.py`：拓扑、域、容量、生产者、消息数、轮数、超时参数；
  全网状 networksim 拓扑；统一非零 `M1_SESSION_ID`；`EP_OUTER_ORDER=1`；
  严格结果检查；order evidence 落盘与日志过滤；按精确 PID 清理。
- `apps/dsm/tests.cc`：原生 200k MCS/RW、1M MPSC、100k SPMC/MPMC、2000 轮
  barrier、容量 8/64/1024 full/duplicate/wrap64、碎片/合并、双向跨 home
  memcpy、越界、三种拓扑布局。
- `configs/dsm_smoke.py`：num_nodes/num_sockets/队列参数向 guest 透传；
  `NodeConfig`、DSM PA/VAs、全部 plane 的外部范围与物理跨度按拓扑生成。
- `apps/dsm/README.md` 与本报告。

`dsm.h`、`platform.h`、gem5/UBIO 协议源码未改，SHA 与基础验收一致。

## 2. 参数化与 guest 检查

`run_smoke.py` 支持：

- `--topology {2n1s,2n2s,8n1s}`（或 `--num-nodes {2,8}` + `--num-sockets {1,2}`）
- `--bytes {134217728,2147483648}`
- `--domain {split-ISH,wide-ISH}`
- `--queue-capacity {8,64,1024}`
- `--producers {1,2,4}`
- `--messages <n>`（矩阵实际使用 16/64；原生覆盖 100k/1M 队列计数）
- `--barrier-rounds <1..2000>`（矩阵 25；原生 2000）
- `--timeout <s>`、`--default-segment`（仅 2n1s/128MiB 兼容回归）

启动器为 `N*S` 个 plane 生成完整网状 networksim 拓扑，并启动 N 个 gem5、
`N*S` 个 UBIO。所有子进程继承同一非零 `M1_SESSION_ID`，`EP_OUTER_ORDER=1`，
`EP_ORDER_DOMAIN` 由命令行指定；`EP_ORDER_EVIDENCE_ROOT` 指向本次证据目录，
避免 order 记录写 stdout。

每个 guest：

- 初始化共享状态（offset 64）和每个 plane 的分配器 arena（offset 64KiB）；
  MCS 调用者节点全部初始化后再过 barrier 才进入第一轮（`smoke.cc:88`）。
- 热计数 `count`/`writes`/`popped`/`per_producer` 分缓存行存放（`smoke.cc:31`）。
- 每轮：MCS 加锁递增、RW 写递增、barrier、RW 读检查、每 home 分配/释放、
  node0 向轮转 plane 的段最后 16B 做跨 home memcpy、低/高地址哨兵（2GiB 时
  额外 128MiB+1024 哨兵）、barrier、目标节点逐字节与最后字节校验。
- 队列：producer ID 全局唯一，按 chunk 先完整 push（重复消息拒绝）再 drain，
  最后校验每个 producer 的消费计数（`smoke.cc:191`）。队列实现包含容量填满时
  的 full 探测；本矩阵 gem5 侧重 accepted/duplicate/drain/per-producer 完整性，
  各容量的 full/64 位绕回由原生用例覆盖。
- 退出前 `dsb`，打印 CHECKS/PASS；启动器检查每个节点的精确 PASS 行、全部
  round 值、边界、无 guest.err、无 fatal/panic/assert、最后 `[ORDER-STATE]`
  责任计数全零、`[NODE-STATE] final=1`、真实 `kind=clear home=`/`proof=ClearAck`
  与 `[ORDER-CPU-FENCE] phase=RETURN`。

## 3. 原生压力结果

证据：`build/dsm/phase2-ext-unit-final.log`（普通与 ASan+UBSan 同一完整单测）。

| 项目 | 结果 |
|---|---|
| 布局 2n1s/2n2s/8n1s × 128MiB/2GiB | PASS |
| 队列容量 8/64/1024 full/duplicate/wrap64 | PASS |
| 128MiB：MCS 200000、RW 200000（写 100000）、barrier 2000 轮 | PASS |
| 2GiB：MCS 200000、RW 200000（写 100000）、barrier 2000 轮 | PASS |
| MPSC 4×250000=1000000、SPMC 1×4×100000、MPMC 4×4×25000 | PASS |
| 分配器碎片/双向合并/跨 home 回退、双向跨 home memcpy、末尾 64B、越界拒绝 | PASS |
| 普通构建 + ASan/UBSan 完整重跑 | PASS |

原生运行墙钟约 24 s（2026-11-03T16:57:44Z–16:58:08Z，见日志首尾时间戳）。

## 4. gem5 扩展矩阵

| # | 拓扑 | 段 | 域 | cap/prod/msg/rounds | 结果 | 墙钟 | 证据 |
|---|---|---|---|---|---|---|---|
| 1 | 2n1s | 128MiB | wide-ISH | 64/1/64/25 | PASS | 100.179 s | `smoke-2n1s-134217728-1793724520780273019` |
| 2 | 2n1s | 2GiB | split-ISH | 8/2/16/25 | PASS | 85.162 s | `smoke-2n1s-2147483648-1793724622291548215` |
| 3 | 2n2s | 128MiB | split-ISH | 8/4/16/25 | PASS | 100.180 s | `smoke-2n2s-134217728-1793724708780126368` |
| 4 | 2n2s | 2GiB | wide-ISH | 1024/2/64/25 | PASS | 165.251 s | `smoke-2n2s-2147483648-1793724810288133599` |
| 5 | 8n1s | 128MiB | split-ISH | 8/1/16/25 | PASS | 2847.824 s | `smoke-8n1s-134217728-1793718867387629147` |
| 6 | 8n1s | 2GiB | wide-ISH | 64/1/16/25 | PASS | 2774.489 s | `smoke-8n1s-2147483648-1793721737587404977` |

每项 `result.json` 的 `passed=true`；所有节点的 `exit_ok`、`pass_line`、`rounds`、
`boundary`、`no_guest_error`、`no_fatal`、`order_drained`、`node_final`、
`parent_and_child`、`fence` 均为 true。gem5、全部 UBIO、networksim 退出码：
guest/UBIO 为 0，networksim 在全部 guest/UBIO 完成后由启动器按记录 PID 终止
（`result.json.exits.network` 为 0 或清理值）。

覆盖关系：

- 拓扑：2n1s（#1/#2）、2n2s（#3/#4）、8n1s（#5/#6）。
- 段：128MiB（#1/#3/#5）、2GiB（#2/#4/#6）。
- 域：wide-ISH（#1/#4/#6）、split-ISH（#2/#3/#5）；每种段和每种拓扑均覆盖两域。
- 队列容量 8/64/1024、生产者 1/2/4、消息 16/64 均有实际执行项；容量 1024 的
  gem5 项只填 64 条，其 full/wrap 由原生用例覆盖。
- 每项均含分配/释放、跨 home memcpy、每 plane 越界判定、轮转 plane 最后字节。

## 5. 构建身份

- 主仓库 HEAD：`c7253b21f533513351de724027046f846723571f`。
- gem5 子模块 HEAD：`4a00c03db230c117168fff38ac1b915a1e4c8f9e`。
- Docker 镜像：`sha256:d16aec7a25204218bf21103e6daaf0032db62e37e5fe1c504df66b236ee46ea6`。
- 工作树包含接手前已有未提交改动；每份 `result.json` 保存实际源码 SHA。
- 本次重建：`build/dsm/tests` `80b5de6e...a31de7`，
  `tests-sanitize` `bfe34698...ed4d5cc`，`smoke.elf` `cd9fe95b...14fc9`。
- 复用的模拟器二进制：gem5.opt `fe06153a...8e510`、ubio `b1db838f...26fe5`、
  networksim `217182a2...b151`。
- 关键源码 SHA：smoke.cc `ade9cacb...536d26`、run_smoke.py
  `e9f15bec...c6bdf`、tests.cc `1c059d15...c5d9e`、configs/dsm_smoke.py
  `aa33bf58...b93e5a`（完整值见各 `result.json.sources`）。
- 矩阵运行时 `run_smoke.py`/`tests.cc` 的快照分别为 `e2d2495b...` 与
  `dba1a7c5...`；之后 runner 仅把 `node_pending` 从 PASS 聚合中拆成独立信息
  字段（本矩阵该值均非 0，原聚合不改变任何判定），tests.cc 仅追加原生容量
  8/64/1024 用例，均不影响已记录的矩阵结论。

## 6. 调试阶段失败与修正（均不计入最终矩阵）

1. **AF_UNIX 路径过长**：最初证据目录名包含全部参数，networksim/UBIO 报
   `File name too long`，全部退出 1。改为短目录名 `smoke-<topo>-<bytes>-<ns>`，
   完整配置写入 `result.json`/`environment.json`。
2. **order 记录写 stdout 导致日志爆炸**：一次 capacity=8 尝试在 20 分钟内写出
   42 GB `gem5-0.log`。启动器改为设置 `EP_ORDER_EVIDENCE_ROOT`
   （`run_smoke.py:74`）并对 gem5 输出做流式过滤（`run_smoke.py:84-104`），
   只保留判定所需行。
3. **并发 push/drain 的 CAS 重试风暴**：在 SE token LL + 每次 CAS 的 `dmb sy`
   下，失败的 gate CAS 会反复触发 fence snapshot，capacity=8 的旧实现超时。
   改为 chunk 内先完整 push、barrier、再 drain、barrier（`smoke.cc:191`），
   16 条消息/容量 8 从超时降到约 17 s。
4. **8 节点 MCS 节点初始化竞争**：初次 8n 运行 `smoke.cc` 第 98 行
   `state.count == nodes*round` 断言失败；原因是某节点在远端节点初始化自己的
   MCS node 前就把它挂入队列。加入初始化后 barrier（`smoke.cc:88`）修复。
5. **8 节点 count/writes 伪共享**：修复后出现 `state.writes == nodes*round`
   断言失败和 UBIO recall timeout；将热计数分缓存行（`smoke.cc:31-34`）后
   8n 稳定通过。
6. **去掉轮末 barrier 后 VALUES 读到下一轮值**：PASS 行正确但 start 检查失败；
   改为在读写校验点捕获 `counted/written`（`smoke.cc:124`）再打印。
7. **8n 25 轮首次超时**：旧路径每轮 3 次 barrier、每轮分配/释放、64B memcpy，
   在 3600 s 内只到第 22 轮。改为每轮 2 次 barrier、一次性分配 churn、16B
   memcpy 后，最终 8n 25 轮约 47–48 分钟完成。

探测用的中间证据目录已在诊断后清理；最终 6 项证据与 `phase2-ext-unit-final.log` 保留。

## 7. 剩余限制

- **gem5 消息预算**：受 SE token LL 的 `dmb sy` fence snapshot 成本限制，矩阵
  使用 16/64 条消息；100k/1M 队列计数只在原生压力中执行。不能声称 gem5 端到端
  跑过 1M 条跨节点消息。
- **barrier 规模**：gem5 六项均为 25 轮；2000 轮只在原生测试中覆盖。
- **拓扑**：8n2s 未跑（需求列出的拓扑为 2n1s/2n2s/8n1s）；HA 未在本次范围。
- **2GiB**：覆盖映射、分配元数据、高地址、哨兵和段末访问，不是写满 2GiB。
- **队列容量 1024**：gem5 项使用 64 条消息，未填满 1024 容量；容量 1024 的
  full/duplicate/wrap64 由原生测试覆盖。
- **NODE-STATE pending**：各节点退出 `[ORDER-STATE]` 的协议责任计数全为 0；
  `[NODE-STATE] pending` 仍含 terminal-retirement inflight，本矩阵为 2（8n 2GiB
  的 node0 为 6）。本报告不把该 advisory 计数声明为 0。
- 远端 HA full 完全未操作；未 commit/push。

## 8. 复现命令（本地 Docker）

```sh
docker run --rm -v /mnt/data2/cgc/cc-ep:/work -w /work ubcc-dev:ubuntu20.04 \
  bash -lc 'make -C apps/dsm test sanitize arm'
docker run --rm -v /mnt/data2/cgc/cc-ep:/work -w /work ubcc-dev:ubuntu20.04 \
  python3 apps/dsm/run_smoke.py --topology 2n1s --bytes 134217728 \
    --domain wide-ISH --queue-capacity 64 --producers 1 --messages 64 \
    --barrier-rounds 25 --timeout 500
docker run --rm -v /mnt/data2/cgc/cc-ep:/work -w /work ubcc-dev:ubuntu20.04 \
  python3 apps/dsm/run_smoke.py --topology 2n1s --bytes 2147483648 \
    --domain split-ISH --queue-capacity 8 --producers 2 --messages 16 \
    --barrier-rounds 25 --timeout 500
docker run --rm -v /mnt/data2/cgc/cc-ep:/work -w /work ubcc-dev:ubuntu20.04 \
  python3 apps/dsm/run_smoke.py --topology 2n2s --bytes 134217728 \
    --domain split-ISH --queue-capacity 8 --producers 4 --messages 16 \
    --barrier-rounds 25 --timeout 500
docker run --rm -v /mnt/data2/cgc/cc-ep:/work -w /work ubcc-dev:ubuntu20.04 \
  python3 apps/dsm/run_smoke.py --topology 2n2s --bytes 2147483648 \
    --domain wide-ISH --queue-capacity 1024 --producers 2 --messages 64 \
    --barrier-rounds 25 --timeout 500
docker run --rm -v /mnt/data2/cgc/cc-ep:/work -w /work ubcc-dev:ubuntu20.04 \
  python3 apps/dsm/run_smoke.py --topology 8n1s --bytes 134217728 \
    --domain split-ISH --queue-capacity 8 --producers 1 --messages 16 \
    --barrier-rounds 25 --timeout 3150
docker run --rm -v /mnt/data2/cgc/cc-ep:/work -w /work ubcc-dev:ubuntu20.04 \
  python3 apps/dsm/run_smoke.py --topology 8n1s --bytes 2147483648 \
    --domain wide-ISH --queue-capacity 64 --producers 1 --messages 16 \
    --barrier-rounds 25 --timeout 3800
```
