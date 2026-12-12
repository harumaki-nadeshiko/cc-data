> 后续进展（2026-11-03）：TC261 1000 轮已 PASS；TC254 context 已通过 10 轮 smoke，drain/migration/pending-ll 仍未闭环。见 `reports/ha_full_local_20261103.md`。

# HA full 本地补齐与复测：未完成，未全绿

## 范围与实现

本次按 `run_upgrade_orphan_retest.items()` 的历史 609 合同生成 HA 分支，
不是此前 195 项或 25 项样本。原有 HA 项 202 个：162 个 TC256–264 短项、
16 个回归、24 个 TC254 生命周期阻塞项。另注册历史 3 个 token negative 的
HA 对应项，计划合计 205：181 可启动、24 BLOCKED。普通项保持 1000 轮，
negative 保持原合同 3 轮；TC260 保持原四阶段，不减少检查。

新增 `scripts/run_ha_full.py`：

- 注册 TC256–263 所有已有 variant/domain 的 HA 启动合同、HA 回归、TC264 split/wide。
- 每个 TC/variant/domain/entry/monitor 选原始完整合同，轮换三拓扑，样本共 69 项。
- 样本首个非 PASS 后停止接纳及活动项；样本全过才自动启动 full。
- 使用原流式 checker、gzip EOF/CRC 和 zstd 回读认证、真实磁盘 scratch。
- 本机 32 核，Docker 配额及准入预算 30 核。线程上限 30 不先于加权核预算生效。
- 5 秒采样、120 秒无有效逻辑进展失败；PASS 仅摘要和判定，non-PASS 无损 zstd。
- 按精确 PID/出生时间及子进程 CPU jiffy 差测量各拓扑核用量，后续权重取峰值乘
  1.15 向上取整。首轮用保守 5/17/7 权重采样，第三轮使用第二轮实测权重。

修改 `modules/ubiomodule/ubio_main.cc`：HA 重传校验不再拿召回或内存返回后
被改写的 `context.data/hasData` 对比原始上传；改用不可变 `orderWire`。
completed permission 同样保存原始上传，而不是最终返回数据。未删改非法重传检查。

修改 `gem5/src/mem/ruby/system/Sequencer.{cc,hh}`：HA 返回 post-store line 后，
原 APPLY 证据把该最终值当作 previous，导致 TC261 coverage 缺失。
在有效输入 line 上、应用 CPU packet 前保存 previous/guard，供实际 APPLY 事件使用。
这项改动已编译，但第三轮在完成验证前发生协议停滞，尚无 TC261 PASS 收据。

新增 `tests/e2e/test_ha_full.py`：范围、完整样本合同、HA/TEST-ONLY 开关、
直接编译执行真实重传比较函数的正反例。未修改 verifier 或放松检查。

TC254 的 context/migration/drain/pending-ll × legacy/token × 三拓扑共 24 个 HA 项
仍 BLOCKED：启动器与 workload 未实现生命周期操作，`llsc-pair` 不作替代。
历史 48 个 UBCC 生命周期项也未实现，不属于此次 HA 执行范围。

## Docker 构建与单测

全部使用本地 `ubcc-dev:ubuntu20.04`，无宿主构建或执行测试，无 commit/push。

- ubio 重建成功：`logs/ha-full-ubio-build-20261102.log`。
- gem5 重建成功：`logs/ha-full-gem5-build-20261102.log`。
- HA full 新增测试：4/4。
- streaming order：9/9，包含错误注入与 full-reference 等价性。
- memory order：37/37。
- protocol watchdog：41/41。
- Phase1 matrix：27/27。
- order injection：8/8，逐测试独立进程运行。原整套同进程运行时，前面的 checker
  留下地址空间限制，最后一个 C++ 链接出现 mmap/bad_alloc；独立进程全部通过。

## 本地实测

|轮次|PASS|FAIL|TIMEOUT|ERROR|STOPPED|NOT_RUN|墙钟秒|
|---|---:|---:|---:|---:|---:|---:|---:|
|1|0|1|0|0|2|66|127.603|
|2|0|1|0|0|2|66|389.089|
|3|0|1|0|0|3|65|309.664|

三轮测试墙钟合计 826.355 秒，不包含诊断、修改、构建和单测。
最新一轮峰值：加权准入 30 核、4 个并发项；容器实测忙核峰值 30.066，
宿主采样峰值 30.676（5 秒采样会受统计边界影响）。所有本次仿真容器均已退出。

唯一实际失败配置均为：
`short-tc261-store-order-split-ISH-ordinary-8n1s-ha-vi-s101`。

1. 第 1 轮：Sequencer HA write permission 返回 InvalidArgument；已修复原始请求与
   演变中返回缓冲区混用的重传比较。
2. 第 2 轮：watchdog PASS，但 verifier 拒绝
   `missing same-value/dirty-owner/guard store coverage`；已修改真实输入值采样位置。
3. 第 3 轮：`FAIL_LIVENESS_STALL`，ROI 未结束，120 秒无新逻辑 return/round，
   business=48。不是墙钟 TIMEOUT，不以 tick 增长认定进展。
   Home7 `outstanding=1, pending_requesters=2, ordinary_pending=3, permission_pending=3`；
   EP0 `pending_install=1, store_queue=22, pending_requests=52`；
   EP1 `pending_install=1, pending_requests=89, pending_order_ack=1`；
   EP5 也有 pending_install=1。该停滞尚未修复。

第三轮停止的同批项：TC246 2n1s LSE、TC246 2n2s LL/SC、TC260 dmb-osh 2n2s。
这些不是 PASS，也不记作独立协议 FAIL。

## full 状态与证据

**HA full 未启动，未全绿；未完成用户要求的全内容闭环与全矩阵复测。**
不能把未启动项记为 PASS、FAIL 或已验证 BLOCKED。full 无执行结果计数；
计划中确定的实现阻塞为 TC254 24 项。TC256–263 注册齐全不代表其 HA 运行路径已经验证。
下一步必须修复第三轮 TC261 停滞，再完整通过 69 项样本，才能执行 181 项 full。

本地目录（Docker 内同路径前缀替换为 `/work`）：

- `/mnt/data2/cgc/cc-ep/logs/ha-full-local-20261102/`
- `/mnt/data2/cgc/cc-ep/logs/ha-full-local-r2-20261102/`
- `/mnt/data2/cgc/cc-ep/logs/ha-full-local-r3-20261102/`

每轮 `sample/{manifest,results,summary,scheduler,resources,core-weights}.json`；
活动失败及停止项的 zstd 证据位于 `sample/runs/`。
最新失败运行：`p1-0117f3d47717f1927595-9cf8dda818`，
`watchdog_tc261.json` 保留完整 endpoint 与 Home 责任快照。
未使用远端，无远端输出目录。
