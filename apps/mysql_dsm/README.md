# P5 MySQL / DSM 最小功能闭环

**O3两节点完整恢复更新**：`o3full1r` 已完成真实 split CHI/EP/UBIO/UBCC 的
O3/48 SQL/XA恢复，`mysql_architecture_passed=true`，独立oracle及协议责任清零通过。
prepare `o3full1` 的guest事务、关库、协议终态已完成，但旧launcher退出竞态杀掉node1
宿主退出尾声，**原始FAIL保留**；恢复使用绑定datadir/日志SHA的独立prepare准入收据。
因此功能闭环已通过，原prepare的clean-host-exit严格门禁仍不是PASS。
完整数据和边界见CHI报告第10节；证据 `evidence/o3full1/`。

**L2修复更新**：私有snoop hazard的SnpResp_I曾被无条件转投冻结demand，已在P5独立CHI树修复（`l2-hazard-dispatch.patch`，未改transition）；两节点probe通过，完整MySQL CHI门因墙钟未完成。

**Evidence默认摘要更新**：P5独立EP构建默认不展开access/targets；
`run_chi.py --evidence full|failed|retry|debug` 显式开启诊断。默认/全量/retry双节点PoC均PASS。
完整CHI MySQL摘要模式已进入InnoDB并执行fsync，但遇到私有L2
`BUSY_INTR + SnpResp_I` invalid transition；尚未SQL ready，不能计架构PASS。
详见CHI报告第7节；本机cpuset保持0–11。

**真实分布式CHI更新**：已实现每节点独立gem5/CHI/EP、UBIO/networksim、P3设备和本地
MySQL服务部署；两节点UBCC传输PoC通过，真实mysqld `--version`通过。
完整MySQL启动在有界试跑内尚未ready，SQL/XA架构验收未通过，未启动8节点。
架构盘点见 [`ARCHITECTURE.md`](ARCHITECTURE.md)，结果与阻塞见
[`phase5_mysql_dsm_chi_20261109.md`](../../reports/phase5_mysql_dsm_chi_20261109.md)。

**SE 更新（2026-11-09，loader修复后）**：单/双节点真实 ARM MySQL + P5 已在同一 gem5 Atomic System
完成 SQL/XA/跨启动恢复，PASS。两节点原 VA `0x1138` fault 的根因是 SE 页回收清零使用了错误进程；
最小修复只应用在独立 P5 gem5 树，不改变 P1/P2/P3 构建。
完整命令、线程/设备统计和边界见
[`phase5_mysql_dsm_se_20261109.md`](../../reports/phase5_mysql_dsm_se_20261109.md)。
SE 构建：先执行 `docker exec p5-se-20261109 python3 apps/mysql_dsm/build_se_fixed.py`，
再执行 `docker exec p5-se-20261109 python3 apps/mysql_dsm/build_arm.py`；
执行：`docker exec p5-se-20261109 python3 apps/mysql_dsm/run_se.py --out build/mysql_dsm/se-new --observe`。
该后端实际执行 P2 ARM LL/SC/ring，使用预映射 classic Atomic 内存，尚不包含 CHI/UBCC 设备。
双节点：`docker exec -d p5-se-20261109 python3 apps/mysql_dsm/run_se.py --out build/mysql_dsm/se-2n-new --nodes 2 --contexts 96 --timeout 3000 --observe`。
配置为每节点4GiB总内存配额；双节点共8GiB，保留两个128MiB DSM plane。

**2026-11-08：本机 Docker 1/2 节点功能、8 节点小数据冒烟 PASS。**
使用现有、未修改的 ARM MySQL **8.0.46** rootfs；mysqld 由 QEMU-user 执行，
原生 C++ shard agent/coordinator 通过 **P2 `dsm::mpsc_ring`** 交换请求/结果。
以下原生结果属于功能证据；后续 SE/P3 设备时间进展见上方更新，UBCC 多节点时序仍未接入。
报告：[`../../reports/phase5_mysql_dsm_20261108.md`](../../reports/phase5_mysql_dsm_20261108.md)。

## 数据路径与模块

```text
每节点 open-loop arrivals -> 两个 coordinator lanes
  -> DSM request ring + offset-pointer mailbox
  -> 目标节点两个 shard-agent workers -> 本地 UNIX MySQL 协议 -> 本地 InnoDB
  <- DSM response ring + mailbox <- 实际 SQL 结果
```

每节点一个 mysqld 进程、一个双 worker agent 进程、一个双 lane coordinator/driver 进程。
每个 mysqld 有独立 datadir / buffer pool / socket；DSM 内只有队列和请求/结果元数据。
MariaDB Connector/C (`libmariadb-dev`) 仅作为协议客户端，服务端确为 MySQL 8.0.46。

| 文件 | 内容 |
|---|---|
| `schema.sql` | 本地 InnoDB accounts、原子 commit receipts、持久 abort tombstones |
| `main.cc` | `load`、shard agent、XA coordinator、open-loop driver、恢复入口 |
| `transport.hh` | 原生 mmap plane、P2 ring、DSM ptr、单在途 mailbox、release/acquire 发布 |
| `sql.hh` | 同步 SQL connector、真实结果/错误提取 |
| `journal.hh` | BEGIN/决定/完成的 fsync 日志、校验和、恢复扫描、单 owner 锁 |
| `run_local.py` | 独立 datadir 启动、1/2/8 节点功能场景、恢复切点 |
| `verify.py` | 独立逐行值/版本、返回读值、receipt、tombstone、XA、并发 oracle |
| `journal_test.cc`, `test_verifier.py` | 日志边界和 oracle 负向测试 |
| `collect_evidence.py` | 小证据归档、源码和结果 SHA256 |

## 固定事务口径

* 每个新逻辑事务 **8 条数据 SQL：4 次 `SELECT balance ... FOR UPDATE` + 4 次 `UPDATE`**。
* 1 节点：一个 fragment，4 对 SELECT/UPDATE。2/8 节点：origin 和 `(origin+1)%N`
  两个 participant，各 2 对；全体节点都有本地主动事务，并且为相邻 origin 服务。
* 每对账户交替 `balance += 1` / `balance -= 1`，写入同时 `version += 1`；
  每节点余额守恒。每 lane 使用不相交 key range，当前是低冲突弱扩展功能数据集。
* loader 每节点建立 `N*2*4` 行，初值 1000/0；当前路由决定实际访问哪一分片的行。
* XA 控制语句、去重/恢复查询、receipt INSERT、abort tombstone INSERT 属于**额外元数据 SQL**，
  不含在 8 条数据 SQL 内；其实际执行成本保留。它不是“总共仅 8 条 MySQL 命令”。
* 每第五个正常事务 prepare 后显式 abort。正常用例和恢复 fixture 都检查完整 8 条数据 SQL。
  发生 SQL 错误的失败 attempt 可能不足 8 条，运行会失败而非计为通过。
* 当前 1 节点也走 XA，以共用恢复验证；计划里的单片本地事务优化尚待接入。

## XA 与恢复合同

`BEGIN fsync → START / data SQL / receipt INSERT / END / PREPARE → C/A fsync →
DSM COMMIT/ROLLBACK → 全 participant ACK → F fsync → completion`。

XID = `p5_<epoch>_<origin>_<lane>_<logical_tx>`，小于 MySQL 64 字节上限。
`receipts` 和数据写入处于同一个 XA branch；已完成 COMMIT 的重发必须发现该 receipt，
不能把 `XAER_NOTA` 直接当成功。ROLLBACK 在解锁 prepared branch 前持久写 abort tombstone，
拒绝迟到 PREPARE。重复 prepare 返回专用状态，不再执行数据 SQL。

`decisionN-L.log` 使用每 lane 独占 `flock`、append/fsync、FNV-1a 校验；
新文件目录 fsync。恢复只截断未换行的 torn suffix，完整坏记录或矛盾状态拒绝。
存在 BEGIN、没有决定时采用 presumed abort；有持久 C 时只能继续 commit。
不从“缺少 prepared XID”推导 commit 成功。

功能 fixture：

1. 全部 PREPARED、无决定：关闭 agents，正常重启全部 mysqld，核对 XA 仍在；新 coordinator abort。
2. C 已 fsync、尚未向 participant 提交：新 coordinator commit。
3. C 已 fsync、仅首个 participant commit：恢复重发到全部 participant；receipt 证明已提交分支。
4. A 已 fsync、尚未 rollback：恢复 rollback。

每次重新启动 agent 建立新 SQL 连接；恢复执行两遍。另重发 aborted XID 的 prepare，确认拒绝。
这是**静止切点恢复和正常 MySQL 重启**，不是任意时刻断电/kill 的 crash-tolerance 证明。
未知 XID 最终由全量 `XA RECOVER` gate 拒绝通过，不擅自清理。

### DSM 生命周期 / 超时边界

每 plane 128MiB 稀疏 mmap；请求 ring 与响应 ring 各两个、容量64，复用 P2 原语。
每 `(origin,lane,target)` 一个 mailbox，只在收到匹配 ACK 后复用；共享中无进程裸指针。
两条 lane 均实际执行 SELECT/UPDATE；验证器要求 coordinator 区间和本地 SQL fragment 区间都重叠。
请求/回复序号分别由各 ring 的 P2 watermark 管理；只允许一个活 owner。
重连/恢复必须在请求与响应已排空的 quiescent boundary；P2 ring 不是持久队列。

90s transport 超时使该 transport 实例不可再复用 mailbox；退出并保留决定日志。
任意时刻进程死亡可能遗留队列/锁，不能直接启动新 producer 接管；需先停止所有旧 owner，
排查/重建 transport epoch、再恢复持久事务。自动热接管、完整 epoch fencing、attempt 重试尚未实现。
当前 fixture 是同一逻辑事务的 prepare/decision 重传，不是全自动业务 retry。

## Open-loop / 时钟

每节点一个独立 arrival scheduler，按 `start + i*interval_us` 投递，不等待事务完成；
每 lane 私有队列最多64项，超限记录 admission reject。`arrivalsN.tsv` 保留 scheduled、
实际投递时间与 accept；`transactionsN-L.tsv` 保留 scheduled/start/end。
本验收要求全部正常 arrivals 完成，reject 会导致 oracle 失败；不是饱和负载容量测试。
agent/coordinator 日志含 ring busy/full 计数；当前单在途、低规模负载不覆盖 ring full 压力。

`now_ns()` 与 `driver()` 的 `sleep_until` 是统一模拟时间的替换入口；当前是 Docker 的
host monotonic。P3 既有 MySQL client/server 独立 gem5 时钟见
`scripts/phase3_mysql_chain.py:28-31`，不可跨实例相减作模拟延迟。
正式接入需要共享 tick/arrival 调度以及消息 `send_tick/ready_tick/complete_tick`；现在未作 QPS 判定。

## Docker 复现

使用标准镜像，依赖仅安装在临时容器中。首次环境的代理指向容器 localhost 不可用，
下面命令显式直连 apt；宿主项目目录按实际路径调整。所有 build/test/emulation 都在 Docker 内。

```sh
docker run -d --name p5-mysql-dsm-20261108 \
  -v /mnt/data2/cgc/cc-ep:/work -w /work ubcc-dev:ubuntu20.04 sleep infinity
docker exec -u 0 p5-mysql-dsm-20261108 bash -lc \
  'unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY ALL_PROXY all_proxy; apt-get -o Acquire::http::Proxy=DIRECT -o Acquire::https::Proxy=DIRECT update && DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::http::Proxy=DIRECT -o Acquire::https::Proxy=DIRECT install -y qemu-user-static libmariadb-dev'
docker exec p5-mysql-dsm-20261108 make -C apps/mysql_dsm test
docker exec p5-mysql-dsm-20261108 python3 apps/mysql_dsm/run_local.py \
  --nodes 1 --out build/mysql_dsm/1n-final
docker exec p5-mysql-dsm-20261108 python3 apps/mysql_dsm/run_local.py \
  --nodes 2 --out build/mysql_dsm/2n-final
docker exec p5-mysql-dsm-20261108 python3 apps/mysql_dsm/run_local.py \
  --nodes 8 --transactions-per-lane 8 --out build/mysql_dsm/8n-final
docker exec p5-mysql-dsm-20261108 python3 apps/mysql_dsm/test_verifier.py build/mysql_dsm/2n-final
docker exec p5-mysql-dsm-20261108 python3 apps/mysql_dsm/collect_evidence.py
```

输出目录必须是新目录；复跑请替换 `--out`，避免覆盖证据。UNIX socket 完整路径须短于104字节。
`result.json` 含 PASS/错误和 SHA；`commands.json` 含全部子命令、SQL 和结果。
原始数据在 `build/mysql_dsm/*-final/`；小证据在 `evidence/20261108/`。
异常时 launcher 先 `ps -eo pid,args`，仅 kill 自己记录的准确 PID，wait 后再枚举。

## gem5 / Phase3 下一步接口

1. `Transport` 构造器增加 SE adapter，用 P2 `platform::se_segment` 的映射代替 mmap 文件；
   固定队列/消息 ABI 可复用。当前尚未实现该 adapter，不将原生结果列为 UBCC 验收。
2. 新建 P5 guest 配置，组合 `configs/dsm_smoke.py` 的 CHI/EP DSM 地址和
   `configs/phase3/transparent_se.py` 的 rootfs、syscall manifest、P3 persistent-device 设置；
   分配 mysqld/agent/coordinator 上下文，而非直接套用单 executable smoke 配置。
3. 提供 ARM Connector/C 头文件和库。目前 rootfs 不含 libmysqlclient，容器只有 amd64
   libmariadb；交叉构建固定 `-march=armv8-a -mno-outline-atomics`，补动态依赖闭包。
4. `Sql::query` / 本地 socket 复用 P3 网络/syscall 路径；`Journal::append` 的 fsync 和
   mysqld datadir 接入 P3 持久设备。当前 QEMU 功能测试使用 Docker 本地 fsync，未经历 P3 设备模型。
5. 扩展 shard mix、热 key、attempt retry、单片优化、seed/trace 和资源 manifest；
   正式 O3 ROI 依赖 P4 baseline 排期，本次没有启动。
