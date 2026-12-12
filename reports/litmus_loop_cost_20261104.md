# Litmus loop 本地成本实验（部分完成，非完整 NDEBUG 验收）

## 范围与环境

- 只修改 `tests/e2e/workloads/e2e_memory_order_common.h` 的第三次逐轮屏障；未修改协议、verifier、远端目录。无 commit/push。
- Docker `ubcc-dev:ubuntu20.04`，本地 `/mnt/data2/cgc/cc-ep` 挂载 `/work`，20 CPU cap。
- 每组并发 TC256/257；2n1s，optimized arm，dmb-osh，split-ISH，seed=101，10000 rounds。admission 权重通过 pilot 模块覆盖为 9.9，总计 19.8。
- scratch 在各自 `logs/litmus-cost-{before,after}-20261104/scratch`，真实磁盘 `/dev/nvme0n1`，非 tmpfs。
- **本地 gem5 仍带断言**。TC256 两次均命中 `src/cpu/o3/dyn_inst.cc:85: Assertion cpu->instcount <= 1500 failed`。未修改/重建 gem5，因而未完成用户要求的 TC256 NDEBUG 10k 对照。

## 确定的每轮路径

`tests/e2e/workloads/e2e_memory_order_common.h`：

- 103–107：每次 obarrier 执行 `dsb sy` 和 syscall 436 (`SYS_SYNC_WAIT`)。
- 213–224：计算 home/socket/owner/16-slot offset；owner 清零 x/y，node0/thread0 清零四条结果 cache line；start 屏障。
- 226–241：实际角色指令对及结果写回。TC256 两 store/两 load；TC257 两个 store/load 对；变体指令没有改变。
- 242–260：collect 屏障；collector 读取四条结果 line；每轮 ORDER-ADDRESS；每 64 轮输出每轮 LITMUS-RESULT 和 LITMUS_ITERATION_DONE。尾部不足 64 同样完整输出。
- 原 261：第三次 obarrier，只为隔离输出与下一轮指令对。
- 118–122 的 oround **不在** TC256/257 路径内；不能把 ORDER_ROUND_DONE 的成本算进这两项。
- 657–680（修改前）：循环外还有启动/结束 rendezvous，不是每轮 ROI handshake。

`tests/e2e/test_e2e.py:4409–4414,4535–4538`：一次 `m5.simulate()` 持续运行，只有 order-control exit 才进入生命周期控制处理；TC256/257 不调用 ocontrol。没有逐轮 Python ROI/control 往返。

`gem5/src/sim/sync_wait.cc:89,129–143,180–197`：收集本地线程，到齐后每 plane 发送一次 BarrierReached，挂起上下文，由分布式 release 激活并递增 generation。这不是单纯空指令屏障。

## 优化及安全性

修改位置：公共头文件 261–270，用注释取代第三次 obarrier。

1. collect 保证所有角色已完成当前窗口和结果写回。
2. r 只有 collector 清零；collector 先复制当前结果、完成证据输出，才进入下一轮清零。
3. 其他角色在下一轮 start 处等待 collector，不能提前写下一轮结果。因此不需要双缓冲。
4. 其他 worker 可以提前清零下一轮 x/y；相邻轮使用不同 offset，且当前窗口已经在 collect 处完成。
5. 下一轮 start 释放发生于当前输出结束之后，仍没有输出 syscall 插入任何指令对。
6. 保留每轮 start/collect 的 DSB、原始角色与指令顺序、所有逐轮值/地址/完成证据及严格 verifier。

每 worker 的逐轮屏障从 3 降至 2；**不是**将相同地址上的多个 litmus 轮次无屏障拼接。后者可能让一轮读到另一轮 store，不能直接采用。

## 实测

原始记录：`logs/litmus-cost-before-20261104/{results.csv,results.json,summary.json,pilot-identity.json}` 和对应 `after` 目录。FAIL 日志无损 zstd 保留，PASS 按原 runner 策略保留 summary/verdict；身份 receipt 记录实际 workload/binary hashes。

| TC | 版本 | 严格结果 | 输出轮数 | simulation s | simulation s/完成轮 | elapsed s | checker s | retention 前 bytes | retention 后日志 bytes |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|
|256|before|FAIL/断言|1408|218.414|不作为完整 10k 速率|308.342|未执行|16,473,356|9,377,719|
|256|after|FAIL/断言|1408|214.340|不作为完整 10k 速率|304.249|未执行|15,369,714|8,248,900|
|257|before|PASS|10000|1483.435|0.148343|1616.456|38.565|98,227,416|0|
|257|after|PASS|10000|1368.698|0.136870|1496.546|35.574|89,911,082|0|

retention 后 0 指 runner 统计的日志，仍保留 verdict/summary 等元数据。

- 两个 campaign 总 wall：1617.662 s → 1497.661 s。
- 监测到的 output 高水位（含 checker 临时文件等）：2,154,965,658 B → 2,149,553,882 B，约 2.15 GB；非每 run raw 日志大小。
- 文件系统使用净增：12,820,480 B → 10,653,696 B；共享文件系统净增可能受其他任务影响，不等同于隔离的磁盘峰值。
- TC257 simulation 节省 114.736 s / 10000 = **11.474 ms/iter**；耗时下降 **7.735%**，speedup **1.08383×**。端到端 speedup **1.08013×**。
- TC257 raw 日志少 8,316,334 B，约 8.47%。删除的屏障也删除了对应真实 fence 的自然协议日志，但没有过滤任何仍执行事件的证据。
- 本地速率明显快于给定的远端 0.284/0.308 s/iter，不可将不同机器的绝对数值当作优化收益。

## 可归因结论与限制

这是删除冗余同步的 A/B 消融测量，不是 syscall/memory/logging 的独立时间 profiler。能够确认删除这一次 DSB+跨节点 rendezvous 及其自然证据降低了约 11.47 ms/iter；无法将这部分进一步拆成 DSB、IPC、CPU suspend/activate 和日志成本。

纯 barrier 主导模型预期 3→2 会接近 1.5×，实际只有 1.084×。因此“第三次 barrier 是主要瓶颈”没有实测支持。若假设三次 barrier 等成本（此假设不严格成立），三者总计仅约 34.42 ms，基线剩余约 113.92 ms；**这不是测得的内存操作成本或物理下界**。初始化/结果区 coherence 流量、真实窗口、必要屏障和完整证据仍共同占据剩余成本。

没有完成阶段级独立 profiling；没有 NDEBUG TC256 10k PASS；没有重复试验/误差区间。TC256 在 1408 条已输出结果后仍可能执行了未 flush 的轮次，故不拿 FAIL elapsed/1408 作为精确迭代速率。

## 1800 × 100k 可行性

- 当前实测 TC257 剩余 simulation **0.136870 s/iter**，线性 100k 为 **13686.98 s = 3.802 h/run**，未计 checker/startup。这是当前实现的观测成本，不是理论最低成本。
- 若把唯一完整 A/B 的 1.08383× 乐观推广到原来的 69–137 天，仍为约 **63.7–126.4 天**；没有变成短周期可行。
- 极乐观地把全部 1800 run 都当作本地 2n1s TC257：180M iterations 约 285.15 单任务天；300 核、9.9 权重、90% packing 的连续近似为 **10.46 天**（只模拟），实际混合 2n2s/8n1s 不可采用这个替代估计。
- 只有 2n1s 一个变体通过完整对照，不能据此更新正式混合拓扑排期或宣称 TC256 已验收。

## 验证和复现

所有编译/运行在 Docker 内；用 `NUM_NODES=2 NUM_SOCKETS=1 WORKLOAD_OUT=build/m1/workloads/tc{256,257}_2n1s.elf bash scripts/compile_workload.sh {256,257}` 重编译修改后 workload。

两组 runner 均使用：

```sh
docker run --rm --cpus=20 -v /mnt/data2/cgc/cc-ep:/work -w /work \
  ubcc-dev:ubuntu20.04 bash -lc 'python3 -c "import sys;sys.path.insert(0,\"scripts\");import run_litmus_pilot as p;p.WEIGHTS[\"2n1s\"]=9.9;p.main()" \
  --output logs/litmus-cost-after-20261104 --tc-group 256-257 \
  --topos 2n1s --arms optimized --rounds 10000 --cores 20 \
  --deadline-sec 7200 --scratch-root logs/litmus-cost-after-20261104/scratch'
```

before 在修改公共头之前执行（输出目录对应 before）。既有目录不能覆盖复用。

Docker 内 `python3 -m unittest discover -s tests/e2e -p test_memory_order_verify.py`：37 tests PASS。真实 TC257 10k before/after 的严格 verifier 均 PASS，clean shutdown，protocol watchdog PASS；不依赖 tick 增长判定完成。

注意既有 pilot 的 `completed_100k` 字段实际表示完成请求 rounds，10k PASS 时也为 true；本报告按 observed_iterations=10000 描述，未宣称完成 100k。
