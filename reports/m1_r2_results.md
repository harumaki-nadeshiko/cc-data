# M1 R2 调度与覆盖补强结果

任务日期：2026-10-28；运行环境时钟为2026-10-27。未 commit/push。构建、Python测试、参考测试与仿真全部在 `ubcc-dev:ubuntu20.04` 内执行。

## 构建与产物

本任务 **一次集成构建**：容器 `m1-r2-build-20261028`，`bash scripts/build_m1.sh`，退出0，耗时13分34秒。日志 `logs/m1-r2-build-20261028.log`，2944行 `scons: done building targets`。此后没有修改或重建 C++ / workload 源码；只完善调度器、checker负例和报告。

| 产物 | SHA256 |
|---|---|
|`build/ARM/gem5.opt`|`413fe1882fc3039f159dec58124776d0c6023618fed6211c4ae1ddec2271cbf9`|
|`build/bin/ubio`|`a5e69a9b084a1b79ee5f6515c607ef75a6eeb071f18433aa06e4046f4d833b6d`|
|`build/bin/networksim`|`712ac86cb5fdbd52a56f63b14b0e6c2eeb841ae1f159514fad66fe998fb86251`|

预编译目录 `build/m1/workloads/`：TC241–248 的1/2/8n1s，TC246/248的2n2s，249/250/251/252/253的2n1s，255的8n1s。回归也使用运行期轮数，同一ELF覆盖不同入口/轮数。

集成测试通过：atomic evaluator/replay/token reference、wire ABI reference、HA controller reference；Python当时19项通过，末次单测扩展到 **22/22**（atomic verifier 10、SE verifier 6、scheduler 6）。scheduler负例包含分片不重不漏、JSON/CSV失败集合和进程组超时清理。

## 调度器实测

准确命令（镜像内）：

```bash
python3 scripts/run_se_atomic_matrix.py \
  --jobs 4 --topos 2n1s --tcs 241,242 --arms ubcc --rounds 16 \
  --timeout 300 --gem5-bin /workspace/build/ARM/gem5.opt \
  --output logs/m1-r2-scheduler-smoke-v2
```

**8/8 PASS，失败集合为空**：两TC × Vanilla/Optimized × LSE/LLSC。独立ID、日志、IPC和session均写入逐项manifest；每项105–116秒，两波总计约232秒。结果在 `logs/m1-r2-scheduler-smoke-v2/{results.json,results.csv,summary.json}`。

首次 `logs/m1-r2-scheduler-smoke/` 为8 FAIL，均在启动前报 Docker可写层 `/tmp` `No space left on device`。已将默认IPC改为短随机 `/dev/shm/m1ipc-*`，重跑使用同一binary。保留首次记录，没有将启动失败算成协议失败或删除失败。

完整清单展开实测：`logs/m1-r2-plan-final/manifest.json` **168项**，A–H数量42/48/18/12/12/24/6/6；没有执行完整168短矩阵或长程矩阵。

## 同一构建的覆盖代表点

seed统一101，除说明外每节点1个工作线程，入口LSE；所有PASS同时包含严格Home/CPU checker及child退出/PeerExit握手。

| 项目 | 轮数/线程 | 结果 | 证据目录 |
|---|---:|---|---|
|UBCC TC241/242，两臂两入口|16|8/8 PASS|`logs/m1-r2-scheduler-smoke-v2/`|
|UBCC Optimized TC243|4|PASS，9 commits|`logs/m1-r2-gaps-smoke/`|
|UBCC Optimized TC244|4|PASS，40 commits；ABA失败SC与无干扰成功SC、revoke/Ack均有证据|同上|
|UBCC Optimized TC245|4|PASS，8 commits；OWNER_RECALL=4，INV_SEND/INV_ACK=8|同上|
|UBCC Optimized TC248|4|PASS，11 commits，11次publication retry；全部wire探针与transport drop/dup击中|同上|
|UBCC Optimized TC246|100|PASS，1700 commits；实际G_I/S/E/M、全部4/8B offset/guards与8类非法wire检查通过|`logs/m1-r2-state-smoke/`|
|HA TC241/248|4|2/2 PASS|`logs/m1-r2-ha-smoke/`|
|UBCC Optimized TC247，8n1s，T=1|2|PASS，54 commits|`logs/m1-r2-8n-smoke/`|
|UBCC Optimized TC247，8n1s，T=4|2|PASS，32个真实参与者、198 commits、8/8退出握手|同上|
|flag-off，UBCC TC249|4|PASS，4次成功独占对|`logs/m1-r2-flagoff-20261028/`|
|HA TC246 exact+overflow，TRACE默认采样|100|FAIL：UBIO抛FlatBitmapDirectory越界异常，整项deadline退出|`logs/m1-r2-ha-state-smoke/`|
|HA TC246，同binary，TRACE=off|100|FAIL：可完成，node0 guards/value errors=182；checker拒绝|`logs/m1-r2-ha-state-smoke-v2/`|
|UBCC Optimized TC248，2n2s|2|180秒及同binary600秒复测均deadline FAIL|`logs/m1-r2-dual-smoke/`、`logs/m1-r2-dual-smoke-v2/`|

checker最后补强后，使用原始日志对上述 **17项原子PASS全部重新校验通过**，未重建或用workload输出覆盖Home证据。加上flag-off共18个通过的代表run。不是168项短门禁通过。

## 尚未闭合、不能称M1-green

1. **HA TC246不能通过。** 新workload已真实触发overflow，默认TRACE在seam的调试日志中对overflow地址调用 `ha.directory().sharers()` 抛异常；关闭TRACE后仍有实际数据/guards错误，首次出现在generation67。不能通过关闭TRACE将该项标绿。一次构建预算已用完，未暗中改C++再构建。
2. **双socket没有通过证据。** TC248初始化普通写停在`ReadReq`等待，180秒及TRACE=off的600秒复测均失败；没有进入原子操作。不能把“2n2s产物已生成”当作socket路由验收。
3. TC254未定义，故不调度、不算PASS；TC247/255两节点三分离不适用。TC252 token入口不安装传统缓存，原L1 eviction用例仍不具备等价维护路径；保留严格失败而不伪造eviction。TC250/251/252/253/255的新token因果回归尚未本次端到端跑绿。
4. TC248本次已覆盖窗口外Busy、改指纹、逐字节结果重放、退休旧K、请求重复/响应丢失、publication admission重试和probe drain；没有覆盖全部child丢失/重复/重排组合、active/queue容量极小profile、完整Home资源表末尾清空与旧epoch publication定向拒绝。probe DRAIN不冒充全部协议资源drain。
5. 普通write merge已补TC245的generation数值与真实owner-recall绑定，不是任意普通store的完整流式全局history merge。LL/SC逻辑结果与逐wire提交分别判定；完整CPU维护→Home撤销及所有普通授权路径的严格因果证明尚未闭合。
6. 本次TC247八节点T=4通过2轮，未抵扣100轮/1000轮/100k连续门禁；HA只跑了部分代表点，双socket/所有臂入口/全部seed未全覆盖。没有M1-short-green或M1-full-green声明。

## 本次修改文件

- 新增：`scripts/run_se_atomic_matrix.py`、`tests/e2e/test_se_atomic_matrix.py`、`reports/m1_r2_matrix_usage.md`、本报告。
- 调度/预编译接线：`scripts/build_m1.sh`、`tests/e2e/run_multi.sh`、`tests/e2e/test_e2e.py`。
- workloads/checker：`tests/e2e/workloads/{e2e_atomic_common.h,e2e_se_llsc.h,e2e_se_interference.h}`、`tests/e2e/{atomic_verify.py,test_atomic_verify.py}`、`tools/atomic_rmw_reference_test.cc`。
- Home：`modules/ubiomodule/{UBCCController.hh,UBCCController.cc,ubio_main.cc}`、`modules/hamodule/{HAController.hh,HAController.cc}`。
- gem5子仓：`src/mem/ruby/protocol/chi/ep/{UBAdapter.hh,UBAdapter.cc}`、`src/mem/ruby/system/Sequencer.cc`。

工作区原有大量未提交改动保持；本清单只列本任务触及文件。全部CLI、完整短矩阵及400线程四机分片示例见 `m1_r2_matrix_usage.md`。
