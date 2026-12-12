# SE Phase 1 实施状态（部分交付）

## 已实现

新功能开关为 `EP_SE_PRIMITIVES=1`，未设置时保留原路径。

- Sequencer：新 LL 替换旧 reservation；SC 成败均消费 reservation；drain
  开始及恢复清 reservation，draining 中到达的 LL 不重新建立 reservation。
- CHI eviction 通知独立清 reservation，不再依赖 CPU 的 send_evictions 订阅。
- HA 读权限入口允许 Load_Linked，避免把 LL 当成非法普通读类型。
- UBAdapter：普通发送不得绕过已有可靠队列；队首重试使用 raw transport。
  这是发送边界的排队修复，不是完整的同地址提交顺序保证。
- TC249：无干扰 LDXR/STXR；TC253：两条 exclusive 指令之间插入无关地址读。
  每项固定默认 100000 轮，不使用随机输入；小于 100000 的编译配置被拒绝。
  校验结果、成功次数、最终值、参与节点及完成标记。
- runner 支持 GEM5_BIN 指定本次构建产物，默认路径不变。

## Docker 验证

所有构建、编译、单元测试和模拟均在 `ubcc-dev:ubuntu20.04` 内执行。

```sh
docker run --rm -v /mnt/data2/cgc/cc-ep:/mnt/data2/cgc/cc-ep \
  -w /mnt/data2/cgc/cc-ep ubcc-dev:ubuntu20.04 bash -lc '
  scons -C gem5 /mnt/data2/cgc/cc-ep/build/ARM/gem5.opt -j16
  python3 -m unittest discover -s tests/e2e -p test_se_primitives_verify.py -v
  GEM5_BIN=$PWD/build/ARM/gem5.opt EP_SE_PRIMITIVES=1 \
    TIMEOUT_SEC=180 bash tests/e2e/run_multi.sh --2n1s 249 253'
```

单 TC 将最后的 `249 253` 改为 `249`。HA 加 `EP_HA_PROFILE=ha-vi`。

- 构建通过：`logs/se-phase1-rebuild.log`。
- verifier 单元测试 2/2 通过，覆盖缺失、重复、轮数不足、错误结果、错误 TC。
- UBCC TC249、TC253：2/2 通过，各 100000 轮；
  `logs/se-phase1-smoke-v2-runner.log`。
- HA TC249：通过，100000 轮；`logs/se-phase1-ha-smoke-runner.log`。
- 首次 smoke 失败原因：默认路径指向旧二进制，缺 ubcc_ru_combine 参数。
  指定 GEM5_BIN 后重跑通过。

## 未实现，不能作为验收通过

- M1：未增加 UBCC/HA Home 原子事务、wire opcode、CAS/fetch_add/exchange
  单点线性化及重试幂等处理。
- M2：未增加两个 Home 的 reservation 协议；没有验证远端写/recall/evict
  介于 LL 与 SC 之间的失败语义。HA 的普通 store 权限入口仍不处理 SC，
  无干扰 smoke 通过不证明 HA 跨节点 SC 正确性。
- 上下文切换（不经 drain）清 reservation 未接入。
- M5：尚未实现 EPBackend 的同地址 store 提交串行化。
- TC241–248、TC250–252、TC254–255 未注册、未实现；不能运行完整 15-TC
  套件。未添加占位或恒通过测试，未使用 TC300–303。
- LL/SC 失败场景的因果 trace 校验、8 节点三分离、背压测试未完成。
- 未做 flag-off 回归。未提交或推送 Git，保留所有任务开始前的工作区修改。
