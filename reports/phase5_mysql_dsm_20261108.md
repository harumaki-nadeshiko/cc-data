# P5 MySQL DSM 接入实现与本机功能验收 — 2026-11-08

后续 **gem5 Atomic SE 单节点已 PASS**；两节点动态加载阻塞及完整证据见
[`phase5_mysql_dsm_se_20261109.md`](phase5_mysql_dsm_se_20261109.md)。下文保留原生阶段的历史范围。

## 结论

**已交付可运行最小闭环；1/2 节点功能和 8 节点冒烟全部 PASS。**
证据后端是 Docker 内原生 DSM 共享映射 + QEMU-user 执行原有 ARM MySQL 8.0.46。
验证了真实 SQL / InnoDB / XA / DSM 队列，没有使用 SQL 的 load/store 重放。
**gem5 P5 联合 SE、P3 设备时序和正式 O3 ROI 尚未执行**，不能据此声称其通过或报告正式 QPS。

新增实现均位于 `apps/mysql_dsm/`，未修改 Phase 1/2、P3 源码/rootfs；未 commit。
工作树原有大量未提交改动，保留原状。

## 1. 实现

* 每节点独立 mysqld、本地 InnoDB datadir、双 worker shard agent、双 lane coordinator/driver。
* 跨节点请求与结果使用 P2 `mpsc_ring<64,16>` 和 DSM offset pointer；
  mailbox 带 epoch、origin、lane、logical tx、request sequence。SQL 协议仅发生在本地 agent→mysqld。
* 确定性功能 mix：每事务4读4写；2/8节点访问 origin 与下一个节点，各2读2写；
  1节点一个分支4读4写。每第五个正常事务主动 abort。
* 8条仅为**数据 SQL**。XA 控制、去重/恢复查询、receipt/tombstone 元数据 SQL 额外执行和计费。
* XA BEGIN/决定/完成日志真实 fsync；commit receipt 和数据同一 XA；abort tombstone 防止迟到 prepare。
* open-loop 每节点按绝对 monotonic deadline 投递，两 lane 并发；保存 arrival、执行、完成时间，
  有界队列64、admission reject 和 ring busy/full 可见。本次低负载全部接收。
* 独立 oracle 检查计划决定、每条返回读值、所有最终 balance/version、余额守恒、
  精确 receipts/tombstones、数据 SQL 数、XA 全清零、全部 DSM 队列排空。
* 并发证据包含每节点双 lane 的事务区间重叠，及 agent 本地 SQL fragment 执行区间重叠。

代码入口、生命周期、运行命令和后续 SE 接入详见 `apps/mysql_dsm/README.md`。

## 2. 环境 / 构建标识

| 项目 | 值 |
|---|---|
| 标准 Docker image | `ubcc-dev:ubuntu20.04` |
| image ID | `sha256:d16aec7a25204218bf21103e6daaf0032db62e37e5fe1c504df66b236ee46ea6` |
| 测试容器 | `p5-mysql-dsm-20261108` |
| MySQL rootfs | `apps/phase3/transparent/mysql-rootfs` |
| mysqld | 未修改 ARM MySQL Community Server 8.0.46 |
| mysqld SHA256 | `63ee9e2f51c1d52331b4ee8217969395f33fe676f17414c3d1ad2e9c49b901f5` |
| 最终 native binary SHA256 | `86b8435440f2f6e70fc1b1efe3939db52b4db0f3fe85db844f675fef682ba26c` |
| 编译 | C++17, `-O2 -g -Wall -Wextra -Werror -pthread`, libmariadb |
| MySQL 持久性 | `innodb_flush_log_at_trx_commit=1`, flush method fsync |
| AIO | `innodb_use_native_aio=0`，由 SELECT settings 验证 |
| 每节点 buffer pool | 32MiB，独立本地内存 |

镜像原先没有 QEMU/connector。第一次 apt 因非 root 权限失败；第二次 root apt 因
`127.0.0.1:19973` 代理不可达失败；使用 `Acquire::*::Proxy=DIRECT` 并清除代理环境后安装成功。
容器安装 `qemu-user-static`、`libmariadb-dev`，未改宿主依赖。
准确包版本见 `apps/mysql_dsm/evidence/20261108/dependencies.log`。

## 3. 最终验收结果

| 拓扑 | 正常事务 | 恢复 fixture | commit / abort | 数据 SQL | 每节点 R/W | 结果 |
|---|---:|---:|---:|---:|---|---|
| 1节点 | 40（2 lane ×20） | 4 | 34 / 10 | 352 | 176 / 176 | PASS |
| 2节点 | 80（2×2×20） | 4 | 66 / 18 | 672 | 各168 / 168 | PASS |
| 8节点 | 128（8×2×8） | 4 | 114 / 18 | 1056 | n0/1各72 /72；其余各64 /64 | PASS |

所有节点 `concurrent_lanes=true`、`concurrent_sql_fragments=true`，最终 `XA RECOVER=[]`。
所有请求/响应队列 head==tail；使用此证据而非单纯时间流逝判定完成。
本原生后端没有 UBCC-STATE 计数，未声称模拟协议责任归零。

### 恢复与去重

* 全 PREPARED / 无决定：正常 shutdown/restart 所有 mysqld，prepared XID 集合前后完全相同；
  新 coordinator 读取 BEGIN、fsync ABORT，全部 rollback。
* 持久 COMMIT / 尚未发送：新 coordinator 完成全部 commit。
* 部分提交：2/8节点的 n0 已 commit、n1 仍 prepared。恢复对 n0 用 receipt 校验，
  对 n1 执行 XA COMMIT，最终原子结果由逐行 oracle 和分支 receipt 精确检查。
* 持久 ABORT / 尚未执行：恢复全部 rollback。
* 每个 fixture 重发 PREPARE，确认不重放数据 SQL；abort 后再次 prepare 返回拒绝状态。
* 每个恢复步骤重建 agent SQL 连接，并两遍执行恢复，第二遍无新决定。

1节点 partial fixture 是“唯一分支已提交、完成日志尚未写”，2/8节点才是真正部分 participant 提交。
这些是静止切点和正常重启测试，不是随机 kill/power-loss campaign。

### 负向测试

`journal_test`：持久决定 reopen、单 owner 排他、torn suffix 截断、完整坏记录拒绝，PASS。
对真实2节点结果变异：错误 balance、缺失 receipt、遗留 prepared XA、缺失 abort tombstone、
错误 SELECT 返回值均被 oracle 拒绝，5项 PASS。

## 4. 复现命令与证据

依赖启动命令见 README；实际最终执行：

```sh
docker exec p5-mysql-dsm-20261108 make -C apps/mysql_dsm test
docker exec p5-mysql-dsm-20261108 python3 apps/mysql_dsm/run_local.py --nodes 1 --out build/mysql_dsm/1n-final
docker exec p5-mysql-dsm-20261108 python3 apps/mysql_dsm/run_local.py --nodes 2 --out build/mysql_dsm/2n-final
docker exec p5-mysql-dsm-20261108 python3 apps/mysql_dsm/run_local.py --nodes 8 --transactions-per-lane 8 --out build/mysql_dsm/8n-final
docker exec p5-mysql-dsm-20261108 python3 apps/mysql_dsm/test_verifier.py build/mysql_dsm/2n-final
docker exec p5-mysql-dsm-20261108 python3 apps/mysql_dsm/collect_evidence.py
```

* `build/mysql_dsm/{1n,2n,8n}-final/`：完整原始运行，包括各节点 datadir、mmap plane。
* `apps/mysql_dsm/evidence/20261108/{1n,2n,8n}-final/result.json`：PASS、SHA、settings、XA 前后集合、oracle结果。
* 同目录 `commands.json`：全部真实启动命令和 SQL/返回值、进程日志定位。
* `decision*-*.log`：fsync 事务账本；`transactions*-*.tsv`：返回读值及完成事件。
* `agent*-*.tsv`：请求序号、状态、data_sql、执行起止；`arrivals*.tsv`：open-loop 到达/接收。
* `n*-server-*.err`：MySQL initial/restart/shutdown 日志。
* `manifest.json`：源码、小证据 SHA256；负向及 journal 日志保存于同一 evidence 根目录。

第一次实现的 `*-first` 运行也通过但只保留在 build/，表格采用加固后的 `*-final`。
加固内容包括超时禁止 mailbox 复用、abort tombstone、单 owner 日志锁、SQL fragment 并发证据。

## 5. 统一时间与 SE/P3 缺口

现状：既有 P3 `scripts/phase3_mysql_chain.py:28-31` 用独立 client/server SE 时钟和 host UNIX
通信，仅功能正确；本次 QEMU/native 共用 host monotonic，仍不是模拟时间。

明确接入点：

| 代码位置 | 下一步 |
|---|---|
| `main.cc::now_ns`, `driver` | 替换为统一 tick provider/arrival 调度，保留 scheduled/start/end 口径 |
| `transport.hh::Transport` | 新 SE adapter：`dsm::platform::se_segment`，使用 CHI/EP DSM 映射 |
| `Request/Response` | 增加版本化 send/ready/complete tick；禁止不同时间域直接相减 |
| `sql.hh::Sql::query` | ARM connector，沿用 P3 本地 socket/syscall 路径 |
| `journal.hh::append`、mysqld datadir | 经 P3 persistent-device 的 write/fsync，而不是当前 Docker fsync |
| 新 P5 SE config/launcher | 组合 P2 CHI DSM 配置与 P3 rootfs/device manifest、多程序上下文 |

确切未就绪依赖：当前 rootfs 未找到 `libmysqlclient`；安装的 `libmariadb-dev` 为 amd64。
`configs/phase3/transparent_se.py` 是 classic-memory 单 executable 配置；
`configs/dsm_smoke.py` 是 CHI DSM smoke 配置，均不是 MySQL+agent+coordinator 的联合配置。
下一步应增加 P5 专用配置和 ARM connector 构建闭包，先跑小规模 SE 功能；无需更改 P1/P2 原语。

## 6. 风险、剩余接口与工作量

以下为工程估算（人日，含调试，不含昂贵模拟排队），不是已经完成的承诺：

| 工作 | 估算 | 主要风险/验收 |
|---|---:|---|
| ARM Connector/C 依赖闭包、交叉构建 | 1–2 | rootfs ABI、认证插件、动态 loader；真实 SQL 连接 |
| SE DSM adapter + MySQL/P3 联合配置 | 3–5 | 多进程地址映射、32+上下文、syscall manifest；1/2节点短功能 |
| 统一时间/arrival/消息 tick 接口 | 2–4（依赖P4） | 独立实例因果推进、host socket 时间泄漏；功能与时间合同分开验收 |
| 单片优化、cross-shard mix、seed/trace、attempt retry | 2–4 | 热 key 死锁、8 SQL 口径、只计一次 commit；oracle 扩展 |
| 1k事务×5 seed、队列满、连接丢失、8节点 SE smoke | 2–3 +运行时间 | 准入/重试/收据闭合、资源预算 |

当前有意保持低冲突、两 participant、两 lane；没有完整热点负载或自动 deadlock retry。
P2 ring 非 crash-safe，恢复必须 quiescent；任意进程死亡后的锁恢复、epoch fencing、
transport 重建与在途请求取消尚需设计。90s timeout 后停止复用 mailbox并保留日志，不声称自动恢复。
commit receipts/abort tombstones/decision log 没有 GC；长稳态需 epoch 水位回收和日志压缩。
单节点当前仍 XA，尚未实现计划里的本地事务优化。正式性能前需冻结这类三臂共同规则。

**排期边界：P4 baseline 仍按 litmus 之后执行，本会话未启动正式 O3 ROI。**
