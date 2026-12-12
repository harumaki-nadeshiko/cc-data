# P6 Tigon-HWDSM 接入（功能 pilot）

最新8tx/NDEBUG与CHI hazard专项见报告12.6–12.9、第13节和[`STABILITY.md`](STABILITY.md)。
隔离hazard修复后cross100×8tx/node已有4条PASS（含严格SnpResp校验），patched opt TPC-C2n
5次分布重复PASS；DynInst计数为debug-only，不再作为P0根因；历史release/CHI失败全部保留，
历史同址`0x100100c0/SnpResp_I`因旧ELF缺失未复现、未伪造。
2n2s/8n1s拓扑推广见报告第14节：2n2s components/YCSB/TPC-C全PASS；8n1s components/TPC-C/YCSB在远端PASS，本地20核与P5争用已记录。
默认runner使用stream-summary，不再落盘全量`.oev.gz`；`--evidence`或
`EP_ORDER_EVIDENCE=1`显式开启有界全量，默认128MiB/file、512MiB/run监控、2GiB reserve。
调试只用窄窗口，超预算记NONPASS；cpuset保持12–31。

forced-remote cleanup续调见报告第12节：默认ring按缓存行分离head/tail/count，ready和head
发布/回收走token exchange；metadata RMW与drain保持不变。无诊断日志的cross100、2+2事务
样本已正常退出，head=tail/count=ready=0及global drain/order责任全0；8事务扩展仍触发
DynInst计数断言，不能称长期稳定性通过。`make ring-test`提供真实上游ring多生产者回绕测试。
`P6_RING_FIX=0`生成旧ring对照，`P6_RING_TRACE=control|1`启用诊断；产物必须按SHA区分。

**默认packed metadata现已使用token-CAS，不再要求实验宏。** 对应关系/线性化条件见
[`METADATA_RMW.md`](METADATA_RMW.md)，实跑结果见报告第11节和
`build/tigon/rmw-validation/summary.json`。3轮并发latch、业务正常退出/drain有PASS样本；
强制remote YCSB仍有控制消息清理超时及TPC-C2n CHI失败记录，不能称整体稳定性已闭合。
下文历史实验说明以第11节为准。RMW验证使用自己冻结的simulator，不覆盖drain-study。

**已有可运行的上游适配与最小 UBCC 闭环；完整 ARM TPC-C/YCSB、完整数据库恢复尚未验收。**
续调已修复零指令panic（ELF/stack物理页别名）、静态pthread弱链接与ARM glog/gflags：
完整 ARM YCSB 1/2节点各有正常退出、fsync、协议排空样本；TPC-C tiny 1/2节点业务与
一致性通过但退出`ordinary_pending=2`。另有CHI非确定性断言，稳定性仍BLOCKED。
最新证据见报告第8节与`build/tigon/continuation-summary.json`，旧失败记录保留。
最新race专项见报告第9节及`build/tigon/race-drain-summary.json`：stale clean-shared
copyback候选补丁仅在`build/tigon/isolated/gem5`验证，同地址修复前后trace已保存。
显式drain清掉private pending后仍被两个O3 CPU对象阻塞；未改O3。
`make init-probe`提取真实TPC-C初始化/线程边界；`make latch-probe`启用
`P6_CONCURRENT_LATCH + P6_TOKEN_METADATA`实验，组件通过但完整2n业务超时，非默认。
`run_sim.py --gem5 <隔离binary> --binary <诊断ELF> --gdb --gdb-script apps/tigon/chi_diag.gdb`
提供诊断入口，gdb输出独立保存，gdb退出0不等于guest PASS。
详细结果和阻塞见 [`reports/phase6_tigon_hwdsm_20261108.md`](../../reports/phase6_tigon_hwdsm_20261108.md)。

## 来源与结构

- 上游：<https://github.com/ut-datasys/tigon>，OSDI 2025 Tigon，Apache-2.0。
- 固定 commit：`ccd567a50116b7bada06df71a3bf0a07c424572e`，2026-07-13，
  `Fix CXL B+Tree page-size accounting`。见 `upstream.lock.json`。
- `upstream/` 是 pristine detached checkout（忽略目录）；没有改上游工作树、没有 commit。
- `prepare.py` 校验 SHA/clean tree，将 174 个源码文件生成到 `build/tigon/source/`，
  每个文件的上游/适配后 SHA 保存到 `overlay-manifest.json`。真实 TwoPLPasha、CAT
  共享索引、next-key B+Tree、CLOCK、MPSC、epoch logger 都来自该 checkout。
- `platform.{h,cc}`：DSM allocator/root、紧凑 offset 指针、token-aware ARM 原子、
  coherent byte copy/初始化、单调时钟。共享元数据不保存本地绝对 VA。
- `components.cc`：实际上游 ring/TwoPLPasha/next-key 组件集成测试。
- `epoch_test.cc`：实际上游 epoch logger 的持久缓冲和 framed **测试 payload** 恢复测试。
- `run_native.py`：本地 MAP_SHARED 多进程参考，不是 UBCC。
- `run_sim.py` / `sim_config.py`：真实 ARM/CHI/EP/UBIO/UBCC-HA 组件测试；
  只读复用 Phase-2 配置。`--workload ycsb|tpcc` 是未验收 bring-up，不能输出 benchmark PASS。
- `configs/hwdsm.json` 与 `configs/dual_region_reference.json` 分开描述主线和未实现的双区对照。

## Docker 构建

本次专用容器 `p6-tigon-20261108` 使用镜像 `ubcc-dev:ubuntu20.04`。新环境示例：

```sh
docker run -d --name p6-tigon-20261108 \
  -v /mnt/data2/cgc/cc-ep:/work -w /work ubcc-dev:ubuntu20.04 sleep infinity
docker exec -u root p6-tigon-20261108 bash -lc \
  'unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY ALL_PROXY all_proxy; apt-get -o Acquire::http::Proxy=DIRECT update && apt-get -o Acquire::http::Proxy=DIRECT install -y cmake libgoogle-glog-dev libgflags-dev'
```

上游缺失时在宿主进行非执行性 Git 获取（父目录需存在）：

```sh
git clone https://github.com/ut-datasys/tigon.git apps/tigon/upstream
git -C apps/tigon/upstream checkout --detach ccd567a50116b7bada06df71a3bf0a07c424572e
```

```sh
docker exec p6-tigon-20261108 make -C apps/tigon native components epoch
docker exec p6-tigon-20261108 python3 apps/tigon/bootstrap_arm.py
docker exec p6-tigon-20261108 make -C apps/tigon arm arm-bench
```

`bootstrap_arm.py` 从固定 Ubuntu 源码包构建 glog 0.4.0 / gflags 2.2.2，强制 SHA256
匹配，产物只在 `build/tigon/deps-*`。使用已有 GCC 9.4 AArch64 交叉编译器，
`-march=armv8-a -mno-outline-atomics -static`；不依赖上游指定的 clang-15/lld-15。
上游预编译 `libcxlalloc_static.a` 不链接，由本目录 DSM backend 替换；jemalloc 未被源码调用，
本构建也不链接它。原子操作委托 Phase-2 ARM 平台层，未修改 Phase-2。

## 复现功能测试

```sh
docker exec p6-tigon-20261108 python3 apps/tigon/run_native.py --nodes 1 --workload components
docker exec p6-tigon-20261108 python3 apps/tigon/run_native.py --nodes 2 --workload components
docker exec p6-tigon-20261108 python3 apps/tigon/run_native.py --nodes 1 --workload ycsb
docker exec p6-tigon-20261108 python3 apps/tigon/run_native.py --nodes 2 --workload ycsb
docker exec p6-tigon-20261108 python3 apps/tigon/run_native.py --nodes 1 --workload tpcc
docker exec p6-tigon-20261108 python3 apps/tigon/run_native.py --nodes 2 --workload tpcc
docker exec p6-tigon-20261108 python3 apps/tigon/run_sim.py --nodes 1 --timeout 120
docker exec p6-tigon-20261108 python3 apps/tigon/run_sim.py --nodes 2 --timeout 180
docker exec p6-tigon-20261108 python3 apps/tigon/collect_evidence.py
```

所有运行生成独立目录、命令、退出码、日志和 `result.json`；模拟还保存 order 压缩证据、
guest 精确序列/值、协议责任计数和二进制 SHA。失败记录保留。只清理记录过的本次 PID。
native 使用端口 19260/19261，请串行运行 workload；进程 VA 不要求相同。

YCSB 每 partition 64 keys，50/50 read/write；2 节点 cross_ratio=50。
TPC-C 是明确的**缩小数据功能版**：每节点 1 warehouse、10 districts、每 district 10
customers/initial orders、100 items/stock；保持 mixed 五类事务代码和原一致性断言。
不是符合标准规模的 TPC-C 测量。每次只运行 1 秒功能窗口，不报告 QPS/ROI。
首轮native证据使用1000 customers/orders；续调ARM改为10并同步缩小last-name查询域。
ARM使用`--transactions 2`成功事务上限（完整执行/commit/WAL），而非1秒测量窗口；
每节点6core/3cluster以容纳main/input/logger/worker/manager五个pthread。

```sh
docker exec p6-tigon-20261108 python3 apps/tigon/run_sim.py --nodes 1 --workload ycsb --transactions 2 --timeout 420
docker exec p6-tigon-20261108 python3 apps/tigon/run_sim.py --nodes 2 --workload ycsb --transactions 2 --timeout 600
docker exec p6-tigon-20261108 python3 apps/tigon/run_sim.py --nodes 1 --workload tpcc --transactions 2 --timeout 900
docker exec p6-tigon-20261108 python3 apps/tigon/run_sim.py --nodes 2 --workload tpcc --transactions 2 --timeout 1200
docker exec p6-tigon-20261108 python3 apps/tigon/continuation_evidence.py
```

`--debug-flags/--debug-start/--debug-end`用于短窗口trace；`--raw-log`保留原输出，
`--gdb`断在UndefinedInstruction现场（历史fault脚本包含原PC专项检查）。
`--drain`仅诊断退出排空，尚无成功到达该点的验证，不把它作为默认修复。

## 语义与限制

- 正式主线参数固定 `TwoPLPasha`, `Clock`, `OnDemand`, phantom detection 开启、
  `enable_scc=false`, `scc_mechanism=NoOP`。SWcc flush 路径明确报错，不调用 dsm_flush 挤缓存。
- offset 编码为 `home * 128MiB + offset + 1`，当前仅 1/2 节点×1 socket；
  适配上游 packed metadata 的低 37 位，不可直接塞入 Phase-2 `dsm::ptr.bits`。
  decode 后通过 Phase-2 home/socket/range 检查。任意多 socket/2GiB 尚未实现。
- ring 保留上游 count/tail/head/ready 算法，ready 扩为 64 位并修正 header 大小；
  两节点测试是 node0 push、node1 pop，metadata 和 payload 都在 DSM，非宿主消息转发。
- 原生 reference 只能验证应用逻辑。ARM 组件通过不意味着整个 benchmark 或并发 latch
  压力通过：最终两节点读锁观测改为顺序观察，原并发版本存在活锁证据。
- WAL 改为检查 short-write/EINTR 的同步 write + fdatasync，关闭时排出最后 buffer；不使用 AIO。
  保留上游 epoch-version 与 group logger。完整数据库恢复仍需 redo 分帧/txn ID/epoch durable
  watermark、scan-for-update 日志、幂等 replay；测试 payload 恢复不能替代它。
- CAT 与 CLOCK 代码保留，最终 benchmark 观察到迁入和 shared access；未把未发生的 CLOCK
  eviction 计为最终验收。完整 ARM benchmark 当前有多线程 SE bring-up panic，详见报告。

## 与 P5 共用接口清单

| 边界 | P6 当前使用 | 共享约定 |
|---|---|---|
| 映射 | `dsm::platform::se_segment`, `dsm::space::resolve/at` | home/socket/offset/length，不交换 raw VA |
| 分配 | `dsm::allocator`，arena offset 65536 | P6 根表在 home0 offset64；P5 独立段/根表，不能同段重初始化 |
| 原子 | `load/store/cas/fetch_add`, `fence/completion` | acquire/release、token LL 前 DMB；不改 Phase-2 ABI |
| 时钟 | `tigon_dsm::monotonic_ns()`→steady_clock | ns 单位、模拟中用 guest clock；不能用 Docker 墙钟作为性能指标 |
| 持久化 | checked write + fdatasync | 与 Phase-3 同步 syscall 接口一致；DSM fence 不等于持久化 |
| ROI | 当前无 reset/dump/计时 ROI hook | `formal_roi=false`；未来统一 begin/end 标记、先功能后 P4 baseline |
| 证据 | backend/scope/workload/nodes/checks/SHA/退出码 | native、组件、完整 benchmark 结果分开标注 |

本目录没有修改 `apps/mysql_dsm/`，也没有引入 P5 源码依赖。
