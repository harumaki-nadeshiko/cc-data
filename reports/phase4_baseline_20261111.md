# P4 三臂应用 baseline（2026-11-11）

## 结论与范围

已新增独立 P4 functional harness；**不是正式 ROI/QPS，也不是 P4 完整验收 PASS**。
使用真实 Tigon YCSB / TwoPLPasha、ARM O3、CHI/EP/UBIO/networksim，
不是 litmus，也没有用组件测试冒充数据库应用。默认 1/2/8 nodes × 1 socket ×
vanilla/optimized/ha-vi，seed 901，每节点一个 worker、成功事务上限 2。

选择 YCSB 是因为现有 Tigon 路径同时支持 1..8 节点，保留真实应用与 DSM 共享控制 ring；
MySQL CHI runner 仅支持 2/8 节点。首轮 cross_ratio=0 对所有节点数、所有 arm 固定，
避免将 cross ratio 本身变成三臂差异；多节点仍有跨节点 DSM 控制流，**不声称覆盖跨片业务事务**。

仅新增 `scripts/phase4_{baseline,prepare,collect}.py`、`scripts/test_phase4_baseline.py`、
`configs/phase4/{application_se.py,arm_manifest.json}` 和本报告。
未修改 Phase1/2 harness、协议语义、O3 pipeline、P5/P6 源码；未 commit。
模拟器复用 P6 已冻结的隔离 `gem5-validate.fast`，其既有 hazard/drain 修复身份明确保留，
不冒称它等同于主树或 pristine gem5。

## 冻结字段及收据

|字段|vanilla|optimized|ha-vi|来源|
|---|---|---|---|---|
|directory 参数 / 实际后端|naive|spill/H64|CLI spill/H64；实际FlatBitmap/Disabled|R2 `run_multi.sh:571–574`；`ubio_main.cc:4583–4587`|
|bloom bytes|0|61440|61440|同上|
|UBIO batch-RS|0|1|1|`run_se_atomic_matrix.py:270–274`|
|silent-upgrade|0|1|1|同上|
|direct-fwd|0|0|0|同上|
|fence domain / LL/SC|wide-ISH / token|相同|相同|`apps/tigon/run_sim.py:62–65`|
|HA / clear profile|ubcc / ack|ubcc / ack|ha-vi / ack|R2 + Tigon|
|Home limits|—|—|active256、queue32；exact bytes=min(128MiB,(512KiB×8/nodes)×64)|`run_multi.sh:242–243,343–347,1414–1416`|

共同目录预算：512KiB SRAM、ways/set_bits=0、PA/sharers/epoch=43/8/24；metadata 128MiB。
**没有混用 TC134 特例的 UBIO batch=0**；R2 naive 的 schema 参数仍为 h64，
不是自行推导为 disabled。gem5 当前 EPBackend 没有独立 batch-RS SimObject 参数，
batch-RS 实际开关在 UBIO，未捏造无效 gem5 参数。

`launch.json` 保存每个子进程真正的 argv、完整 allowlist 环境、cwd、CPU affinity、产物 SHA；
环境不继承宿主凭据或任意 EP_/P3_ 调参。`node*/config.json` 保存 guest cmd/env 及 gem5 模型，
`node*/final-environment.json` 在进入仿真前保存 P3 设备/allowlist 注入后的最终环境。
UBIO/networksim 的 PROCESS-MANIFEST 与 gem5 EPBackend 配置逐项核对。
新增实际 launch 收据归一化比较：仅允许 manifest 中的算法字段不同；
run 目录、IPC 路径、session ID 作为显式运行身份归一化，不把所有不同字段无条件删除。

## 确定性输入与构建身份

原 YCSB `Workload::next_transaction` 用 `Time::now()` 播种，Executor RNG 用 this 指针播种；
仅设置外层 seed 不能构成 paired trace。P4 prepare 复制现有已适配上游源码到
`build/phase4/source`，仅在此副本改为 seed + node×65537 + transaction index，
加入 `P4 INPUT / REQUEST / RETURN`（包括 abort 返回）证据，独立编译 guest ELF。
P6 source/ELF 保持不变。`build/phase4/build.json` 保存源文件/overlay/依赖 hash、编译器和完整命令。

|产物|SHA256|
|---|---|
|P4 bench_ycsb.elf|`8bd74655002de443ca7f9401b36defd663e503d7c79cffeedf5a43cbcdcd1afc`|
|P4 build.json（实际构建版本）|`22eade14607399f4f70ed5d7ca3c2fa451a4ffc4373befdbd0599271f51689be`|
|gem5-validate.fast|`25ceda152e41e2f167760e090c2d8be6da35bc9ce367f35487a02be1bf1efaff`|
|ubio|`b1db838f0cf51ffbb46066fa7cbc5bb758f0d7bbf4c23379c60c8a8222f26fe5`|
|networksim|`217182a25afd74deb7065f8d7f948ffce3d447408ffa05411d3be688d352b151`|
|Docker image|`sha256:d16aec7a25204218bf21103e6daaf0032db62e37e5fe1c504df66b236ee46ea6`|

上述五个文件在本地和远端 `sha256sum` 输出一致。主仓库 HEAD
`c7253b21f533513351de724027046f846723571f`，gem5 主树 HEAD
`4a00c03db230c117168fff38ac1b915a1e4c8f9e`；工作树接手时已有大量并行修改，
HEAD 不能代替实际 source/binary receipts。后续增强 runner/prepare 的版本单独保留 hash，
不把未重建的旧 guest 说成由最新版 prepare 构建。

## fail-closed、标定和资源

- `result.json` 包含每节点 request/return/commit 计数、退出码（清理前/后分开）、
  wall、sim/drain、ORDER/UBCC/HOME/CPU/EP 责任计数、ring credit/ready、WAL bytes。
- 非零退出、缺证、未排空、arm receipt 不符、paired input trace 不同均不能 PASS。
  networksim 是持续服务，退出后由 runner 结束，记录 -9；不把它伪造为自然退出 0。
- `P4 REQUEST/RETURN` 只证明同一 worker 的 request≤response，**没有 application delivery identity**，
  不推导 send≤delivery≤response。上游 YCSB `perform_correctness_test` 为空，
  commit 序列不是全量值 oracle，因此即使执行门通过也标为 `BLOCKED_EVIDENCE`，`passed=false`。
- 网络 410000ps/link，sync/link=2500ps；有界 network TRACE-PERF 可以核对 RECV→FWD 差值，
  但这不是端到端应用 delivery，也不是独立校准。
- storage 使用已有 380000000B/s、flush100000000ps、depth64、sector512 模型；
  在线逐设备完成记录核对 submit≤start≤complete=deadline、服务时长公式、result 和 outstanding。
  这是模型自检，不是假称测得 ≤10% 独立标定误差。
- 每 child 单文件 RLIMIT_FSIZE=32MiB、core=0；保留 console≤8MiB+有界末尾；
  每 run 512MiB 上限、448MiB 提前停止水位（1s轮询可能 overshoot，单文件内核限额为硬限制）。
  本地 reserve2GiB，远端 reserve40GiB；最终磁盘量也入 verdict。
- 本机只有32逻辑CPU，0–11为P5、12–31为P6，**没有独占空闲 cpuset**。
  本地 P4 使用12–31内 nice19、shares2、CPU quota1/2，仅跑短有界预检；
  不修改/停止 P5/P6 的容器或进程。本地 timeout 不当作模型死锁结论。
- 远端只操作自己的 `p4-baseline-20261111` 容器，cpuset384–447、quota48 CPU、RAM96GiB、
  pids512、network=none；9格并发、单seed，不是5-seed矩阵。

## 本地命令与已完成结果

全部 build/test/simulation 在 `ubcc-dev:ubuntu20.04`。

```sh
docker run -d --name p4-baseline-local-20261111 --cpuset-cpus=12-31 \
  --cpus=1 --cpu-shares=2 --memory=4g --pids-limit=128 --network=none \
  -v /mnt/data2/cgc/cc-ep:/work -w /work ubcc-dev:ubuntu20.04 \
  nice -n 19 python3 scripts/phase4_prepare.py
# build exit=0; 上游既有 no-return / 静态 glibc getpwuid_r warnings 保留于 docker logs。

docker run --rm --cpuset-cpus=12-31 --cpus=0.25 --cpu-shares=2 --memory=512m \
  --network=none -v /mnt/data2/cgc/cc-ep:/work -w /work ubcc-dev:ubuntu20.04 \
  nice -n 19 python3 scripts/test_phase4_baseline.py
# 最终8 tests OK：另含真实 child 失败/缺binary 时的清理与FAIL收据测试。

# 两个本地实际 smoke 容器均带相同镜像身份环境、日志4MiB×1、pids256。
docker run -d --name p4-local-smoke-20261111 --cpuset-cpus=12-31 --cpus=2 \
  --cpu-shares=2 --memory=8g --pids-limit=256 --network=none \
  --log-opt max-size=4m --log-opt max-file=1 \
  -v /mnt/data2/cgc/cc-ep:/work -w /work \
  -e P4_DOCKER_IMAGE=sha256:d16aec7a25204218bf21103e6daaf0032db62e37e5fe1c504df66b236ee46ea6 \
  ubcc-dev:ubuntu20.04 nice -n 19 python3 scripts/phase4_baseline.py \
  --out build/phase4/local-smoke-20261111 --nodes 1,2 \
  --gem5 build/tigon/stability-study/gem5-validate.fast --timeout 240

docker run -d --name p4-local-2n-20261111 --cpuset-cpus=12-31 --cpus=1 \
  --cpu-shares=2 --memory=10g --pids-limit=256 --network=none \
  --log-opt max-size=4m --log-opt max-file=1 \
  -v /mnt/data2/cgc/cc-ep:/work -w /work \
  -e P4_DOCKER_IMAGE=sha256:d16aec7a25204218bf21103e6daaf0032db62e37e5fe1c504df66b236ee46ea6 \
  ubcc-dev:ubuntu20.04 nice -n 19 python3 scripts/phase4_baseline.py \
  --out build/phase4/local-2n-20261111 --nodes 2 --jobs 3 \
  --gem5 build/tigon/stability-study/gem5-validate.fast --timeout 90
```

|本地格|结果|wall 秒|原因|
|---|---|---:|---|
|1n vanilla|FAIL|240.592|wall deadline，未到业务提交|
|1n optimized|FAIL|240.590|同上|
|1n ha-vi|FAIL|240.500|同上|
|2n vanilla（独立短预检）|FAIL|91.398|wall deadline|
|2n optimized（独立短预检）|FAIL|91.246|同上|
|2n ha-vi（独立短预检）|FAIL|91.047|同上|

证据保留 `build/phase4/{local-smoke-20261111,local-2n-20261111}/`；
早期局部超时 run 的 final-environment 在 atexit 来不及保存，后已改为进入 simulate 前保存；
失败证据未删除、未补写伪造文件。原本1/2节点顺序 campaign 还有后续2n结果，最终附录更新。

## 远端复制与运行

远端根目录（下称 R）：
`/mnt/data-xfs/cgc/cc-ep-remote/p4-baseline-20261111`。
用 `rsync -aR` 经 `ssh -i /mnt/data2/cgc/.ssh/id_rsa_np -o BatchMode=yes cgc@10.129.163.38`：

- `R/src/`：P4 scripts/config、Tigon sim_config、syscall manifest、gem5/configs 的 Python 源、
  DSM/platform/cxlalloc接口、上游lock、既有隔离CHI补丁。
- `R/build/{bin,phase4}/`：仅 ubio/networksim、P4 guest/build receipt/overlay source、冻结 gem5 fast。
- `R/logs/smoke-20261111/`：9格每run完整有界收据。
- `R/evidence/`：同步/运行/分析汇总、最终source hash（完成后附录列出）。

```sh
ssh -i /mnt/data2/cgc/.ssh/id_rsa_np -o BatchMode=yes cgc@10.129.163.38 \
 'docker run -d --name p4-baseline-20261111 --user "$(id -u):$(id -g)" \
  --cpuset-cpus=384-447 --cpus=48 --memory=96g --pids-limit=512 --network=none \
  --log-opt max-size=4m --log-opt max-file=1 \
  -v /mnt/data-xfs/cgc/cc-ep-remote/p4-baseline-20261111/src:/work:ro \
  -v /mnt/data-xfs/cgc/cc-ep-remote/p4-baseline-20261111/build:/work/build:ro \
  -v /mnt/data-xfs/cgc/cc-ep-remote/p4-baseline-20261111/logs:/work/logs -w /work \
  -e P4_DOCKER_IMAGE=sha256:d16aec7a25204218bf21103e6daaf0032db62e37e5fe1c504df66b236ee46ea6 \
  ubcc-dev:ubuntu20.04 python3 scripts/phase4_baseline.py \
  --out /work/logs/smoke-20261111 --nodes 1,2,8 --jobs 9 --timeout 900 --reserve-mib 40960'
```

两次 Docker 配置错误已修正，不是 host fallback：

1. 只读 `/work` 下没有 nested mountpoint 时 OCI报
   `error mounting .../build ... /work/build ... read-only file system`。
   先在专属 src 创建空 build/logs mountpoints 后重建**自己的失败容器**。
2. 镜像默认 UID 与远端 cgc UID1004 不同，报
   `PermissionError: [Errno 13] Permission denied: '/work/logs/smoke-20261111'`。
   显式 `--user 1004:1004` 解决。实际容器 ID `0b4754ce450f81491663fa0f31bfee70f111a89d7311493b6d9cae61028f73a1`。

## 剩余工作 / 下一步

1. 先看本报告最终附录的9格结果，保留超时/责任快照；不要把仍增长tick当作业务前进。
2. 在独立 P4 应用overlay补上 YCSB full-value oracle、带身份的ring send/delivery/response tick证据、
   独立网络和storage标定；三项目前明确 MISSING，没有验收 PASS。
3. 若当前900s不足初始化，按协议责任/guest初始化日志分离启动与业务预算，选择单格重跑，
   不直接启动5-seed矩阵；不改pipeline或协议语义。
4. classic→CHI成本比、global sim-tick loadgen、formal ROI/QPS仍未实现，本次不作性能结论。

## 最终附录：远端9格已结束，0 PASS / 9 FAIL

`docker wait p4-baseline-20261111` 返回 **1**。所有9格均达到900s墙钟截止，
没有观测到业务 request/return/commit，三个计数均为0；未完成初始化，**不是成功执行了0事务**。
所有gem5/UBIO清理前仍在运行，清理后精确子PID退出 **-9**；没有伪造自然退出0。
collector在独立Docker内枚举`/proc`和`ps -eo pid,args`，确认 **active_simulator_children=[]**。

|远端格|verdict|wall s|node0最后tick|node0 ordinary_pending|run bytes|
|---|---|---:|---:|---:|---:|
|1n vanilla|FAIL/timeout|900.897|2300001510|33|2301415|
|1n optimized|FAIL/timeout|901.320|2400001000|54|2297599|
|1n ha-vi|FAIL/timeout|901.186|2800002500|65|2308162|
|2n vanilla|FAIL/timeout|901.432|2100003000|40|4498361|
|2n optimized|FAIL/timeout|901.847|2100004010|50|4493294|
|2n ha-vi|FAIL/timeout|901.257|2700003000|15|4533868|
|8n vanilla|FAIL/timeout|902.921|1500000000|31|17673017|
|8n optimized|FAIL/timeout|903.248|1500000000|32|17654084|
|8n ha-vi|FAIL/timeout|903.077|1500000000|35|17651392|

完整每节点责任快照、failed_checks、WAL/drain缺失、退出、disk bytes在
`R/evidence/smoke-audit-20261111/audit.json`，本机副本
`build/phase4/smoke-audit-20261111/audit.json`。远端全部33个gem5节点都有
`final-environment.json`，guest env确认 `TIGON_SEED=901/TIGON_TXNS=2`。
当前没有事务、WAL、drain、完整时序或独立标定收据，所以全部 NONPASS。
目录均远低于512MiB，未出现磁盘门限/日志限额失败。

远端实际argv/env归一化审计 **9/9 authorized-only=true**，同步产物
`artifacts_current_mismatches={}`。vanilla/optimized的UBIO与EPBackend收据匹配；
**ha-vi原runner误把CLI参数当最终后端，arm_receipts_match=false**：
实测PROCESS-MANIFEST的`home_controller=ha-vi, overflow_policy=naive, schema=Disabled`。
代码核对`ubio_main.cc:4583–4587`证明这是既有HA逻辑：FlatBitmap独占目录，强制禁用H64/ResidentDir路径，
而非HA被错误路由成UBCC。已在最终manifest新增`effective_home_receipts`并修正核对，
保留原始FAIL结果不重写，不将修正后的check倒填为本次PASS。

### 版本保留与验证

- 远端实际执行版本冻结在 `R/evidence/executed-harness/`：runner
  `dc916bbdfe91f6c46a784e3e7bd8b3271a812afd2dbb14869eece5e8021b3f44`，
  manifest `261e5e569cc2552ce4088aae4d2e9e9f3895013957638205eebd0e851c0ff1c6`。
  `R/src`仍保留该执行版本，不覆盖它来伪造与历史收据一致。
- 最终增强版在工作树和 `R/evidence/final-harness/`：
  runner `1838c2ce299982fd3841ec75389c991427c15b7878597967cf6cfec881d7e5af`；
  manifest `30d19b099c58d4f184a6a04398a2306d96ad4e53a0109deb83984c1e00f0a0d6`；
  application config `391dc525de6c1b3085db9352c12e7f3171db5479ecfeb7ac489e5ff0dbacf7dd`；
  prepare `ebdac03daa2369779a3e4b5f18da00d0631448a73fb19f031794da1bdf1ad6fe`。
- 最终版增加CPU/EP责任、实际Popen三臂比较、5s责任快照、网络sample自检、
  HA有效目录检查、并发reserve准入、campaign源码副本；移除线程中unsafe preexec_fn，
  在主进程设置可继承RLIMIT。它已通过**本地与远端Docker 8项单测**，但尚未完成新一轮真实事务smoke，
  不能把该测试称为9格应用通过。
- 本地顺序campaign最终 **6 FAIL**：后续2n vanilla/optimized/ha-vi分别
  240.597/240.501/240.722s；0 request/return/commit。
  `build/phase4/local-audit-20261111/audit.json`和独立短预检audit均显示0残留模拟子进程。
  本地artifact mismatch记录对应开发中runner/config/manifest升级，明确保留，不掩盖。

### 精确下一步命令（先单格诊断，不扩大矩阵）

先从已有收据定位初始化为何未到worker，再决定是否延长预算；不能只看tick。

```sh
ssh -i /mnt/data2/cgc/.ssh/id_rsa_np -o BatchMode=yes cgc@10.129.163.38 \
 'docker logs p4-baseline-20261111; docker inspect p4-baseline-20261111 \
   --format "{{.State.Status}} exit={{.State.ExitCode}}"'
```

如需用最终runner复测，先将 `evidence/final-harness` 作为只读覆盖挂载，
只选 `--nodes 1 --arms vanilla --jobs 1`，显式给更长启动预算和新的out目录；
单arm诊断不会获得三臂配对PASS。完成初始化/业务/证据后才重跑9格，仍不启动5 seeds。

## 2026-11-11 续：只做1n1s初始化诊断（本节更新前面的阻塞结论）

本轮不跑2n/8n或5 seeds。远端先单任务vanilla，确认自然完成后，仅按顺序跑
1n1s三臂各一次（`--jobs 1`），都在专属Docker，cpuset384–395、quota8CPU、RAM12GiB、
pids128、network=none；不动其他容器/进程。

### 诊断参数及证据

所有新证据位于 `R/logs/diag-20261111/`：

- `vanilla-initial/1n1s-vanilla-s901/`：先行单任务原始诊断；
- `one-node-three-arms/{1n1s-vanilla-s901,1n1s-optimized-s901,1n1s-ha-vi-s901}/`：
  后续**单任务顺序**三臂，每臂一次；
- 每run的 `diagnostic-60s.jsonl` 保存每60s的tick/insts、P3 counters/tail、guest stdout/stderr尾部、
  协议责任；`initialization-stages.json`保存1s轮询首次观察到main/YCSB init/DSM attach/worker/request的wall。
- 主进程对自己创建的gem5精确PID发送`SIGUSR1`，使用gem5内建stats dump，不reset统计；
  无gdb停机、无pipeline/协议修改。结束时保留`diagnostic-final.json`、原始结果和ps前后快照。
- 安全上界 **7200s**；`--no-request-stop 3600` 在1小时仍无观测请求时停止，
  不再使用900s门禁，也不无限等待。所有run仍受512MiB/文件32MiB/reserve40GiB保护。

实际命令（R为本报告前述绝对路径，执行时已完整展开）：

```sh
ssh -i /mnt/data2/cgc/.ssh/id_rsa_np -o BatchMode=yes cgc@10.129.163.38 '
 docker run -d --name p4-diag-1n-20261111 --user "$(id -u):$(id -g)" \
 --cpuset-cpus=384-395 --cpus=8 --memory=12g --pids-limit=128 --network=none \
 --log-opt max-size=4m --log-opt max-file=1 \
 -v /mnt/data-xfs/cgc/cc-ep-remote/p4-baseline-20261111/src:/work:ro \
 -v /mnt/data-xfs/cgc/cc-ep-remote/p4-baseline-20261111/build:/work/build:ro \
 -v /mnt/data-xfs/cgc/cc-ep-remote/p4-baseline-20261111/logs:/work/logs \
 -v /mnt/data-xfs/cgc/cc-ep-remote/p4-baseline-20261111/evidence/diag-harness/scripts/phase4_baseline.py:/work/scripts/phase4_baseline.py:ro \
 -v /mnt/data-xfs/cgc/cc-ep-remote/p4-baseline-20261111/evidence/diag-harness/configs/phase4/arm_manifest.json:/work/configs/phase4/arm_manifest.json:ro \
 -w /work -e P4_DOCKER_IMAGE=sha256:d16aec7a25204218bf21103e6daaf0032db62e37e5fe1c504df66b236ee46ea6 \
 ubcc-dev:ubuntu20.04 python3 scripts/phase4_baseline.py \
 --out /work/logs/diag-20261111/vanilla-initial --nodes 1 --arms vanilla --jobs 1 \
 --timeout 7200 --no-request-stop 3600 --diagnostic-sec 60 --reserve-mib 40960'
```

确认首轮完成后，以相同资源、挂载、镜像运行容器
`p4-diag-1n-three-arms-20261111`，仅替换：
`--out /work/logs/diag-20261111/one-node-three-arms --nodes 1 --arms vanilla,optimized,ha-vi --jobs 1`。

### 已确认根因/排除项

**此前0请求不能归因为初始化死锁。已复现同一P4 guest ELF、同一模型字段的单任务vanilla，
295.687s wall、0.004210586408s sim自然完成2事务，gem5/UBIO均退出0。**
不是“任何1n都需要超过900s”：真正的问题是把9格/33个gem5并发的wall成本，当成
未经单任务标定的900s统一截止。旧1n vanilla在900.897s只到sim2.300001510ms，
本次单任务121.5s已到sim2.319200000ms；实际首请求在sim2.881261ms，
旧样本只是尚未走到该阶段。差异明确是执行成本/并发预算，而非协议进展由tick证明。
没有旧批次每线程perf数据，因此不伪称已唯一分解CPU配额、Python GIL与日志解析各自的百分比。
已知高成本来源：单次完整P4仍向pipe发约4.10GB日志、在线解析约16.95M order记录，
只是未落全量盘；9格合计33个gem5和观察线程使墙钟显著膨胀。

逐项核对：

1. **不是glog/NSS卡住**：guest env始终有`USER=tigon`；已观察到main内
   `RW_RATIO = 50`、随后YCSB init和worker；P3首调用无NSS socket阻塞证据。
2. **不是YCSB init或DSM attach卡住**：先行run在sim1.585ms输出
   `ycsb initialization finished`，sim1.608ms `cxlalloc initialized for thread 0`，
   sim1.870ms Executor启动；随后2事务和Coordinator自然退出。
3. **不是错误guest/参数**：P4 ELF仍为`8bd746...d1afc`，模拟器仍`25ceda...1efaff`；
   launch/final-env/config核对为16keys、rmw、50%读写、cross0、TwoPLPasha、1worker、2成功事务、seed901。
4. **P6对照**：`sim-1n-1794226050976592463`历史YCSB1n为418.655s/4.377829ms、
   `sim-2n-1794329496156339158`为2049.434s/8事务cross100；前者用drain-study.opt/旧guest，
   后者与P4同一validate.fast SHA但仍不同seed/guest，不能冒充严格性能A/B。
   `run_sim.py`的guest args与P4逐字段一致（拓扑/cross/txn差异显式记账）。
   P6默认UBIO为spill、batch1；P4 vanilla为授权naive/batch0，不能为了加速偷偷改成P6 arm。
   P6未显式sync/link，`framework/Port.cc:131–132`默认均2500ps，与P4显式值相同。
   P4新增seed确定性和request/return记录，仅两个应用overlay文件不同；不影响初始化前main路径。

### harness修正（未改应用/协议/pipeline）

- 新增60s统计/P3/guest快照、3600s无请求停止、1s阶段首次观测wall、最后诊断快照。
- **修正CPU终态schema误判**：UBAdapter周期`CPU-STATE`有`result_ack_streams`；
  Sequencer最终`CPU-STATE`（`Sequencer.cc:2691–2699`）没有此字段，使用
  `cpu_pending/cpu_pending_atomics/pending_release/pending_fences/pending_ordinary/pending_ll`。
  先行run原结果仅`cpu_zero=false`，其终态上述6字段实际上均0。修正仅检查真实schema，
  不以缺证为0；新增正/债务/缺字段负测试。原先行FAIL结果不改写。
- **修正单臂诊断被矩阵汇总覆盖**：选择不足三臂时，paired verdict明确N/A，
  不把成功执行门改写成“缺另两臂”的执行FAIL；验收仍`passed=false`。
- 最终Docker测试 **10项OK**（本机和远端）；实际业务执行结果见本节后续封账。

注意：`P4 send_ns/response_ns`来自SE `clock_gettime`，包含固定`seconds_since_epoch=1e9s`。
不能把约1e18的guest绝对ns当elapsed sim；诊断汇总减去固定epoch，再按1e9换秒。
guest stdout会缓冲，`first_observed_wall_seconds`是1s轮询首次看见输出的上界，
不是伪造的精确事务事件wall时间；完整run wall和guest事件sim是精确收据值。

### 单节点三臂最终封账

三臂各一次、顺序执行，**所有功能执行检查通过，验收仍为BLOCKED_EVIDENCE**。
没有2n/8n新run，也没有5-seed或9格矩阵。

|1n1s arm|完整run wall(s)|main / YCSB init首次观测wall(s)|首请求sim(ms)|第二提交返回sim(ms)|完整run sim(ms)|request/return/commit|
|---|---:|---|---:|---:|---:|---|
|vanilla|321.087840|39.165 / 64.327|2.882853|3.600079|4.207839426|2 / 2 / 2|
|optimized|302.146031|39.149 / 65.293|2.883444|3.601263|4.210396930|2 / 2 / 2|
|ha-vi|308.437794|39.157 / 64.299|3.236901|3.955223|4.563087982|2 / 2 / 2|

DSM attach首次观测wall分别65.342/66.300/65.303s；worker启动76.404/78.381/89.392s。
stdout中request首次可见wall分别292.328/274.698/280.683s（有stdio缓冲，**不是精确请求wall**）；
两笔事务均在各自自然退出前完成，其精确模拟事件时间见表。
最终simInsts分别7,788,951 / 7,790,940 / 7,789,058。
60s诊断快照分别5/4/5条，另有最终快照；保留每次stats dump及P3/guest尾部。

每臂均满足：

- gem5与UBIO自然退出 **0/0**；networksim持续服务由runner在业务结束后停止，保留-9退出记录。
- `cpu_zero/adapter_zero/ep_zero/home_zero/ubcc_zero/node_final`全true，
  `outstanding/pending_requesters/resident_waiters/tombstones`归零；不是仅凭tick增长。
- ring head=tail=0、count=ready=0；queue remaining=0；WAL各 **14,406B**。
- 全局drain各调用1次、`global_drained=true`；分别增加219926/184930/469982ticks。
- 实际launch三臂授权字段差异审计true；确定性输入trace逐项相同：
  dummy(index0,seed901)，事务(index1,seed902)、(index2,seed903)。
- 单run输出11,356,017 / 9,876,209 / 11,324,488B，均低于512MiB；无disk/core超限。

`one-node-audit/audit.json`：`BLOCKED_EVIDENCE=3`、`artifacts_current_mismatches={}`、
`active_simulator_children=[]`。所有P4诊断容器已退出，未停止或修改其他新出现的远端容器。
原先行run的CPU schema误报FAIL及旧9格timeout证据全部保留，未重写。

最终汇总与复核文件：

```text
R/logs/diag-20261111/initialization-summary.json
R/logs/diag-20261111/p6-startup-comparison.json
R/logs/diag-20261111/one-node-audit/audit.json
R/logs/diag-20261111/one-node-three-arms/{campaign,results,summary}.json
```

以上目录完整同步到本机 `build/phase4/diag-20261111/`。
诊断runner SHA256：`ae1d07d6bca6ee7370bb6afa84cf7be7af4c36ea9f47060f6b85b2cbfcaa9f8f`；
测试脚本：`70d4a4c4caec295f0ac7e53bc4eb1abe2ab07973d6338033ac4b281e6cda70f7`；
初始化汇总脚本：`c0599b90b1f082b977aa3389eee5eb69c3aba953b538e4f09855c3ad1ecd01a7`。
本轮**没有重建或更换guest/gem5/UBIO/networksim**，只修harness观察与schema检查。

### 本轮结论与下一步

1. 单节点初始化路径已闭合；旧900s并发样本不能用来判死锁，且不能简单说单节点启动本身超过900s。
   本次同身份单任务需要约296–321s完整wall，main约39s、YCSB init约64–65s；实际模拟初始化到首请求约2.88–3.24ms。
2. **三臂不是P4验收PASS**：还缺独立YCSB值oracle、应用delivery身份、独立network/storage标定。
   functional检查全部true与`passed=false/BLOCKED_EVIDENCE`同时保留，Docker campaign返回1正是这一口径。
3. 按用户范围，**暂不启动2n/8n**。下一步优先补独立值/时序/标定证据；若继续做容量诊断，
   必须先单格标定业务启动成本和实际日志/observer CPU开销，再决定准入和墙钟预算。
   不修改协议、O3 pipeline来追求wall加速。

可直接复核（不重新仿真）：

```sh
ssh -i /mnt/data2/cgc/.ssh/id_rsa_np -o BatchMode=yes cgc@10.129.163.38 \
 'docker logs p4-diag-1n-three-arms-20261111; \
  docker inspect p4-diag-1n-three-arms-20261111 --format "{{.State.Status}} exit={{.State.ExitCode}}"'
```

## 2026-11-11 续：2n1s→8n1s逐臂顺序smoke

按用户后续授权仅运行六格：**2n vanilla→optimized→ha-vi→8n vanilla→optimized→ha-vi**。
使用相同P4 guest ELF/gem5/UBIO/networksim、seed901、每worker2事务、cross0，
`--jobs 1`保证任意时刻只存在一个arm的应用实例；没有5-seed或正式ROI/QPS。
2n/8n内各gem5节点作为同一拓扑同时运行，不等于同时跑多个arm。

### 命令、身份与保护

容器`p4-topo-sequential-20261111`，初始ID
`03e113ae234cc0a1d579979b236a6232a3e060ba4efde985565fbda507f51118`。
沿用已完成1n诊断的最终runner SHA
`ae1d07d6bca6ee7370bb6afa84cf7be7af4c36ea9f47060f6b85b2cbfcaa9f8f`、
manifest SHA `30d19b099c58d4f184a6a04398a2306d96ad4e53a0109deb83984c1e00f0a0d6`。
本轮启动前远端SHA核对一致，guest仍`8bd746...d1afc`，gem5仍`25ceda...1efaff`。

```sh
ssh -i /mnt/data2/cgc/.ssh/id_rsa_np -o BatchMode=yes cgc@10.129.163.38 '
 docker run -d --name p4-topo-sequential-20261111 --user "$(id -u):$(id -g)" \
 --cpuset-cpus=384-447 --cpus=40 --memory=48g --pids-limit=256 --network=none \
 --log-opt max-size=4m --log-opt max-file=1 \
 -v /mnt/data-xfs/cgc/cc-ep-remote/p4-baseline-20261111/src:/work:ro \
 -v /mnt/data-xfs/cgc/cc-ep-remote/p4-baseline-20261111/build:/work/build:ro \
 -v /mnt/data-xfs/cgc/cc-ep-remote/p4-baseline-20261111/logs:/work/logs \
 -v /mnt/data-xfs/cgc/cc-ep-remote/p4-baseline-20261111/evidence/diag-harness/scripts/phase4_baseline.py:/work/scripts/phase4_baseline.py:ro \
 -v /mnt/data-xfs/cgc/cc-ep-remote/p4-baseline-20261111/evidence/diag-harness/configs/phase4/arm_manifest.json:/work/configs/phase4/arm_manifest.json:ro \
 -w /work -e P4_DOCKER_IMAGE=sha256:d16aec7a25204218bf21103e6daaf0032db62e37e5fe1c504df66b236ee46ea6 \
 ubcc-dev:ubuntu20.04 python3 scripts/phase4_baseline.py \
 --out /work/logs/topo-20261111 --nodes 2,8 --arms vanilla,optimized,ha-vi --jobs 1 \
 --transactions 2 --seed 901 --timeout 7200 --no-request-stop 3600 \
 --diagnostic-sec 60 --reserve-mib 40960'
```

证据根：`R/logs/topo-20261111/`。每60s SIGUSR1 stats dump及P3/guest/责任快照，
7200s安全上界、3600s若仍0观测请求则停止；没有900s门禁。
每run512MiB、单文件32MiB、提前水位448MiB、磁盘reserve40GiB；
只对该run创建的精确子PID做清理并保留ps前后快照，不干扰其他远端容器。
本地P5/P6容器、cpuset和运行不变；所有测试/仿真/分析均在指定Docker镜像。

新增只读汇总脚本 `scripts/phase4_topology_summary.py` 用于输出每节点sim、counts、退出、
WAL/ring/drain/责任及stats；不改原始结果、不将缺证升级为PASS。最终六格封账见下表。

### 六格结果（全部已结束，无timeout）

`docker wait p4-topo-sequential-20261111` 返回1，原因是严格NONPASS verdict，
不是模拟进程非零退出：**全部30个gem5、30个UBIO均自然退出0**。
每个worker都恰好2请求/2返回/2提交；三臂实际输入trace一致、授权字段差异检查一致。

|拓扑/arm|wall(s)|每节点sim范围(ms)，含drain|总request/return/commit|执行门|最终verdict|
|---|---:|---|---|---|---|
|2n vanilla|428.011982|4.467428096–4.471927258|4/4/4|全true|BLOCKED_EVIDENCE|
|2n optimized|425.881773|4.433329078–4.441795432|4/4/4|全true|BLOCKED_EVIDENCE|
|2n ha-vi|472.685536|5.559574722–5.561534592|4/4/4|全true|BLOCKED_EVIDENCE|
|8n vanilla|1998.233805|5.278309440–5.441523074|16/16/16|全true|BLOCKED_EVIDENCE|
|8n optimized|1962.360032|5.184915256–5.326123636|16/16/16|node5 adapter债务|**FAIL**|
|8n ha-vi|2763.710656|8.970379774–9.512124420|16/16/16|全true|BLOCKED_EVIDENCE|

完整每节点sim（node0开始按序，单位ms）：

```text
2n vanilla   [4.471927258, 4.467428096]
2n optimized [4.441795432, 4.433329078]
2n ha-vi     [5.559574722, 5.561534592]
8n vanilla   [5.441523074, 5.278309440, 5.299958078, 5.290842932,
              5.332440622, 5.354159772, 5.378963402, 5.431527264]
8n optimized [5.326123636, 5.184915256, 5.225633236, 5.206013936,
              5.216005436, 5.248760078, 5.259451406, 5.315312750]
8n ha-vi     [9.512124420, 8.980135764, 8.970379774, 9.007130898,
              9.096905568, 9.348079424, 9.476540268, 9.507578102]
```

各run的完整每节点退出、counts、WAL、ring、queue、drain、EP/UBCC/HOME/CPU责任与
failed checks位于 `topology-summary.json`、`audit/audit.json`、`*/result.json`。
不能用总sim范围代替各节点精确值，故上面与JSON均保留完整数组。

共同闭合项：

- 三臂2n WAL按node为 `[14421,11334]`B；8n各臂为
  `[14421,11334,11334,4131,11334,10305,6189,11334]`B，均非空。
- 2n ring head=tail `[3,2]`；8n为`[21,8,8,8,8,8,8,8]`，所有count=ready=0、queue remaining=0。
- 全部30节点global drain均calls=1、`global_drained=true`；请求返回顺序/commit序列检查true。
- 全部节点ORDER-STATE八项、UBCC outstanding/tombstones/resident_waiters/pending_requesters为0，
  HOME责任与CPU责任检查true。但**下述UBAdapter责任例外仍令8n optimized FAIL**。
- 三臂输入trace按拓扑/节点逐项相等，`paired_input_traces_equal=true`；
  `actual_launch_authorized_only=true`、`arm_receipts_match=true`六格全成立。
- networksim为持续服务，在对应run完成后停止并记-9，不冒充自然退出0；
  无运行达到3600s零请求停止或7200s总上界。

### 必须保留的8n optimized失败

node5，tick **5248760078**，最终责任快照：

```text
[EP-STATE] node=5 final=1 pending_requests=2 pending_publication=1
           pending_grants=0 pending_clear=0 pending_install=0 pending_fences=0
           pending_release=0 pending_order_ack=0 store_queue=0
           pending_outputs=0 pending_controls=0 result_ack_streams=0
[NODE-STATE] node=5 final=1 pending=2
```

同次ORDER-STATE ordinary_pending等为0、CPU责任为0、global_drained=true、gem5/UBIO退出0、
2事务完成也**不能清除该债务**。runner实测`adapter_zero=false`，原始verdict **FAIL** 已保留。
不做宽松transition、不吞未完成publication，不以重跑通过覆盖；本轮没有自动重跑。
目前根因尚未定位到具体request identity，不能断言是无害退出采样，也不能归结为死锁。
下一步只应对该node5终态publication/request归属做有界诊断，不扩大矩阵。

### 60s诊断证据与统计截断限制

2n三臂每60s快照分别6/6/7条，8n分别32/31/44条，另有最终快照。
每次快照保留最新P3/guest输出、协议责任以及最近完成的stats dump；
SIGUSR1统计由事件队列异步处理，某节点某次可能使用上次dump，文件内tick/hostSeconds可辨别新鲜度。

**8n三臂全部stats.txt触及32MiB单文件硬上限**，而gem5内建ofstream后续写入没有令进程非零退出。
因此后段指令数和最终insts**缺证/过期**，不能声称完整记录了每60s的新指令数。
2n stats最终tick均等于drain end tick，未触及限额。

|8n arm|每节点stats bytes|完整dump数|stats最后tick大约|真实结束tick范围|
|---|---:|---:|---:|---|
|vanilla|33554432|23|4247551510|5278309440–5441523074|
|optimized|33554432|23|4210402500|5184915256–5326123636|
|ha-vi|33554432|25|6904285500|8970379774–9512124420|

汇总明确写入`stats_observation.hit_file_limit=true/final_stats_fresh=false`和
`observation_blockers`，不把旧insts当最终insts、不伪造新采样。
后段tick、责任、P3、guest以及真实drain tick仍由独立实时日志/JSON保留，足以确认本次事务与退出，
**不足以称本轮60s指令数观察要求完整通过**。
所有run合计输出仍在512MiB/run内：2n约25.9/26.0/28.3MB，8n约297.1/296.8/301.5MB，
未触发总量/磁盘reserve停止；不为保全stats放宽文件/总量限制。
下一步应先在P4配置侧使用有界紧凑统计writer/滚动保留，保留每60s tick/insts数值与最终stats，
不要修改O3/协议或假称已经补齐历史丢失统计；本轮原证据保持不变。

### 最终审计、路径与下一步

远端 `R/logs/topo-20261111/`：

```text
campaign.json / results.json / summary.json
topology-summary.json / summary-command.log
audit/audit.json / audit/processes.txt
{2,8}n1s-{vanilla,optimized,ha-vi}-s901/
  launch.json / result.json / pids.json / processes-{before,after}.txt
  diagnostic-60s.jsonl / diagnostic-final.json / progress.jsonl
  nodeN/{guest.log,guest.err,stats.txt,drain.json,final-environment.json,config.json}
```

`audit/audit.json`封账：**5 BLOCKED_EVIDENCE + 1 FAIL，0 PASS**；
`active_simulator_children=[]`、`artifacts_current_mismatches={}`。
只在Docker执行汇总；首次挂载新summary脚本到只读src中不存在的mountpoint失败，
改为rsync该新增脚本到专属src/scripts后成功，无host执行回退。
本机`build/phase4/topo-20261111/`同步JSON、guest、控制日志/WAL等；
较大的原始stats完整保留远端，本地未复制stats.txt，不冒称已全量同步。

本轮不改runner/应用/协议/O3，只新增只读拓扑汇总和本报告；未commit。
下一步优先级：

1. 有界定位 **8n optimized node5：2 requests / 1 publication** 的终态归属；保留FAIL，不放宽门禁。
2. 修P4统计输出限额与60s采样新鲜度，再针对性补观察证据；历史stats缺失不能事后恢复。
3. 独立值oracle、delivery identity与独立network/storage标定仍MISSING；即使责任闭合也只可
   `BLOCKED_EVIDENCE`，不启动5-seed或发布ROI/QPS。

## P4 node5 债务根因：有界诊断（2026-11-11）

**原始2tx FAIL完整保留，尚未闭合原失败reqId，未修协议、未放宽门禁。**
仅依次运行8n1s optimized的4tx、8tx、一次诊断二进制2tx，seed901、cross0和模型参数不变。
没有其他arm/seed/topology扩展；模拟始终单arm顺序执行。

### 4/8tx与身份run结果

证据根为 `R/logs/diag-node5-20261111/`；`node5-analysis.json`保存原失败hash、每节点责任、
新run结果、分集合诊断与wire身份，`original_failure_reqId=null`明确表示尚未取得。

|run|wall(s)|sim范围(ms)/node5(ms)|request/return/commit|责任结论|verdict|
|---|---:|---|---|---|---|
|原2tx（保留）|1962.360|5.184915–5.326124 / 5.248760078|16/16/16|node5 adapter 2请求/1publication|FAIL|
|tx4，原冻结binary|2300.939036|5.614600–5.770290 / 5.711039756|32/32/32|所有节点责任归零|BLOCKED_EVIDENCE|
|tx8，原冻结binary|3118.946714|6.789168–6.961690 / 6.890185244|64/64/64|node5归零；**node4**出现2请求/1publication|**FAIL**|
|identity-tx2，纯诊断binary|2033.426328|5.157816–5.336889 / 5.242143930|16/16/16|所有集合归零，未复现非零终态|BLOCKED_EVIDENCE|

所有新run的gem5/UBIO均自然退出0、global drain完成；所有节点事务数精确等于4/8/2，
WAL/ring/queue及其余责任门禁检查保留在各自`result.json`。原FAIL收据SHA256仍为
`569b4861b5759b5c9aa9c46825ed5ebeda77314b8fd3deb5d4f04fafc5ffa13e`，未重写。

tx8 node4最终tick **6940727752**：
`pending_requests=2, pending_publication=1, NODE-STATE pending=2`；
同次ORDER/HOME/UBCC/CPU均0，其他节点适配器均0。故“增加事务必然排空”不成立，
但“固定卡在node5/某笔事务”的假设已被反例否定。4tx通过不能覆盖原2tx或8tx失败。

实际4/8tx命令沿用上节相同Docker挂载、40CPU/48GiB/cpuset384–447、7200s/3600s、
60s诊断和512MiB/run限额；仅分别替换：

```text
container=p4-node5-4tx-20261111
--out /work/logs/diag-node5-20261111/tx4 --nodes 8 --arms optimized --jobs 1 --transactions 4
container=p4-node5-8tx-20261111
--out /work/logs/diag-node5-20261111/tx8 --nodes 8 --arms optimized --jobs 1 --transactions 8
```

### 集合与reqId：已知、推断和未证明的边界

原2tx可严格确认 `_inflightWritebackReqs.size()==1`（该字段直接打印为pending_publication），
`backend->outerPendingRequests()==0`（直接返回`_outerOrder.pending()`，同次ORDER=0）。
`_readyResponses`没有对应`EP-RESPONSIBILITY`，其他显式inflight read/HA/CPU均0。
剩余计数很像同一WritebackReq的 `_ordinaryRetries`，即一个wire事务被两份责任索引计算为2，
**但原日志未输出breakdown，不把“ordinary=1”推断冒充实测**，也不能排除未打印的callback索引。
原失败的精确reqId/home/PA不能从已截断的TRACE-PERF首500记录追补。

隔离诊断在`UBAdapter::printOrderState(final)`实际打印：
`_pendingAtomics/_ordinaryRetries/_readyResponses/_inflightReadReqs/_inflightWritebackReqs/`
`_inflightHAPermissionReqs/_pendingByReqId/backend->outerPendingRequests/exitResponsibilities`，
并逐pending项打印类型、reqId、home/PA/epoch/retry；全8节点都打印，而非只看node5。
身份run所有这些集合实测均0，因此没有“pending=reqId X”的命中，**不得声称已定位原失败精确集合与reqId**。

身份run node5的晚期writeback实际为 `kind=2 = InternalPublication`、home0:0，
不是带owner epoch的普通OwnerWriteback。三笔完整闭环如下：

|reqId|PA|gem5 node5 SEND tick|home0 SEND Resp wire tick|gem5 node5 RECV tick|
|---|---|---:|---:|---:|
|6052837899185946625|0x10011140|4721952000|4722441510|4722856510|
|6052837899185946626|0x10011500|4758304500|4758794010|4759209010|
|6052837899185946627|0x10011540|4870408500|4870898010|4871314010|

node5 exit/drain final tick **5242143930**；以上全部响应均在exit前到达，home0/local5的
UBIO日志都记录`gem5Done=0`，`success=1`。这只证明**本次诊断重跑**的node5→home0出版闭环，
不证明原失败是哪一笔，也没有“响应在原exit后到达”正证据。
原日志过滤器未保留POST-EXIT-DROP/TERMINATE；不将未见该行解释为未发生。

### 诊断构建、隔离与限制

所有源码修改只在远端P4私有副本：
`R/build/diag-node5/work/build/tigon/isolated/gem5/` 与其私有`modules/ubiomodule/ubio_main.cc`。
没有改本地P6树、Phase1/2、协议transition、请求处理、O3或退出行为。
gem5仅加`inform`分集合/身份输出；UBIO仅加有界`LogInfo`（每进程最多10000条、tick≥4e9、
只匹配node5 WritebackReq/Resp）以看home与本地收发。harness仅增加保留`P4-NODE5`行。
诊断源码patch与before副本、构建命令及hash保存在`build-evidence/`；诊断二进制仍在私有build目录。

```text
gem5-node5-diag.fast SHA256 29abbd93e775645b386d358e3237cc815045acb109c33fe43b218c67ec9914b1
ubio-diag            SHA256 aeab91d4c2c7c314c6090886a8e0b5679cf985233745555ea1a2304f87557cc0
```

构建全过程Docker `ubcc-dev:ubuntu20.04`。复制增量产物时首次排除了configure `.o`导致
`Can't find a working Python installation`，随后非root默认ccache报
`Failed to create directory /ccache/tmp: Permission denied`；补齐configure产物并设置
`CCACHE_DIR=/tmp/p4-ccache`后配置/对象编译通过。SCons多次返回0但未生成最终exe，
因此**没有把exit0当作构建完成**；从其展开的2073参数link argv，在Docker、ARM build目录内
显式执行同一g++链接，生成并校验100MiB产物，再运行诊断。临时SConscript输出/诊断target试验已还原；
构建失败/链接日志及`link-argv.json/link-objects.json`保留，不回退host。
仅构建可与单arm运行重叠，cpuset448–463；没有同时运行两个仿真arm。

### 根因判断与修复建议（尚未实施协议修复）

**判断：高度支持“P4退出quiescence/尾部在途时序问题”，不是固定node5事务死锁；
精确原始wire身份与晚到/丢弃因果仍未证明，根因未完全封闭。**
依据：业务/队列/WAL均完成，非零仅存在适配器尾部publication，4tx消失、8tx换node4，
一次身份2tx未再现；同seed下进程调度/日志开销会改变退出相位。

代码确认的生命周期缺口：

1. `sim_config.py`每个gem5在本节点最后thread退出后只执行本地`m5.drain()`，随即结束；
   没有跨节点一致性责任的最终quiescence barrier。
2. `UBAdapter`exit callback发送TERMINATE；UBIO置`gem5Done=true`后，对非homeRecovery的
   WritebackReq/WritebackResp走`POST-EXIT-DROP reason=local_cache_plane_exited`
   （`ubio_main.cc:5421–5431`）。这是**潜在的晚响应丢弃路径**，本次未捕获原reqId命中它。
3. `global_drained=true`不代表`UBAdapter::exitResponsibilities()==0`，原2tx/8tx是实际反例。

建议按以下顺序设计并单独验证，不以加事务数/固定sleep作“修复”：

- **配置/runner侧真正sim-time quiescence**：在TERMINATE前冻结新增guest工作，
  所有node仍继续泵消息，检查每node EPBackend+UBAdapter+HOME责任、输出队列归零，
  经跨节点两阶段barrier确认后再统一关闭。仅在host上延迟kill/等UBIO几秒无效：gem5已退出无法收响应。
- **guest barrier只能是第一步**：统一事务结束能减少某节点过早退出，但不能保证cache replacement/
  InternalPublication完成；必须在guest出口之后再检查协议责任，而非只加应用barrier。
- **UBIO drain若需调整**：把停止admission、尾部事务/响应排空、peer退出确认分阶段，
  不在仍有合法inflight身份时丢WritebackResp；要先获得匹配reqId与late-response证据，
  再按协议审查实施，不能直接删除POST-EXIT-DROP或强行清空集合。

本轮到此停止：没有自动多次重跑或扩大矩阵。下一步最小实验是针对原退出相位，
保留诊断binary的final breakdown并在受控退出边界继续泵到全局责任零，比较同一身份的晚到响应；
这属于新的配置/生命周期实验，需要明确区分诊断与修复，原FAIL永久保留。

最终`node5-analysis.json`记录`active_simulator_children=[]`；3个新运行容器均已退出，
无本地P5/P6资源修改、无commit。独立值oracle/delivery/标定和8n后段stats截断限制仍保留，
BLOCKED_EVIDENCE不是P4验收PASS。

## P4 sim-time quiescence 生命周期修复与回归（2026-11-11续）

本节实施退出生命周期修复，**不改变Phase1/2、MySQL、O3 pipeline、coherence transition或
UBIO POST-EXIT-DROP分支，不清空责任集合**。原始2tx/8tx FAIL和前述所有证据永久保留。

### 修改范围与算法

- `configs/phase4/application_se.py`：仅在P4内存中的Tigon配置副本，用P4后guest生命周期管理
  替换原“本地drain后立即退出”；原Tigon/Phase2源文件不改。
- `configs/phase4/quiescence.py`：成功guest最后thread退出后，先真实local drain，
  发布该node guest-exit tick；随后**继续m5.simulate**，原UBAdapter clock pump保持活跃，
  让晚到请求/响应和EPSNF回调按模拟时间正常处理，不在host睡眠中虚构完成。
- 所有peer guest已退出后，选定由其最大drained tick计算的同一aligned sim-time cut；
  每5us共同前进、对齐停下，读取所有node的EPBackend+UBAdapter真实exitResponsibilities、
  所有Home/transport状态、network pending FIFO。连续两个cut全部零才允许最后drain和退出。
  固定5us是**观察间隔与保守传播窗口**，不是“等够时间就PASS”：任何cut非零或缺证都会重置clean计数。
- host共享文件只传控制/证据，不传应用消息、不改变sim tick/数据；节点在同一cut等待其他peer文件，
  不提前TERMINATE。每cut host等待120s仅安全上界；10ms模拟post-guest上界、7200s总wall仍fail-closed。
- 最后真实drain可能处理CPU lifecycle事件而推进tick，因此记录其实际增量，再核对全peer新责任仍0、
  仍在5us检查窗口内，最后统一允许退出。不存在强制把global_drained或pending置零。

隔离P4 gem5树（沿用此前私有copy）仅加两个只读C符号：
`p4QuiescencePending/p4BackendResponsibilities`，调用已存在的`exitResponsibilities()`；
不改变请求/响应处理、transition或退出callback。保留全节点breakdown/reqId诊断。
隔离UBIO/networksim只加`P4_QUIESCENCE_DIR`启用的read-only JSON责任观察器：
Home真实snapshot、MetaRNF/data/deferred/reliable输出、network FIFO。没有删除drop路径或改admission。
当前只支持本次冻结1socket、UBCC optimized；HA没有提供对应Home snapshot，会缺证失败，
不声称本节已验收ha-vi或2socket。

`scripts/phase4_baseline.py`新增`--quiescence`，必须同时获得真实`quiescence.json`和drain交叉收据，
原`adapter_zero`不变。多阶段drain合同允许实际calls≥2，且必须与quiescence记录一致；
旧非quiescence模式仍严格calls=1。最终增强版另要求NODE-STATE pending=0。
新增`test_phase4_quiescence.py`6项测试（缺证、endpoint debt、Home/network debt、stale/misaligned cut、
多阶段drain正/负例）；原10项runner测试仍通过。所有测试在指定Docker。

### 冻结二进制与证据

```text
gem5-quiescence.fast  c1f451fa301c048e38046e458e0e652d66664c11d3265b559389058abf86f45e
ubio-quiescence       7e9b3eb8a60ca130f3cdc3894aa272e5785be66bccac108de01fae2a340e8ecb
networksim-quiescence 353c33263fb6fdb52b2d11a5cc47d02a54d379dfb8b8e906206c5c72a3db3313
guest ELF不变        8bd74655002de443ca7f9401b36defd663e503d7c79cffeedf5a43cbcdcd1afc
```

源码补丁、before、最终hash、展开link argv和命令保存于
`R/logs/fix-quiescence-20261111/build-evidence/`，实际产物在
`R/build/diag-node5/work/quiescence-build/`。构建/链接全在远端指定Docker，cpuset448–463；
本地P5/P6不动。构建失败（private SimObject registry不可访问、C符号linkage、network panic helper）
均保留日志，改用public find、同C linkage和本地fatal文件检查后重新构建，不回退host。

运行均8n optimized单arm、seed901，顺序2tx→8tx→4tx→2n2tx→1n2tx；
cpuset384–447、quota40、RAM48GiB、pids256、7200s总wall、3600s零请求stop、
reserve40GiB、512MiB/run/32MiB文件上限。不跑5-seed、不发布ROI/QPS。
模型/启动参数与前节相同，仅只读覆盖三条新binary、P4 config/harness，并增加`--quiescence`。

### 开发失败保留，不能覆盖或倒填PASS

1. `8n-tx2/`：2269.141s、16/16/16事务，所有终态pending归零，但新增的
   “最后drain不能推进任何tick”断言失败（实际推进220320ticks且仍零）；gem5 exit1，原结果FAIL保留。
   修复该**错误生命周期断言**，不改任何责任零门禁。
2. `8n-tx2-v2/`：2349.373s、16/16/16，全部gem5/UBIO自然退出0，所有节点在
   **5510000000tick**完成零责任quiescence；原runner仍用calls=1，实际两次drain，
   所以原result写FAIL（仅global_drain=false），文件不改写。
   `quiescence-audit.json`以新多阶段交叉合同独立复核为lifecycle_passed=true、BLOCKED_EVIDENCE；
   它附原result SHA，明确是重审不是原始PASS。为免只依赖重审，另启动`8n-tx2-final/`作最终合同实跑。

### 已完成回归

|配置|wall(s)|所有节点最终sim(ms)|request/return/commit|功能/生命周期|验收|
|---|---:|---:|---|---|---|
|8n optimized 8tx|3856.846919|6.925000000|64/64/64|全true|BLOCKED_EVIDENCE|
|8n optimized 4tx|2732.146110|5.785229120|32/32/32|全true|BLOCKED_EVIDENCE|
|2n1s optimized 2tx|504.674592|4.445000000|4/4/4|全true|BLOCKED_EVIDENCE|
|1n1s optimized 2tx|295.390689|4.235000000|2/2/2|全true|BLOCKED_EVIDENCE|

每节点最终exitResponsibilities=0、writebacks/ordinary/ready/pendingByReqId等breakdown均0；
ORDER/EP/UBCC/HOME/CPU责任全零，gem5/UBIO自然退出0，ring head=tail/count=ready=0、queue empty，
真实global drain完成。全peer最终tick对齐，不再是node5较早关闭端点。
这些run均未观察到POST-EXIT-DROP；脚本按原`P4-NODE5`标签保留pending身份，不更改业务身份。
8tx WAL/node为`[44340,39195,45369,35079,48456,37137,40224,45369]`B；
4tx为`[24737,21650,23708,13418,22679,21650,17534,21650]`B；
2n=`[14421,11334]`B，1n=`[14406]`B，全部真实非空。
独立值oracle/delivery/标定仍缺，所有`passed=false`，不把lifecycle通过扩张为P4完整PASS。

### 最终原失败配置2tx复测封账

`8n-tx2-final/8n1s-optimized-s901/`实跑结果：**功能/退出quiescence门禁全部通过**，
原始result直接为`BLOCKED_EVIDENCE`，不再依赖对旧calls合同的重审。

|配置|wall(s)|全8节点最终sim(ms)|requests/returns/commits|退出/责任|
|---|---:|---:|---|---|
|8n optimized 2tx final|2412.219244|5.430000000|16/16/16|gem5/UBIO全0、全部pending=0|

node5 guest exit tick=5306796000，但并未立即TERMINATE；它继续服务到全局
cut5425000000与5430000000的两次clean共识，真实结束tick=**5430000000**，
post-guest增加123204000ticks（123.204us）。此时全8节点的
`_inflightWritebackReqs/_ordinaryRetries/_readyResponses/_pendingByReqId/backend outer`等全部0，
Home及network pending也全0；`quiescence.json.passed=true`、drain calls=2且真实global_drained=true。
所有node最终sim完全相同，不再让node5早于peer结束。
WAL各节点与原2tx一致非空，ring/queue/drain全部通过，POST-EXIT-DROP=0。

最终`quiescence-audit.json`保留**7次run收据**：
首次实现断言FAIL、calls旧合同FAIL（单独重审lifecycle通过）、最终2tx及8tx/4tx/2n/1n功能/生命周期通过。
每条都有原result SHA与当次artifact SHA；不修改原FAIL，也不把重审结果写回原run。
`active_simulator_children=[]`，所有P4修复模拟容器已退出；network作为持续服务由runner最终停止，
gem5/UBIO全部自然退出0。

本轮最终源码入口：

```text
configs/phase4/application_se.py    8afe6377cf4a00ad8143d6fbb9c26472cc1a6c27c43e893436193dcf74a9abef
configs/phase4/quiescence.py        30f57d14210ee3c22e0480a873a775e37010e1c6aa28c4f05bec362ee8ea0330
scripts/phase4_baseline.py          f2c39a596418d76b9eb4f5129d126cb07062b5cc026d1efd9cc5ad3cf56a074f
scripts/phase4_quiescence_audit.py   848efd2e53b327699059f9353c1112951f937ac053511d7842101e635e654447
```

runner在最后真实模拟后另增加冻结quiescence源码副本与NODE pending=0显式门禁；
当次实际运行版本由各campaign/launch artifacts独立记录，不能用上面的最终hash倒称原run使用它。
新旧门禁在同一独立audit里交叉验证，最新增量不改变sim行为；没有回写任何历史SHA。

证据均在用户指定`R/logs/fix-quiescence-20261111/`：
`quiescence-audit.json`、`build-evidence/`、每节点`quiescence.json/drain.json`，
每run`quiescence-ipc/{guest,cut,observe,final}-*.json`及原始logs/launch/result。
本机同步到`build/phase4/fix-quiescence-20261111/`，原始大stats仍完整保留远端。

可复测命令（使用本节已记录的三binary覆盖、P4 configs覆盖和同一资源参数）：

```text
python3 scripts/phase4_baseline.py --out /work/logs/fix-quiescence-20261111/<fresh-run> \
  --nodes 8 --arms optimized --jobs 1 --transactions 2 --seed 901 \
  --timeout 7200 --no-request-stop 3600 --diagnostic-sec 60 --reserve-mib 40960 --quiescence
```

**剩余边界**：这是冻结1socket/optimized功能负载的生命周期修复和正/负门禁证据，
不是所有拓扑/故障/无界负载的形式证明。HA Home观察尚未适配；双socket路径、故障注入未跑。
Home/network是读状态证据，不新增消息、不改变协议，采用两次aligned cut及有界传播窗口；
额外统计writer的32MiB截断仍会使后段insts不可用，本节不把旧insts当最终性能数据。
未做“撤掉修复重放同一线身份”的严格因果A/B；原错误reqId仍未补获，
但本次TERMINATE前的真实全节点责任零与不提前退出是直接收据，不由重跑次数推断。
不运行5-seed或ROI/QPS；下一步补独立值oracle/delivery/标定，并在扩大arm/socket支持前完善对应Home证据。

## 修复后全三臂回归：1/2/8n1s九格（2026-11-11续）

**九格功能/生命周期均通过，仍为9 BLOCKED_EVIDENCE、0完整验收PASS。**
按用户要求新增8n vanilla、8n HA、2n三臂、1n三臂；8n optimized复用前节
`fix-quiescence-20261111/8n-tx2-final/`的修复后收据，不伪称本轮重新执行它。
原始协议债务FAIL和所有开发FAIL永久保留，无5-seed、无ROI/QPS、无commit。

### 本轮适配与冻结身份

原quiescence仅能核对UBCC Home。本轮给私有P4 UBIO**只读观察器**增加HA的
`HAController::responsibilitySnapshot`、HA request/output队列和DSM data pending，
`home_zero()`按真实`home_kind=1`检查HA自己的字段。
没有把HA不存在的H64/ResidentDir字段伪造为0；HA缺字段、非零install/persistence/output均拒绝。
gem5及networksim不变，退出算法与两次aligned-cut零责任门禁不变。

```text
gem5-quiescence.fast      c1f451fa301c048e38046e458e0e652d66664c11d3265b559389058abf86f45e
networksim-quiescence     353c33263fb6fdb52b2d11a5cc47d02a54d379dfb8b8e906206c5c72a3db3313
UBIO新只读HA观察版本      1455bbc19788af23c0d4456a388942d17f1b5fdb00898cb514888043a1baf51f
quiescence.py（HA schema）1705e066da23c600e0cc44cf4da40b425775906da54c03da9d4f8cd443eeae0c
runner最终目录计数修正    5a4d8c9dbe5e24b564593cb3637c25ca820a5f2bb576203ece466af8d473f821
```

前节8n optimized收据使用旧只读UBIO观察版本；协议代码/HA之外的生命周期算法相同，
但**不是完全相同二进制SHA的一次九格campaign**。各run artifacts如实记录，九格汇总显式引用旧路径。
本次新增八格共用新HA观察UBIO与同一gem5；8n HA重试仅runner目录资源统计有下述修正。
`build-evidence/build.json`、`ubio_main.cc.patch`提供唯一新增观察器改动。
7项quiescence测试、11项runner测试在Docker通过（包括HA缺字段/队列债务负例、rename竞态负例）。

### 执行顺序、资源和新增失败

初始容器`p4-quiescence-all-20261111`依次执行：

```text
--out /work/logs/fix-quiescence-all-20261111/8n-additional --nodes 8 --arms vanilla,ha-vi
--out /work/logs/fix-quiescence-all-20261111/small --nodes 2,1 --arms vanilla,optimized,ha-vi
共同：--jobs 1 --transactions 2 --seed 901 --timeout 7200 --no-request-stop 3600
      --diagnostic-sec 60 --reserve-mib 40960 --quiescence
```

其余Docker参数沿用前节：镜像`ubcc-dev:ubuntu20.04`、cpuset384–447、quota40CPU、RAM48GiB、
pids256、network=none、日志4MiB×1、只读source/build挂载和P4 configs/binary覆盖；
`evidence/quiescence-all/`保存执行harness/config副本。所有仿真单arm单任务，无多arm重叠。

**8n HA初次失败保留**：226.864281s时仅资源统计扫描遇到
`FileNotFoundError: .../quiescence-ipc/home-7.json.tmp`，0请求。原因是observer原子rename
与`rglob→is_file→stat`之间的TOCTOU，不是HA协议失败/死锁。
修正`directory_bytes()`仅跳过统计期间已经rename消失的文件名；不忽略真实日志/收据缺失，
不改变512MiB水位或责任门禁。`test_directory_atomic_rename_race`验证稳定文件仍计入总量。
旧FAIL结果及SHA保存在`8n-additional/8n1s-ha-vi-s901/result.json`，未改写。
小拓扑顺序完成后，才以容器`p4-quiescence-all-ha8-retry-20261111`单独重跑8n HA，
仅替换新runner覆盖与out=`8n-ha-retry`；seed、guest、模型及simulator/binary不变。
因此实际顺序含一次资源工具失败重试，明确没有假称首轮全通过。

### 九格结果表（每worker恰好2事务）

sim为最终quiescence后精确模拟时长；同一run所有节点对齐退出，故一个值代表全部node。

|拓扑|arm|wall(s)|sim(ms)/node|request/return/commit|功能/生命周期|最终状态|
|---|---|---:|---:|---|---|---|
|8n1s|vanilla|2394.287651|5.350000|16/16/16|通过|BLOCKED_EVIDENCE|
|8n1s|optimized（前节修复收据）|2412.219244|5.430000|16/16/16|通过|BLOCKED_EVIDENCE|
|8n1s|ha-vi（重试）|3560.374095|9.315000|16/16/16|通过|BLOCKED_EVIDENCE|
|2n1s|vanilla|513.240614|4.445000|4/4/4|通过|BLOCKED_EVIDENCE|
|2n1s|optimized|505.702607|4.450000|4/4/4|通过|BLOCKED_EVIDENCE|
|2n1s|ha-vi|549.930419|5.580000|4/4/4|通过|BLOCKED_EVIDENCE|
|1n1s|vanilla|298.449865|4.240000|2/2/2|通过|BLOCKED_EVIDENCE|
|1n1s|optimized|302.424725|4.235000|2/2/2|通过|BLOCKED_EVIDENCE|
|1n1s|ha-vi|308.694512|4.590000|2/2/2|通过|BLOCKED_EVIDENCE|

每格直接核对（详细字段在`nine-cell-summary.json`逐node保留）：

- gem5与UBIO每节点自然退出0，原guest退出code0；network持续服务在最终结束后停止，不冒充自然退出0。
- 全node的quiescence均为连续两次clean aligned-cut，真实UBAdapter/EPBackend/Home/output/network
  责任均0，final peer pending=0；breakdown包含ordinary/writeback/ready/pendingByReqId等实际集合。
- ORDER/EP/CPU/HOME/UBCC（HA为HA controller snapshot）责任门禁全部true；无跳过HA责任检查。
- 所有ring head=tail、count=ready=0，queue empty；global drain真实完成且多阶段calls交叉核对true。
- WAL/node：8n每臂`[14421,11334,11334,4131,11334,10305,6189,11334]`B；
  2n每臂`[14421,11334]`B，1n每臂`[14406]`B。
- 按拓扑逐节点三臂输入trace相同，`three_arm_input_equal=true`；九格`arm_receipts_match=true`。
- 独立audit中无POST-EXIT-DROP，`active_simulator_children=[]`；没有把tick增长当协议闭合。

### 交付路径与剩余边界

远端根：`R/logs/fix-quiescence-all-20261111/`：

```text
nine-cell-summary.json          # 九格索引、每node原result SHA、退出/责任/WAL/ring/drain
quiescence-audit.json            # 本轮八格+资源竞态FAIL；不覆盖历史result
build-evidence/                 # HA只读观察器patch和build命令/SHA
8n-additional/                  # vanilla通过、HA首轮工具FAIL
8n-ha-retry/                    # HA真实功能/生命周期通过
small/                         # 2n/1n三臂逐项收据
```

本机副本`build/phase4/fix-quiescence-all-20261111/`含JSON、guest/WAL/控制日志；
原始大stats仍远端保留。汇总脚本`scripts/phase4_quiescence_all_summary.py`不改原始verdict，
`all_functional_lifecycle_checks=true`但顶层`passed=false`。

**范围更新**：HA/单socket现在有1/2/8节点正回归及真实HA责任门禁证据，不再标“HA完全未验证”；
**双socket仍未验证**，当前查询路径/receipt命名仅冻结单socket，不宣称可直接用于2socket。
还未覆盖fault injection/长负载，8n全量stats在32MiB截断后指令数仍过期，不能用于ROI/QPS。
独立值oracle、应用delivery时序和独立标定仍MISSING；这九格是功能/生命周期基线，不是性能或完整正确性验收。
下一步应补上述独立证据、紧凑统计writer，再考虑扩大arm/socket/seed，不能以本轮通过清除原FAIL历史。
