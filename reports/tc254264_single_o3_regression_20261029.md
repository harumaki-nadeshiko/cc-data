# TC254/TC264 取消 CPU 模型热切换：代码和实测回归

日期：2026-10-29。仓库：`/mnt/data2/cgc/cc-ep`。

## 结论

已实现 TC254/TC264 从实例化开始使用 O3，删除两项的运行时模型替换、workload 的 op5 请求和接管后二次驻留，保留同模型真实迁移。已构建并实际跑完全部 90 配置各 10 轮的回归请求。**回归不通过：0 PASS、88 FAIL、2 TIMEOUT。1000 轮门禁为 90 BLOCKED，没有启动。**

不能把完成取消热切换等同于生命周期或协议验收通过。TC254 全部停在冷 drain，正式完成轮数为 0；TC264 全部输出 ish/osh/sy 各 10 轮，但严格因果证据、退出责任、快照或 runner 截止仍失败。

没有执行 558 全量扫描，没有 git commit/push。用户原有脏文件未回退。

## 代码改动

| 文件 | 本次改动 |
|---|---|
| `tests/e2e/test_e2e.py` | `_needs_switch_cpus` 只保留 hybrid；hybrid 只允许既有 TC143；两项直接创建 O3，不创建 future 替换模型；删除 precheck/switch 分支；迁移工作/备用集合直接从真实已连接 CPU 建立，备用只驻留一次，结束后释放；drain/migration/return 统一显式 resume 后唯一 activate；记录实际 Python CPU 类及 SimObject 类型、零切换及冷阶段控制事件 |
| `tests/e2e/workloads/e2e_memory_order_common.h` | 删除“冷尝试 TimingSimple”、两处 op5 和备用上下文二次驻留；冷 LL/SC 独立 `phase=cold`，保留真实 op3 drain；TC264 六指令原 O3 就地预检并逐 PE 输出结果 |
| `tests/e2e/run_multi.sh` | launch manifest 的 setup/measurement/final 及 `_model` 字段统一 O3，`switches_expected=0` |
| `scripts/run_phase1_wrapup_matrix.py` | 配置身份及 launch 校验同步单模型字段，保留既有 5/17/7 权重调度 |
| `scripts/run_single_model_regression.py`（新增） | 只选 TC254 的 72 项和 TC264 的 18 项；先 90×10，全通过才 90×1000；复用冻结产物、加权资源池、5s/120s watchdog；不触发编译或 558 sweep |
| `tests/e2e/memory_order_verify.py` | 删除强制 TimingSimple→O3 接管；检查全端点实际 `ArmO3CPU`/`BaseO3CPU`、单模型配置、零切换、六指令预检、独立冷准备、drain 关闭→resume→唯一 activate；保留同模型迁移和原严格因果/终态判定 |
| `tests/e2e/test_memory_order_verify.py` | 增加单模型合法正例及标签不一致、实际模型错误、热切换、伪接管、缺端点、缺冷关闭、提前/重复 activate 负例 |
| `tests/e2e/test_phase1_wrapup_matrix.py` | 增加精确 90 项、单模型、轮数、权重及 watchdog 合同测试 |
| `gem5/src/cpu/BaseCPU.py`、`gem5/src/cpu/base.hh`、`gem5/src/cpu/base.cc` | 导出真实 `phase1DrainClosed`；要求 DrainManager 真正 Drained，迁移/恢复前恢复受控 Suspended；activate 强制 Running 且只能激活受控 Suspended 上下文 |
| `gem5/src/cpu/simple/timing.cc` | activate 仅在 drain state 为 Running 时安排 fetch；保留原 `assert(!fetchEvent.scheduled())` |
| `gem5/src/mem/ruby/system/Sequencer.hh`、`gem5/src/mem/ruby/system/Sequencer.cc` | 把 DRAIN_END 证据放在真实全系统 drain 已关闭处；区分 DRAIN_END 和 RESUME；迁移目的 Sequencer 记录一次恢复；不清除活动责任表 |

控制侧新顺序为：`suspend → m5.drain → phase1DrainClosed → 同模型迁移（适用时）→ DrainManager.resume → phase1ActivateContext → simulate`。本次 TC254 运行未跨过冷 `m5.drain`，因此没有取得其后阶段的 E2E 成功证明。

## 构建和自验

所有构建、测试、模型运行及仿真均在 `ubcc-dev:ubuntu20.04` 内执行。镜像 ID：

`sha256:d16aec7a25204218bf21103e6daaf0032db62e37e5fe1c504df66b236ee46ea6`

只执行了一次二进制构建：

```text
docker container: tc254264-single-o3-build-20261029
bash scripts/build_m1.sh --jobs 24 --workload-jobs 6
实际 gem5: scons -C gem5 /mnt/data2/cgc/cc-ep/build/ARM/gem5.opt -j16
gem5 构建耗时: 382.4 s
build/m1/epoch-20261029-043017-1/epoch.json: PASS
```

参考测试、全部 workload 构建、固定模型门禁及 7 个 Python 测试套件全部 PASS；其中 memory-order checker 37 测试、matrix 21 测试。

第一次 90 项运行发现新加实际模型字段使用 `cpu.type`，其值是 `BaseO3CPU` 而非 Python 子类 `ArmO3CPU`。随后把实际类和 SimObject 类型分别记录，checker 同时检查两者。通过 `scripts/phase1_recheck_gates.py` 重新执行模型及 Python 门禁并封存新源码身份，**没有重新编译、没有改动任何二进制**。第一次结果原样归档，不计为 PASS，也不替代最终结果。

最终 `build/m1/epoch.json` 为 PASS，identity：

```text
source_sha256=c3002b978d53a56f354bbe1f941075630762d205e3c677916fb22f0c11a353e2
binary_sha256=f9fa6dfd31bd418d884c64d7b5858aed408b135bd2cc89e136689f621bb89452
model_sha256=fbad64de4313633e956b9cb5c05ab6f5fa309cfa7a7cd75d333ccc12d3a81798
epoch_sha256=c826cd8a8a40955085ed00564ace419c2f24c1819b4bee33d6141c1d19355e9a
```

二进制 SHA256：

```text
a904d340004c16e35dc094ed71e946b7718e1d4f29f8fa062cdee6a4a8b486f1  build/ARM/gem5.opt
70d89a31e29f052f1bf5a3dbfe0de3f9431d9f4af8ba0cc0f60a03d82c91bbff  build/bin/ubio
94f3e65cb2ce20257611eab1cff2b4f80d7ef70e10b1a0f5af2ec6367d401b89  build/bin/networksim
ee203c5f325fd320f328bf5e009556887f6c05619772e5bc6a071719a8bd1a13  build/bin/barrier_manager
```

构建后、传输后、最终回归及审计后 SHA256 一致；最终完整冻结源码/产物检查 PASS。

## 最终 90×10 回归

远端独立根目录（没有覆盖既有 phase1 运行目录）：

`cgc@10.129.163.38:/mnt/data-xfs/cgc/cc-ep-remote/tc254264-single-o3-20261029`

容器：`tc254264-single-o3-regression-v2-20261029`，退出码 1。

```text
python3 scripts/run_single_model_regression.py \
  --output logs/tc254264-single-o3-v2-20261029 \
  --slots 384 --ram-gib 700 --jobs 76
```

实际 RAM 调度上限 699 GiB；权重 2n1s=5、8n1s=17、2n2s=7；watchdog 保持采样 5 秒、业务停滞 120 秒。峰值使用 384 槽、59 个并行 run，槽利用率 90.17%；矩阵调度耗时 699.77 秒，含收尾哈希的阶段耗时 701.71 秒。

| 测试 | 配置数 | PASS | FAIL | TIMEOUT | BLOCKED |
|---|---:|---:|---:|---:|---:|
| TC254 | 72 | 0 | 72 | 0 | 0 |
| TC264 | 18 | 0 | 16 | 2 | 0 |
| 合计 | 90 | 0 | 88 | 2 | 0 |

按用户的 PASS/FAIL/BLOCKED 三态口径，TIMEOUT 归非通过 FAIL：**0 PASS / 90 FAIL / 0 BLOCKED**；原始结果保留 88 FAIL + 2 TIMEOUT。

### 完整失败集合

**TC254：** `context/migration/drain/pending-ll × legacy/token × 2n1s/8n1s/2n2s × vanilla/optimized/ha-vi`，72 项全部 FAIL。

全部报 `FAIL_LIVENESS_STALL: ROI unfinished; no new logical return/round for 120s`。审计记录 72 次冷 drain 开始、0 次冷 drain 关闭、0 个正式完成轮次；冷标记 round=10 不是完成 10 轮。

本地同 SHA 的定向 Drain 日志进一步确认：CPU0/1 以及数据/指令 Sequencer 已 signal drain done；CPU2/3 在进入 drain 时已退出、没有活动线程，BAC/Fetch/IEW 仍报告未排空，未发出 drain done。此缺陷阻断所有 TC254 正式场景。证据：

`logs/tc254-single-o3-drain-diagnostic-v3/gem5_tc254_node0/gem5_debug.log:81–112,137,223,346,2501`。

**TC264：** 下表列出全部 18 项，seed=101，ish/osh/sy 每阶段请求 10 轮。

| 拓扑 | 域 | vanilla | optimized | ha-vi |
|---|---|---|---|---|
| 2n1s | split-ISH | FAIL-C | FAIL-O | TIMEOUT |
| 2n1s | wide-ISH | FAIL-O | FAIL-S | TIMEOUT |
| 8n1s | split-ISH | FAIL-S | FAIL-S | FAIL-C |
| 8n1s | wide-ISH | FAIL-S | FAIL-S | FAIL-C |
| 2n2s | split-ISH | FAIL-O | FAIL-C | FAIL-C |
| 2n2s | wide-ISH | FAIL-O | FAIL-O | FAIL-C |

- FAIL-C，6 项：watchdog 为 PASS_WATCHDOG，但严格 checker 报 `FAILED: 'clockAligned'`。原生 fence SNAPSHOT 没有提供判定器要求的对齐时钟证明，不能把 guest 完成输出当作完整因果验收。
- FAIL-S，5 项：`FAIL_PROTOCOL_STALL: exited with live CPU/requester/Home/cut/turn obligations`。
- FAIL-O，5 项：缺最终 Home 快照；其中 2n2s/split-ISH/vanilla 另缺 node0 的 EP、CPU、Node 快照。
- TIMEOUT，2 项：2n1s/ha-vi 的 split/wide，达到冻结墙钟截止，watchdog 收据仍为 RUNNING，runner 没有完成退出收尾。

TC264 原始 guest 日志共有 ish/osh/sy 各 180 个 ORDER_ROUND_DONE，等于 18 配置×每阶段10轮；这不是18个PASS。

## 1000 轮结果

10 轮门禁没有全绿，未启动任何 1000 轮仿真：TC254 **72 BLOCKED**，TC264 **18 BLOCKED**，合计 **90 BLOCKED**。原因统一为 `90x10 gate failed`，每项有独立 manifest 和 blocked 结果。

## 断言和模型审计

- `gem5/src/cpu/simple/timing.cc:124` 的 `assert(!fetchEvent.scheduled())` **没有删除，仍保留**；同文件另一处同断言也保留。
- 最终90项日志扫描：该精确断言触发 **0次**。
- 1440 个实际实例化 CPU 的 Python 类全部为 `ArmO3CPU`，类型字段为 `BaseO3CPU`；模型切换事件 **0次**。
- 收到68个最终 process manifest，全部 `switches_observed=0`；其他端点未完成终态，不能声称全部端点正常退出。

## 结果位置

本地：

- `logs/tc254264-single-o3-v2-20261029/audit.json`：逐日志模型、切换、断言、冷关闭及每阶段轮数审计。
- `logs/tc254264-single-o3-v2-20261029/rounds-10/{manifest.json,results.json,results.csv,summary.json,scheduler.json,plan.json}`：完整90项及失败集合。
- `logs/tc254264-single-o3-v2-20261029/rounds-1000/{results.json,results.csv,summary.json}`：90项BLOCKED。
- 上述目录 `runs/*/` 已回收 runner、verify、watchdog、子进程状态及结果收据；完整 gem5/UBIO 原始日志和 guest 输出保留远端同名目录及其 `build/runs/<run_id>/`。
- `logs/tc254264-single-o3-20261029/`：第一次90项原始结果及只读审计脚本；第一次亦为0 PASS/88 FAIL/2 TIMEOUT。

仍失败的事项明确保留：**TC254 冷 drain 不能关闭；TC264 缺时钟因果证据、退出活动责任、终态快照和 runner 超时。** 本次不宣称回归通过或 Phase1 完成。
