# M1 R2 矩阵调度器

## 命令行

全部执行限 Docker `ubcc-dev:ubuntu20.04`。脚本在宿主直接执行时拒绝启动。

```text
python3 scripts/run_se_atomic_matrix.py
  [--jobs N] [--arms ubcc,ha-vi|vanilla|optimized]
  [--topos 1n1s,2n1s,8n1s,2n2s] [--tcs 241..255|241,242]
  [--entries lse,llsc] [--seeds 101,211] [--rounds R]
  [--shard i/N] [--timeout SECONDS]
  [--gem5-bin PATH] [--expected-gem5-sha256 HASH] [--artifacts DIR]
  [--output NEW_DIR] [--run-prefix NAME] [--dry-run]
```

- `ubcc` 展开为 Vanilla 与 Optimized 两臂，`ha-vi` 是第三臂。允许单选 `vanilla` / `optimized`。Vanilla=naive、batch-RS/silent-upgrade/direct-fwd=0；Optimized=spill/H64、batch-RS/silent-upgrade=1、direct-fwd=0。外部 Home 和 gem5 均显式接收配置。
- 默认严格展开 `m1_execution_plan.md` §3.2：A/B/C/D/E/F/G/H 各 42/48/18/12/12/24/6/6，共 **168 项/seed**。`--topos`、`--tcs` 是对该清单的过滤，不创造无语义的组合。TC254 未定义，不计 PASS；TC247/255 只调度八节点。
- 默认轮数保留计划：A/B/C/F/G=1000、D/E=100、H=100000。显式 `--rounds R` 或 `EP_SE_TEST_ROUNDS=R` 统一覆盖所有项。相同组内三臂、两入口采用相同轮数、种子和 workload ELF；不会重新编译 workload。回归 workload 已改为运行期轮数参数。
- 每项只有一个 `bash tests/e2e/run_multi.sh --<topo> <tc>` 子进程，`--jobs` 是同时运行的项数，不是 guest/host 线程数。
- 每项唯一 `E2E_RUN_ID`、`LOG_BASE`、`E2E_IPC_DIR`、session；IPC 为短的随机 `/dev/shm/m1ipc-*` 路径，避免 Docker 可写层容量和 UNIX socket 108 字节上限；`E2E_MATRIX_IPC_ROOT` 可覆盖根目录。关闭 gem5 TCP debugger listener，不抢固定端口。
- `--shard i/N` 为 **1-based**，按过滤后稳定 item index 取模分片；所有机器必须使用相同过滤、种子、轮数、入口参数。随机 run ID 不参与分片。
- `--timeout` 包含启动、仿真、校验与退出。超时 TERM/KILL 该项独立进程组，不使用全局 pkill；其他项继续。
- `GEM5_BIN` 全程固定；起止校验 gem5/ubio/networksim 哈希，逐项记录 workload 哈希。`--expected-gem5-sha256` 拒绝远端不同构建。
- 输出 `manifest.json`、`build.json`、持续更新的 `results.json`/`results.csv`、`summary.json`（PASS/FAIL 数量与 failing_set）；每项另有 `matrix_item.json`、`result.json`、runner/原始日志。退出码 0=全部 PASS；1=至少一项 FAIL；2=参数/产物错误。PASS 同时要求严格 verifier 哨兵、runner 退出0及 child/PeerExit 检查。

## 示例

只展开，不执行：

```bash
docker run --rm --tmpfs /tmp:rw,size=512m --shm-size=512m \
  -v /mnt/data2/cgc/cc-ep:/workspace -w /workspace \
  ubcc-dev:ubuntu20.04 python3 scripts/run_se_atomic_matrix.py \
  --dry-run --output logs/r2-plan
```

八项极小矩阵：UBCC 两臂 × 两入口 × 两个 TC；每项16轮：

```bash
docker run --rm --tmpfs /tmp:rw,size=512m --shm-size=512m \
  -v /mnt/data2/cgc/cc-ep:/workspace -w /workspace \
  ubcc-dev:ubuntu20.04 python3 scripts/run_se_atomic_matrix.py \
  --jobs 4 --topos 2n1s --tcs 241,242 --arms ubcc --rounds 16 \
  --timeout 300 --gem5-bin /workspace/build/ARM/gem5.opt \
  --output logs/m1-r2-scheduler-smoke
```

单机完整短矩阵（按最重8节点项限制并行，至少24GiB/run外加余量）：

```bash
docker run --rm --tmpfs /tmp:rw,size=512m --shm-size=512m \
  -v /mnt/data2/cgc/cc-ep:/workspace -w /workspace \
  ubcc-dev:ubuntu20.04 python3 scripts/run_se_atomic_matrix.py \
  --jobs 1 --timeout 14400 --output logs/r2-full
```

**400线程远端分片示例**：4台各100逻辑CPU、每台至少150GiB可用RAM，逐机 `--jobs 5`，最重时每台5×17=85主计算线程，四台共340，余60给辅助线程、checker和I/O。先分发同一产物包，不在远端重新构建。以下在宿主只做 SSH/Docker 编排，所有执行仍在 Docker：

```bash
# M1_SHA 必须取唯一构建的 gem5 SHA256；四机 /srv/cc-ep 挂载同一源码/产物快照。
M1_SHA=413fe1882fc3039f159dec58124776d0c6023618fed6211c4ae1ddec2271cbf9
hosts=(worker1 worker2 worker3 worker4)
for i in 1 2 3 4; do
  ssh "${hosts[$((i-1))]}" "docker run --rm \
    --cpus 100 --tmpfs /tmp:rw,size=512m --shm-size=512m \
    -v /srv/cc-ep:/workspace -w /workspace ubcc-dev:ubuntu20.04 \
    python3 scripts/run_se_atomic_matrix.py --jobs 5 --shard $i/4 \
    --arms ubcc,ha-vi --seeds 101 --timeout 14400 \
    --gem5-bin /workspace/build/ARM/gem5.opt --expected-gem5-sha256 $M1_SHA \
    --output logs/r2-remote-shard-$i" &
done
wait
```

不要把 `--jobs 400` 当400线程：一个8n1s run有8 gem5+8 UBIO+1 networksim。调度器不替用户做CPU/RAM装箱，`--jobs` 必须按机器容量设置。

## 本次覆盖补强

| TC | 新的真实激励与判据 |
|---|---|
|244|LL→A/B/A→SC失败、plain CAS允许ABA、tagged CAS拒绝旧代、无干扰SC成功对照；核验revoke与tagged Ack，拒绝SC全失败假通过|
|245|旋转dirty普通writer→atomic recall检查最新值；真实读共享fanout→atomic invalidate；按generation融合普通write、ADD与exchange数值，并要求OWNER_RECALL/INV_ACK|
|246|96场景轮转四类真实准备、4/8B全部自然对齐offset；逐字核验64B guards；Home输出实际初态；HA exact/overflow地址交替；8种非法wire经真实transport到Home并核验status、零commit|
|247|真实8节点、旋转Home/owner/requester，CAS/ADD/exchange各自竞争和最终值；分别检查赢家/ticket/token链；支持真实T=4参与者|
|248|真实wire窗口外Busy、正常提交、同K改operand ProtocolError、相同K逐字节REPLAY、退休后Stale、释放后DRAIN；丢AtomicResp/重复AtomicReq；publication admission拒绝后保留已求值缓冲重试，checker仍强制一次EVALUATE/COMMIT|

UBCC新增token-only revoke重发与tagged Ack屏障，普通read/upgrade和atomic均等待；HA新增对应token Ack等待与重发。CPU事件补offset/size/token/epoch，重放检查扩展到new/predecessor。

实际构建、测试结果及尚未闭合项见 `m1_r2_results.md`。本页的实现清单不是全矩阵PASS声明。
