# P5 local 8-node extension

## 结论

本地 `p5-se-20261109` 上完成了 P5 的 8 节点扩展：

- **8n CHI/UBIO/DSM probe：PASS**，41.146s
- **8n 真实 ARM MySQL `--version`：PASS**，743.156s
- **8n 完整 MySQL prepare：FAIL / 未完成**，不是协议 PASS

8n prepare 在 2 contexts/node 下失败：

```text
Can't create thread to handle bootstrap (errno: 11)
Data Dictionary initialization failed.
```

节点 0/1/7 的 `runN/nN/server-prepare.err` 都是同一错误；说明是本地 context/线程资源不足，
不是 UBCC 责任归零或 CHI 协议判定。运行在保留日志后人工停止，没有生成 `result.json`，
也没有把它计入 SQL/XA 验收。

## 成功项

|项目|结果|wall|
|---|---|---:|
|8n probe|PASS，8 gem5 + 8 UBIO + network 全部 exit 0|41.146s|
|8n version|PASS，8 节点真实 mysqld 8.0.46|743.156s|

证据：

- `build/mysql_dsm/p5ext-8n-probe-20261129/result.json`
- `build/mysql_dsm/p5ext-8n-version-20261129/result.json`

## 失败项

- 目录：`build/mysql_dsm/p5ext-8n-prepare-20261129/`
- 配置：`--nodes 8 --mode prepare --contexts 2`
- 失败：`run*/n*/server-prepare.err` 的 `EAGAIN` / Data Dictionary initialization failed
- 没有 `result.json`；`FAILURE.json` 记录人工停止、错误、cpuset 和成功项
- 运行中把容器 cpuset 从 0–11 扩到 0–31，仍未改变 bootstrap 失败结论

这说明在当前本地 32 核/2 contexts per node 的资源下，不能完成 8n 完整 MySQL prepare。
若继续做 8n SQL/XA，需要至少提高每节点 context 数，或在专用大核数主机上运行；本轮不伪造 PASS。

## 磁盘处理

运行期间本地磁盘接近满，已用 `gzip -1` 压缩旧的
`build/mysql_dsm/o3full2/node{0,1}/stats.txt`（保留 `.gz`，原内容不变），
释放空间后继续保留 P5 证据。该操作不影响 P5/P6 逻辑结论。

## 范围

- 未修改 P5 协议、MySQL 二进制、P6 barrier 或 O3 pipeline；
- 未 commit/push/reset/checkout；
- 8n probe/version 是扩展 PASS；8n SQL prepare 仍是未完成项。

## 远端 8n 重试（node-6）

同步了 P5 的 `apps/mysql_dsm`、`gem5/configs`、`configs/phase3`、MySQL rootfs、
`gem5-chi.fast`、`mysql_dsm.chi.arm`、`chi_probe.arm`、`networksim`、`ubio` 和
`1n-final/n0/data` 到：

```text
/mnt/data-xfs/cgc/cc-ep-remote/p5-8n-20261129
```

远端结果：

|项目|结果|wall|
|---|---|---:|
|8n probe|**PASS**|25.157s|
|8n version（真实 mysqld 8.0.46）|**PASS**|338.441s|
|8n prepare, contexts=2|**FAIL**|mysqld bootstrap `EAGAIN`|
|8n prepare, contexts=8|**FAIL**|InnoDB 初始化后 `std::system_error: Resource temporarily unavailable`|
|8n prepare, contexts=48|未完成，人工停止|10 分钟后 tick 仅 4.2e9，预计不可接受|

远端 8n prepare 没有被记为 PASS。它暴露的是本地/远端 P5 在 8 节点下
MySQL 线程/context 资源不足，而不是 UBCC 责任或 CHI 协议回归：
probe 和 version 均 PASS，prepare 的失败点在 mysqld bootstrap/InnoDB 线程创建。

远端证据：

- `/mnt/data-xfs/cgc/cc-ep-remote/p5-8n-20261129/build/mysql_dsm/p5ext-8n-probe-20261129/result.json`
- `/mnt/data-xfs/cgc/cc-ep-remote/p5-8n-20261129/build/mysql_dsm/p5ext-8n-version-20261129/result.json`
- `/mnt/data-xfs/cgc/cc-ep-remote/p5-8n-20261129/build/mysql_dsm/p5ext-8n-prepare-20261129-r2/`
  （contexts=8，无 result.json，保留 server-prepare.err）
- `/mnt/data-xfs/cgc/cc-ep-remote/p5-8n-20261129/build/mysql_dsm/p5ext-8n-prepare-20261129-r3/`
  （contexts=48，人工停止，无 result.json）

结论：**P5 8n probe/version 在远端 PASS；P5 8n SQL prepare 仍未完成，不能算扩展验收通过。**
需要更多 context 或专门调整 MySQL 启动线程/资源预算后才能重试。
