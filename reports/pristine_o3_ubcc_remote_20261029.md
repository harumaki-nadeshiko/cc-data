# 还原原生 O3 drain、删除 TC254/264 生命周期：代码与远端实测

日期：2026-10-29。仓库 `/mnt/data2/cgc/cc-ep`。没有 git commit/push。

## 结论

已还原指定 CPU 文件、删除 TC254/264 的 suspend/migration/drain/pending-LL 控制，完成 Docker 构建及远端 UBCC-only 实测。

**最终 64 项：8 PASS、56 FAIL、0 TIMEOUT、0 ERROR、0 BLOCKED。**

构建通过不等于协议回归通过。TC254/264 均仍失败，M1/M2 的 token/原子结果 ACK 收尾仍失败；完整失败收据保留，未放宽 fence 因果或退出责任检查。

## 改动文件

### 原样还原

以下四个文件逐字节等于 gem5 子模块 HEAD `4a00c03db230c117168fff38ac1b915a1e4c8f9e`：

- `gem5/src/cpu/base.cc`
- `gem5/src/cpu/base.hh`
- `gem5/src/cpu/o3/cpu.cc`
- `gem5/src/cpu/simple/timing.cc`

为消除已删除接口的导出和 override，同时清理：

- `gem5/src/cpu/BaseCPU.py`
- `gem5/src/cpu/o3/cpu.hh`

这两个文件也已与子模块 HEAD 完全一致。六文件 `git -C gem5 diff --exit-code -- ...` 返回 0。

### 功能清理与验证

| 文件 | 改动 |
|---|---|
| `gem5/src/arch/arm/linux/se_workload.cc` | 保留 syscall 438，op6 直接调用 `EPBackend::armOuterOrderInjection`，不再绕经 BaseCPU；已退休生命周期操作返回 `-EOPNOTSUPP` |
| `gem5/src/mem/ruby/system/Sequencer.{cc,hh}` | 仅移除无调用方的 `phase1DrainClosed`；保留 LL/SC 证据、普通 monitor/请求、CHI/UBCC/HA 原子路径；改写过时 drain 注释 |
| `tests/e2e/test_e2e.py` | 删除整段生命周期调度、resume、迁移备用 CPU、TC254 控制状态；只保留 TC143 hybrid 模型切换；TC254/264 从实例化起为 O3 |
| `tests/e2e/workloads/e2e_memory_order_common.h` | 删除 TC254 的所有生命周期 syscall 及备用上下文驻留；保留冷 LL/SC、实际测量 LL/SC、独立 PE LL/SC、rendezvous 和 TC264 六指令/fence/scope/独立流量操作 |
| `tests/e2e/run_multi.sh` | TC254 合同改为 `llsc-pair`，不再宣称 monitor-lifecycle |
| `tests/e2e/memory_order_verify.py` | TC254 使用明确的直接 O3 pair 合同：真实 SC 数、前序 LL 身份、返回状态、每轮值、独立 PE、终态均检查；不把额外没有 SC 的 LL 当成提交对；禁止生命周期控制事件 |
| `tests/e2e/protocol_watchdog.py` | 直接 O3 pair 进度需真实 LL/SC 端点和逐轮值；清除已完成逻辑调用，不用 tick 代替进度 |
| `scripts/run_phase1_wrapup_matrix.py` | 退休 TC254 四种生命周期配置，改为 legacy/token 的 `llsc-pair`，同步计划数量 |
| `scripts/run_single_model_regression.py` | 同步退休生命周期后的 36 项计划 |
| `scripts/phase1_build_epoch.py` | 纳入新清理合同单测 |
| `scripts/run_pristine_o3_ubcc.py` | 新增本次精确 64 项 UBCC-only 运行入口，复用加权调度，预编译 ELF，只读二进制、前后哈希检查 |
| `tests/e2e/test_memory_order_verify.py`、`test_phase1_wrapup_matrix.py`、`test_pristine_o3.py` | 更新合同、配置数量和负例；增加无 CPU 生命周期接口、已退休场景拒绝、真实 LL/SC 证据检查 |

TC254 现在只接受 `llsc-pair`；`context/migration/drain/pending-ll` 配置被明确拒绝，不能把这些旧标签当作仍有生命周期覆盖。TC264 保留 `split-ISH/wide-ISH`。

未改动本次要求保留的 `EPBackend.cc` op6 实现、CHI 协议文件、UBCCController、HAController 和 UBAdapter 原子处理。

## grep 和运行时模型审计

对 `gem5/src` 的 `.cc/.hh/.py` 搜索以下表达式，**0 匹配**：

```text
phase1(Suspend|Resume|Activate|Drain|ContextMov|ContextSuspended|Migrate|ReleasePendingLl)
phase1Control\(|Phase1ControlState|_resume_drained|m5\.drain\(
```

同样检查 `tests/e2e/test_e2e.py`：0 匹配；`_order_migration`：0 匹配。

workload 头文件剩余 `ocontrol` 只有函数定义，以及 TC260、TC262 的 op6 注入调用；TC254/TC264 没有调用。

远端最终 24 项 TC254/264 的实例化日志：

- 384 个 Python CPU 类全部 `ArmO3CPU`，384 个 SimObject 类型全部 `BaseO3CPU`；
- `[E2E-CPU-SWITCH]`：0；`[ORDER-CONTROL]`：0。

## Docker 构建

镜像：`ubcc-dev:ubuntu20.04`，ID：

```text
sha256:d16aec7a25204218bf21103e6daaf0032db62e37e5fe1c504df66b236ee46ea6
```

首次构建在 ccache 写 `/ccache` 时失败：Docker 所在根文件系统满，`No space left on device`；没有成功生成新 gem5。改为 `CCACHE_DIR=/mnt/data2/cgc/cc-ep/build/ccache` 后续建成功。**两个构建尝试，一次成功集成构建；之后未再编译、未修改二进制。**

成功命令（全部在 Docker 内）：

```text
bash scripts/build_m1.sh --jobs 16 --workload-jobs 6
scons -C gem5 /mnt/data2/cgc/cc-ep/build/ARM/gem5.opt -j16
```

gem5 编译链接 399.089 秒；framework/native/workloads、7 个 C++ 参考测试、固定模型门禁、8 个 Python 测试套件均 PASS，共 143 个 Python 单测。

首轮运行发现新 checker 对额外未提交 LL 的计数错误，修正 Python checker 后，使用 `phase1_recheck_gates.py` 仅重新执行模型/Python 门禁并封存身份，**未重新编译**。第二轮完整重跑全部64项，不复用首轮 PASS。两轮均为 8 PASS/56 FAIL，首轮原始证据保留。

最终本地完整冻结源码/产物验证：PASS。

```text
source_sha256=cf63b54c5ae9ba29374a61ce70d6120129cf7e119b8473dc34120058d6d8681a
binary_set_sha256=a5c950938ea6ef2235d1be05a9b92cb8eec886b069a2831dc60c2c1084dc0213
epoch_sha256=35ced3de44cdbfabe7530259c13e539da5f00edbffb893c3c8666ce798f4675c
```

二进制 SHA256（本地构建后、远端传输后、两轮运行后相同）：

```text
8b9eed695b1427104254c59b883029b1ecd6b382e6885354e6dd4d99add47e4c  build/ARM/gem5.opt
70d89a31e29f052f1bf5a3dbfe0de3f9431d9f4af8ba0cc0f60a03d82c91bbff  build/bin/ubio
94f3e65cb2ce20257611eab1cff2b4f80d7ef70e10b1a0f5af2ec6367d401b89  build/bin/networksim
ee203c5f325fd320f328bf5e009556887f6c05619772e5bc6a071719a8bd1a13  build/bin/barrier_manager
```

## 远端执行

主机：`cgc@10.129.163.38`。独立根目录：

```text
/mnt/data-xfs/cgc/cc-ep-remote/pristine-o3-ubcc-20261029
```

最终容器：`pristine-o3-ubcc-v2-20261029`，镜像同上，退出码1，非 OOM。实际命令：

```text
python3 scripts/run_pristine_o3_ubcc.py \
  --output logs/pristine-o3-ubcc-v2 --slots 192 --ram-gib 400 --jobs 32
```

全部64项环境 `EP_HA_PROFILE=ubcc`，策略只含 vanilla/optimized；没有运行 HA-VI。

- TC254：legacy/token × 3拓扑 × 2策略，12项，各请求10轮。
- TC264：split-ISH/wide-ISH × 3拓扑 × 2策略，12项，ish/osh/sy 各10轮。
- 回归：TC241/242/249/253/246 × 2n1s/8n1s × 2策略 × lse/llsc，40项，各100轮；保持原有 TimingSimple 回归合同，未擅自改为 O3。
- 权重：2n1s=5、8n1s=17、2n2s=7；峰值192槽、32项并行；实际槽利用率87.36%。
- watchdog：5秒采样/120秒业务停滞；未因 tick 增长延长停滞期限。
- 调度实测472.69秒；含资源监视收尾480.74秒；平均152.03核、峰值实际内存36.32GiB。
- 最终源文件及所有本次选用二进制/ELF 的前后哈希检查 PASS。

## 最终结果

下表 `PASS/FAIL` 为运行项数，不是 guest 输出轮数。

| 测试 | 轮数 | 2n1s PASS/FAIL | 8n1s PASS/FAIL | 2n2s PASS/FAIL | 合计 PASS/FAIL |
|---|---:|---:|---:|---:|---:|
| TC254 | 10 | 0/4 | 0/4 | 0/4 | 0/12 |
| TC264 | 10/每scope | 0/4 | 0/4 | 0/4 | 0/12 |
| TC241 | 100 | 0/4 | 0/4 | — | 0/8 |
| TC242 | 100 | 0/4 | 0/4 | — | 0/8 |
| TC249 | 100 | 2/2 | 2/2 | — | 4/4 |
| TC253 | 100 | 2/2 | 2/2 | — | 4/4 |
| TC246 | 100 | 0/4 | 0/4 | — | 0/8 |
| **总计** | | **4/24** | **4/24** | **0/8** | **8/56** |

TIMEOUT/ERROR/BLOCKED 均为0。

### 精确失败集合（56项）

令策略集合 `P={vanilla,optimized}`、拓扑集合 `T={2n1s,8n1s,2n2s}`、回归拓扑 `R={2n1s,8n1s}`：

1. TC254：`llsc-pair × {legacy,token} × T × P`，12项全部失败。
2. TC264：`{split-ISH,wide-ISH} × T × P`，12项全部失败。
3. TC241、TC242、TC246：`R × P × {lse,llsc}`，各8项，共24项全部失败。
4. TC249、TC253：`R × P × {llsc}`，各4项，共8项失败。

8个 PASS 恰为 `TC249/TC253 × R × P × lse`，均为 legacy 执行合同；entry 标签不代表实际采用了 LSE。

### 尚未通过的问题

- **TC254 legacy**：主 PE 的10轮值检查完成；独立 PE 首轮出现 `status=1 value=0`，之后值落后一轮，真实报错。2n1s/2n2s 四项严格 checker 报 `independent O3 pair failed`；8n1s两项另有退出活动责任未清。
- **TC254 token**：六项都有实际 guest SC失败和值未递增，例如第0轮 `fresh_status=1 fresh_value=0 errors=1`；watchdog 按错误停止，未把请求10轮等同完成10轮。
- **TC264**：全部12项均输出 ish/osh/sy 各10轮；其中9项 watchdog PASS，但严格 checker 缺 `clockAligned` 证据；3项8n1s先报退出活动 CPU/requester/Home/cut/turn 责任未清。完成轮次不计为验收 PASS。
- **M1/M2**：32项失败全部报最终 EP `result_ack_streams=1`。TC241/242 位于最后参与节点（2n为node1，8n为node7），TC246及TC249/253 token位于node0。源码该计数来自 `UBAdapter::_atomicAckRetries.size()`；本次没有删除该责任表或放宽终态判定。

## 证据位置

本地最终结果：`logs/pristine-o3-ubcc-v2-remote/`

- `manifest.json`：精确64项、轮数、权重、watchdog合同。
- `results.json`、`summary.json`：最终状态、全部56项失败集合、哈希检查。
- `audit.json`、`audit.txt`：逐项实际错误、轮次、CPU模型、零切换/零控制证据。
- `scheduler.json`、`resources.json`：实测调度和资源。
- `runs/*/`：runner、verify、watchdog及子进程退出收据。

完整 gem5/UBIO 原始日志、guest输出和复制的ELF保留远端：

```text
<远端根>/logs/pristine-o3-ubcc-v2/runs/
<远端根>/build/runs/
```

首轮原始结果：本地 `logs/pristine-o3-ubcc-v1-remote/`，远端 `logs/pristine-o3-ubcc/`。

构建证据：`logs/pristine-o3-build-20261029.log`（缓存空间失败）、`logs/pristine-o3-build-resume-20261029.log`（成功）、`build/m1/epoch-20261029-082228-8/`；Python修正后复核 `logs/pristine-o3-recheck-20261029.log`。
