# P5 4n shutdown 诊断（非验收）

`build/mysql_dsm/p5ext-4n-fix1-a-20261129` 已被外部停止。`--timeout` 在原模式只写 checkpoint，不会杀进程。不能把截断的 gzip、缺少 EXIT 和 result 当作死锁证据或成功证据。

`chi_config.py` 把最后一个 context（47）给 client。按 `P5-CHI COMPLETE` 的客体时间减掉 10^18 ns，再与 `LLSC-LIFECYCLE event=halt` 比较，四个客户端在 19.047、18.9255、18.9845、18.879 µs 后已 halt。2n `o3full2` 对照为 18.665、18.746 µs。注意不能按 `cpu=47` 搜索，它对应 context 23。

4n 关库期间，各节点依次有 19 个服务端 context halt，最后一组是 12–15、1、16，约 1.486–1.488 s。成功 2n 的前 19 个 context 集合相同；其后 context 5 在 1.557756/1.575724 s halt，最后 context 0 在 1.665492/1.683499 s halt。4n 截断时仍有 16 KiB pwrite64 和 fsync 成功返回，最后记录约 1.5586 s。4n 从 COMPLETE 到截断仅约 746 ms；2n 实测至 Shutdown complete 为 838/856 ms。未证明服务端某线程死锁，不能从 context 号猜具体 InnoDB 函数。不要绕过 mysql_close 或改变刷盘策略。

## 复现与取证

在 node-6 `/mnt/data-xfs/cgc/cc-ep-remote/p5-8n-20261129` 下执行。已上传的独立 guest、脚本及 `fix1.json` 在 `build/mysql_dsm/shutdown-diag-1213`。本地同目录有两份对照 JSON。以下只读分析不需要重跑仿真：

```sh
d=build/mysql_dsm/shutdown-diag-1213
docker run --rm -v "$PWD/build/mysql_dsm:/m:ro" ubcc-dev:ubuntu20.04 python3 /m/shutdown-diag-1213/chi_shutdown.py /m/p5ext-4n-fix1-a-20261129
```

首次探针容器 `p5-shutdown-diag-1213`，输出 `t4`。检查 `docker logs p5-shutdown-diag-1213` 与 `$d/t4/result.json`；不要在原目录重复启动。以下为另一次运行命令：

```sh
d=build/mysql_dsm/shutdown-diag-1213
docker run --name p5-shutdown-diag-1213-r2 --cpuset-cpus=384-399 -u "$(id -u):$(id -g)" \
 -v "$PWD:/work:ro" -v "$PWD/$d:/work/$d" \
 -v "$PWD/$d/run_chi.py:/work/apps/mysql_dsm/run_chi.py:ro" \
 -v "$PWD/$d/chi_config.py:/work/apps/mysql_dsm/chi_config.py:ro" \
 -v "$PWD/$d/chi_workload.hh:/work/apps/mysql_dsm/chi_workload.hh:ro" \
 -w /work ubcc-dev:ubuntu20.04 python3 -B apps/mysql_dsm/run_chi.py \
 --nodes 4 --mode shutdown-probe --contexts 40 --cpu timing --sync-ps 150000 \
 --timeout 21600 --gem5 gem5/build/ARM/gem5.opt --binary "$d/shutdown.arm" --out "$d/t4-r2"
```

该模式不建业务表、不启用代理、DSM barrier 或 XA，不产生 prepare 凭据。仅探针在预算耗尽时结束。Timing/40/150ns 与生产 O3/48/2.5ns 不等价；启动 mysqld 本身占用的仿真时间不可忽略。即使探针通过也仍需完整 4n 验收。
