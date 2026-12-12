# 93 项 smoke 清理、归档与高并行恢复（2026-11-02）

- 协议修复：已有 ClearResp stamp 保留修复已确认，原 ReadReq 退休后的 controller 正反例通过。
- 一次 gem5＋ubio Docker 合并构建 PASS；构建过程 source_unchanged=true。
- 严格 verifier、scope、terminal、EOF、cycle 和 TEST-ONLY gate 全部保留。
- 未执行 Git commit/push，未运行 full609。

## 构建 SHA256
```
1b05ad6d567e92a7ef049a6537d3ef1005173c0c0dd51f7258c77574730f30be  build/ARM/gem5.opt
ee203c5f325fd320f328bf5e009556887f6c05619772e5bc6a071719a8bd1a13  build/bin/barrier_manager
94f3e65cb2ce20257611eab1cff2b4f80d7ef70e10b1a0f5af2ec6367d401b89  build/bin/networksim
3d690155935bd57a9a594c78494470e2cce622d9a2b272118f36dd4c07ba308c  build/bin/ubio
```

## 清理与归档
- 清单先于归档生成：`reports/storage-cleanup-20261102/manifest.json` / `manifest.tsv`。
- 清理状态：PASS；审计实际释放 503803023360 字节（旧日志＋TC，已扣归档和收据占用）。
- 历史 PASS 另删除 4363796941 逻辑字节原始输出（不混入实际块释放审计）。
- TC 归档：1292 文件，37847109948 → 13777952673 字节。
- 所有 reports、summary、verdict、results.tsv/json 及最新各类结果保留。
- PASS 仅保留 summary.json＋verdict.json；严格 verifier 输出及身份/关闭收据嵌入 verdict。
- 非 PASS 原日志和证据 zstd 无损归档，解压 SHA256/字节数验证后才删除原件。
- 旧中止任务的截断 gzip 保留原字节归档，不修补 EOF，不重判为 PASS。

|目录|清单原始字节|处理|
|---|---:|---|
|b-fix-m1m2-r2-20260927|121299836453|无损压缩；结构化结果保留|
|patch-combo-20261029|120126429601|无损压缩；结构化结果保留|
|pristine-o3-ubcc-20261029|7454868853|无损压缩；结构化结果保留|
|results|24529772870|无损压缩；结构化结果保留|
|se-phase1|157584891919|无损压缩；结构化结果保留|
|tc254264-single-o3-20261029|20529954621|无损压缩；结构化结果保留|
|upgrade-orphan-fix-20261030T1202Z|43613086779|无损压缩；结构化结果保留|
|v6-m3-20261014|14934810578|无损压缩；结构化结果保留|

## 并行与磁盘
- slots=464，jobs=76，checker-jobs=32；Docker CPU quota=448；watchdog=5s/120s。
- 峰值活动项 51，峰值槽 463。
- 调整后实测忙核平均 452.77，范围 442.87–459.70；调整前峰值 504.69。
- 峰值 output/build-runs 字节 11005317947；文件系统峰值已用 7794749022208。

## 当前 smoke
- 跳过历史 strict PASS：31；总集合 93。
- 当前计数：{"PASS": 33}；本轮新完成 2。
- 完整 smoke gate：未全通过。
- 真实 FAIL 自动停止准入和活动项；任何 ERROR/TIMEOUT/NOT_RUN/STOPPED 都不算 PASS。
- 远端输出：`/mnt/data-xfs/cgc/cc-ep-remote/remaining-design-smoke-20261101/logs/remaining-design-smoke-resume-20261102`。
