# 剩余修复与远端复测收据（2026-10-30）

## 正式结果

- **192 项：192 PASS / 0 FAIL / 0 TIMEOUT。**
- **3 个 token 负例：3 PASS / 0 FAIL / 0 TIMEOUT。**
- 总计 195/195；失败集 `[]`；runner 容器退出码 0；最终源码和产物哈希检查 PASS。
- TC254：36/36 PASS；TC264：36/36 PASS；TC246：24/24 PASS。
- TC241、242、249、253：各 24/24 PASS。TC250、251、252：各 1/1 PASS。
- 远端根目录：`/mnt/data-xfs/cgc/cc-ep-remote/remaining-fixes-20261030`。
- 正式输出：该目录下 `logs/retest-192-plus3/`；原始逐项 `runs/*`、`result.json`、`watchdog_tc*.json`、`verify_tc*.log`、进程退出码及 guest 输出全部保留。
- 本地结果副本：`logs/remaining-fixes-20261030/retest-192-plus3/`；额外审计：`logs/remaining-fixes-20261030/final-audit.json`。

## 构建与执行

所有构建、交叉编译、单测、日志重放及仿真均在 `ubcc-dev:ubuntu20.04` 中运行。

2+3 共用一个集成 gem5 产物；首次 scons 因容器默认 `/ccache` 空间耗尽中断，设置工作区 `CCACHE_DIR=build/ccache` 后继续完成同一集成构建，未拆成两个功能构建。产物：

```text
gem5.opt SHA256
711a37594b3011cee571c9eea757391684cd80b4c1cbb223e4a5f04b35dd4b87

ubio SHA256
255ca767f1711812082c1c9068574d6145d5010a72bad7a28e8ab31230b87c36

TC264 2n1s ELF SHA256
4c18f50c87aaf35cb9da76318a4d0db3951a601efaf3d50870ae6eb56e4bb66f
TC264 2n2s ELF SHA256
8367267b78286cf182e1630bb38f10917f00742d5acb1a52bb729edd89cbf7d1
TC264 8n1s ELF SHA256
04ec92fbb7bccdef7803c36c1d80ea42ad9dc19e72e13d9b908c4dcfeb3c5cde
```

远端正式调用（容器使用远端 cgc 的 UID/GID，避免 NFS root-squash）：

```text
python3 scripts/run_remaining_retest.py \
  --output logs/retest-192-plus3 --slots 384 --jobs 76 --ram-gib 900
```

64 个原配置 × seeds 101/202/303 = 192 项，另加 TC250/251/252 的 3 轮 token-cancel-safety 负例；合同、轮数、CPU 模型和既有 p1/p2 保留。加权槽为 2n1s=5、8n1s=17、2n2s=7，watchdog 5 秒采样 / 120 秒业务停滞；正式峰值 384 槽、53 个并发项，墙钟 1106.748 秒，加权槽利用率 94.91%。

正式冻结源码 SHA256：`1ca78b39fc2ebcc5b2d6e33fbf5040399d73cc2933a67e78e3d3ef9af65db5db`。完整逐文件和产物清单见 `build.json`。

## 实现

### 1. P-LOGICAL

- `tests/e2e/protocol_watchdog.py`：primitive 按 session/node/socket/cpu/contextGeneration/invocation 配对并持久保存终态；不再把 LL 本身创建成 logical pending。
- 显式 logical BEGIN/RETURN/CANCEL 使用完整逻辑主键，终态先到也不复活；删除跨 PE 无身份清空。
- TC254 guest、causal pair、独立 B 结果重复协调；保存 round 终态收据。
- 失败快照含 logical pending、未确认 round、全部 finish 拒绝项和逐文件 inode/size/offset/fragment；失败路径也保存 stable EOF。

### 2. P-UPGDONE

- `EPBackend.cc`：pending 不再伪装 accepted；EPRNF 原重试路径继续轮询直到真实响应被消费。
- `UBAdapter.hh/.cc`：UpgradeDone 的 exact request 描述持有 polling 所有权；读取后退休；无 live owner 的迟到响应不能复活缓存；校验 route、epoch、地址及 order/session stamp；callback 与 polling 不再同时保留 payload。
- `modules/ubiomodule/ubio_main.cc` 回传 UpgradeDone 的完整 order stamp，因此重建 UBIO。
- adapter/backend 共用 exit-responsibility 汇总；`Sequencer.hh/.cc/.py` 导出给 Python；`test_e2e.py` 在 TERMINATE 之前只泵真实未闭责任，固定 120 秒期限。
- 最终审计确认 TC250/251/252 两节点 `pending_requests=0`。

### 3. P-FENCE

- `protocol/OuterOrder.hh` 将历史访问审计与活 entries 分离，历史不占 demand/child live credit，不进入 pending；随 generation 释放。
- `EPBackend.hh/.cc` 冻结 cut/measurement/round/stage/initiator；父项 sealed 后输出完整历史前驱引用及真实 targets/elided，后续 pre-cut child 可参与目标展开。
- 新测量元数据通道只打标，不 drain、不切换 CPU；预检、setup、scope 分开。`se_workload.cc` 接通 operation 7；TC264 ELF 已重新交叉编译。
- requester-local 共享观测页记录各 PE 的真实在途数和返回事件计数，只作诊断，不参与 admission/completion 条件。
- TC264 增加真实冷读观测窗口及独立远端流量，避免 hot-L1 间隙被当作“有独立 pending”的证据；不放宽 scope 非零断言。
- `memory_order_verify.py` 继续严格校验历史 cut 等式、child 终态、targets/elided、测量身份、六条实际预检、scope 与 post-cut 独立性。
- 最终独立审计：**1080 个测量 fence / 1080 个 scope snapshot**，所有 `unrelatedProgress>0`、`unrelatedPending>0`、`collectiveParticipants=1`、`postCutWaited=0`；另保留 1152 个 precheck 和 1152 个 setup fence。

### 4. P-BUDGET

- `scripts/run_phase1_wrapup_matrix.py`：TC246 按 rounds × 17 个 logical op × entry 对应 primitive 次数估算；2n1s token 在启动前冻结 600 秒，不回填旧活动。
- `tests/e2e/run_multi.sh` 输出单调时钟 stage receipts；result 保存 startup/simulation/guest_done/endpoints_closed/checker_begin/checker_end 分段时间及首次协议错误。
- 24 项 TC246 全部完成原 100 轮和 checker；最慢 439.051 秒。

### 测试与活动工具

- 更新 `tests/e2e/test_protocol_watchdog.py`、`tests/e2e/test_phase1_wrapup_matrix.py`。
- 新增 `scripts/run_remaining_retest.py`（195 项统一加权池、新输出目录、冻结身份和最终哈希检查）。
- 新增 `scripts/replay_remaining_watchdog.py`（只读重放、独立 replay_verdict）。
- Docker 单测：watchdog 38、矩阵 22、memory-order 37、pristine-O3 4，全部 PASS；OuterOrder C++ 参考测试 PASS。
- 六份旧 TC254 日志：guest-first/protocol-first 共 12 次重放全部 PASS；反序/5 秒分片重放与删除真实 RETURN/endpoint 的 24 次实验全部符合预期。实验时间是离线重放参数，不冒充真实在线 120 秒等待。

## 证据保留

旧 `patch-combo-20261029/results/results.json` 未修改；最终读取仍为 C1234 **146 PASS / 42 FAIL / 4 TIMEOUT**，文件 SHA256 为 `be8ace551bad0af9fc415a96c96d961a332a514dab848d02be273ea6ab62862f`。

本轮前置 smoke 中两次 TC264 FAIL、一次 Docker root-squash 启动失败、一次 smoke 中新增重放脚本触发 source-changed 检查，均保留原始日志；它们不混入随后新目录中的正式 195 项。

未执行 git commit、amend、push。正式复测无剩余失败。
