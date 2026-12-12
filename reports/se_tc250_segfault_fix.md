# TC250 SIGSEGV 定位与修复

## 根因与改动

- gdb 实测：`Sequencer::seInvalidateReservation(this=0x0, address=402915328)`，`Sequencer.cc:553`。
- 调用链：`Cache_Controller::Profile_Eviction` → `clearSEMonitor` → 空 Sequencer。
- 根因：`gem5/src/mem/ruby/protocol/chi/CHI-cache-funcs.sm:1364` 的旧条件 `is_HN == false` 包含没有 Sequencer 的私有 L2。不是 EPBackend M5 queue。
- 将条件改为现有 CPU-facing 属性 `accepts_cpu_requests`。L2 通过正常 snoop 路径使 L1 清除 reservation；不依赖 `send_evictions`。Sequencer 内原有 `EP_SE_PRIMITIVES` 开关不变。
- 本任务只改该 SLICC 文件及本报告，未改 workload、队列和校验器。

## 复现命令（修复前二进制）

`/tmp/opencode/se-gdb.sh` 内容：

```bash
#!/bin/bash
exec gdb -q -batch -ex 'set pagination off' -ex run -ex 'thread apply all bt full' --args /mnt/data2/cgc/cc-ep/build/ARM/gem5.opt "$@"
```

```bash
docker run -d --name se250-debug --cap-add SYS_PTRACE --security-opt seccomp=unconfined \
  -v /tmp/opencode:/debug -v /mnt/data2/cgc/cc-ep:/mnt/data2/cgc/cc-ep \
  -w /mnt/data2/cgc/cc-ep ubcc-dev:ubuntu20.04 bash -lc '
  chmod +x /debug/se-gdb.sh
  export GEM5_BIN=/debug/se-gdb.sh EP_SE_PRIMITIVES=1 E2E_RUN_ID=se250_gdb
  export LOG_BASE=$PWD/logs/se250_gdb TIMEOUT_SEC=90
  bash tests/e2e/run_multi.sh --2n1s 250 > logs/se250_gdb_runner.log 2>&1'
```

完整栈：`logs/se250_gdb/gem5_tc250_node0/stdout.log:40-125`。取栈后已停止调试容器。

## 构建与回归命令

```bash
docker run -d --name se250-fix-build \
  -v /mnt/data2/cgc/cc-ep:/mnt/data2/cgc/cc-ep -w /mnt/data2/cgc/cc-ep \
  ubcc-dev:ubuntu20.04 bash -lc \
  'scons -C gem5 "$PWD/build/ARM/gem5.opt" -j16 > logs/se250-fix-build.log 2>&1'
docker wait se250-fix-build

docker run -d --name se250-fixed-tests \
  -v /mnt/data2/cgc/cc-ep:/mnt/data2/cgc/cc-ep -w /mnt/data2/cgc/cc-ep \
  ubcc-dev:ubuntu20.04 bash -lc '
  export GEM5_BIN=$PWD/build/ARM/gem5.opt TIMEOUT_SEC=600
  for spec in ubcc:250:1 ubcc:249:1 ubcc:253:1 ha-vi:249:1 ubcc:2:0 ha-vi:2:0; do
    (
      IFS=: read -r profile tc flag <<< "$spec"
      export EP_SE_PRIMITIVES=$flag EP_HA_PROFILE=$profile E2E_RUN_ID=sefix_${profile}_${tc}_${flag}
      export LOG_BASE=$PWD/logs/$E2E_RUN_ID
      bash tests/e2e/run_multi.sh --2n1s "$tc" > logs/${E2E_RUN_ID}_runner.log 2>&1
    ) &
  done
  wait'
docker wait se250-fixed-tests
```

并行外层 `wait` 不汇总各项失败；下面结果取自独立 runner/verifier 日志。

| 协议 | TC | EP_SE_PRIMITIVES | 结果 |
|---|---|---|---|
| UBCC | 250 | 1 | FAIL/TIMEOUT，600 秒预算；node0/node1 均 143，不再 SIGSEGV |
| UBCC | 249 | 1 | PASS，100000 轮 |
| UBCC | 253 | 1 | PASS，100000 轮 |
| HA-vi | 249 | 1 | PASS，100000 轮 |
| UBCC | 2 | 0 | PASS |
| HA-vi | 2 | 0 | PASS |

日志：`logs/sefix_<profile>_<tc>_<flag>_runner.log` 及同名前缀目录。
TC250 超时前 ready 行发布 `w0=0xd59`（3417），epoch 持续推进，未完成 100000 轮验收；不宣称 TC250 通过。

构建成功，SHA256：`466ab1d36f05a10f6235a10e0b084555db668fef68da838a48553f401f257020`。
Docker 内 `python3 -m unittest discover -s tests/e2e -p test_se_primitives_verify.py -v`：3/3 PASS。
未跑完整 Phase-1，未 commit/push。
