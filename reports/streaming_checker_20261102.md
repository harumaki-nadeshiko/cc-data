# 流式闭合证据 checker 实现与实测

所有编译、单测、证据校验均在 Docker `ubcc-dev:ubuntu20.04` 内执行；没有 Git
commit/push。原残留 PID 678366/679026/708004/708005 已精确停止，容器
`csr-checker-serial-tc264-v2-20261102` 已退出并复核。调优过程停止进程同样只用
精确 PID / docker kill，没有 `pkill -f`。

## 实现

`tools/streaming_order_checker.cc` 是 libzstd streaming + SHA256 + 增量 fence
检查器，`scripts/check_streaming_order.py` 复用原 Python 配置/角色/轮次/值/
单 O3/注入 arming/最终端点验证。`verify.py --full-history` 保留原校验路径。

输入 128 KiB 块，物理记录不超过原来的 4 MiB 限制。每个归档只读一遍，全部
解码字节核对 SHA256/长度；不落盘解码文本。RAM 为有界 access/child cache、
未完成 fence、producer heads、prefix 摘要。真实磁盘保存精确身份/重复检测、
累计前缀和 round 唯一性；fence 完成释放缓存/描述符。后续累计 snapshot 用
精确字节前缀比较；乱序则回退当前 fence 的磁盘集合，不改无序集合合同。

无全局 DAG。REGISTER→terminal、BEGIN→SNAPSHOT→RETURN、terminal→RETURN
逐条检查原时间不等式；全局时间边只向前，access/cut 是无时间源，故这些
方向检查覆盖旧图的循环判定。相等时间桶不引入任意总序。配置和最终端点
仍使用原实现。文件本身逆序需外排时当前明确返回 `ERROR(tooling)`，不会
误报 DUT FAIL/PASS；该输入条件不是当前五项的阻塞。

## 测试

* 26 组 golden/破坏性 full/native 比较全部一致。
* 12 组 chunk golden/乱序/重复/缺失/count/descriptor 比较全部一致。
* 公共前端 metadata/最终端点正负例一致；截断 zstd 为 ERROR(tooling)。
* 1,337,614,492 decoded bytes，独立 child 显式 `--max-rss-mib 96`：
  VmHWM 69,532 KiB，0.907 秒，PASS。
* 450,051 authoritative records、150,000 access，显式 96 MiB：
  VmHWM 25,344 KiB，150,044 次 spill，5.193 秒，PASS。
* 最终四套相关测试共 74 项通过，34.984 秒；远端 streaming suite
  9 项通过，11.935 秒。包括 1000 个未闭合 fence 的落盘测试和公共 CLI
  streaming/full-history 正例等价。
* 真实 TC260 旧 full checker 已有独立 PASS 收据：356.071 秒、366.473 MiB；
  新 streaming 同一份证据 PASS，88.990 秒、22.609 MiB。

## 五项最终测量

包含全部 zstd 解码、SHA256、严格 fence 检查和 Python 原 metadata/exit
检查；不是提前拒绝的前缀计时。每个进程显式 `--max-rss-mib 768`。
峰值取 child `/proc/PID/status` VmHWM 与 runtime 高水位的较大值。

| item | checker_time_s | peak_RSS_MiB | verdict | data_complete/correct |
|---|---:|---:|---|---|
| p1-aa51246078e0f94c4017-b7e9ac93cb | 88.990 | 22.609 | PASS | 完整/正确 |
| p1-fd39f72cfc2f111eceac-ba99337e9c | 518.429 | 35.301 | PASS | 完整/正确 |
| p1-2d0e52d19343cb3b6d22-9bfdeb9c2a | 513.441 | 22.750 | PASS | 完整/正确 |
| p1-f1d8920aa0162c88031c-d4230f2f7d | 517.639 | 21.906 | PASS | 完整/正确 |
| p1-1545de46c8918039df5a-5f6948d919 | 529.223 | 21.879 | PASS | 完整/正确 |

归档数分别 15/48/16/12/12；全部帧完整且 SHA256/长度匹配，无截断。
TC264 decoded 总量分别 74.617/75.100/74.826/77.368 GB，实际累计成员
1,860,897,249 / 1,867,543,551 / 1,861,286,901 / 1,920,895,150。
TC264 吞吐 137.262–139.492 MiB/s，8.56–8.82 分钟，达到单项个位数分钟；
所有 RSS 远低于 1 GiB。TC260 1.48 分钟。

初版即使内存有界，TC264 仍耗 695–718 秒；热点为 18–19 亿次累计成员
引用的逐项 token/map/SQL 工作。最终将常见有序 continuation 改为描述符
验证加精确块比较，减少约 26% 时间。剩余热点为 70+ GiB 解码/SHA256、
约 2,600 万条 chunk 描述符验证和读取精确前缀；没有省略成员/child 校验。

最终版本另将未选中 child 的最后 REGISTER/terminal 方向位在 spill 时维护，
EOF 只查询该位，不再反序列化全部 child state；重复/晚到端点仍保持完整身份
检查。超过 32 个并发 fence 的描述符/游标位置刷真实磁盘，不能因恶意未闭合
fence 数量线性增长 RSS。

远端最终结果目录：
`/mnt/data-xfs/cgc/cc-ep-remote/remaining-design-smoke-20261101/logs/streaming-checker-v5-20261102/`

每项含 `command.json`、`implementation.json`、`native.json`、`stats.json`、
`verify.log`、`result.json`；根目录 `results.json` 为五项汇总，`tests.log`
为 74 项自验。实测 source SHA256：
`eede5ebdb52316132e51265dc52231843f78c7c6d5381c550ac1c5cecc387bfe`；
binary SHA256：`4d190123bd6691b9ed96e799c080ecd41743e7a36c03f33211a6d3398f67fd0c`。
调优证据在相邻 `streaming-checker-v3-*`
目录；原始归档及旧 verdict 不修改。
