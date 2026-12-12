# P6 candidate09：r3 4x48GiB stall 栈级诊断

## 结论

第 3 轮 4 路 48GiB（`until-fail09-4way48g-r3`）结果：

- 3 个 **PASS 64/64**：`r01`、`r02`、`r04`
- 1 个 **STALL**：`r03` 停在 `32/37`，wall≈9794s，`no_commit≈4426s`
- 原始 `18/17` 仍未复现，但停滞机制已抓到新的栈级证据

`r03` 不是 OOM：cgroup 峰值约 10.09GiB，容器 `OOMKilled=false`，宿主 PSI 未触发。
在保存 capture/BT/精确 PID 后手工停止了 `r03`；这不是自然 timeout 的 `18/17`。

## 栈级事实

### UBIO

`ubio-0` 主线程停在：

```text
framework::ReceiveMessage()
  -> zmq_msg_recv()
  -> zmq::socket_base_t::recv()
  -> zmq::signaler_t::wait()
```

`ubio-1` 也出现同样栈。`ReceiveMessage` 的编译代码传入 `EDX=1`（ZMQ_DONTWAIT），
所以不是传统阻塞 recv；实际是 **主循环在没有可处理消息时持续 poll/yield，safe timestamp 不再前进**。

### networksim

`network` 主线程同样停在 `NetworkSim::step -> framework::ReceiveMessage -> zmq_msg_recv`。
说明停滞不是单个 UBIO 的协议处理死循环，而是 **PDES 空转/时间戳不推进**。

### gem5

- `gem5-0` 主线程曾在 `EPBackend::serviceOuterOrder()`，CPU 事件仍推进并持续打印 fence；
- `gem5-1` 主线程在 `UBAdapter::wakeup()` 的 `ReceiveMessage` 轮询。
- 因此是 **UBIO/networksim 时钟停住、gem5 侧继续执行**，不是整个进程冻结。

`wakeup()` 只在 `minTs > tick` 时调用；一旦 safe timestamp 停在当前 tick，
`UBCCController::wakeup()`、tombstone/recall 清理、atomic lease expiry 都不再运行。

## r03 协议现场

r03 最新 live 状态：

```text
home0: atomic_active=1 atomic_replay_inflight=1 atomic_tokens=1
       atomic_turns=1 atomic_continuation_credits=2
home1: atomic_active=0 atomic_tokens=1 atomic_turns=1
       atomic_continuation_credits=1
```

`r03` 的 `HOME-ORDER-PENDING`：

```text
node=0 reqId=1227 line=0x100180100c0 type=ReadReq
```

同一行随后出现：

```text
[ATOMIC-ADMIT] node=0 ... ll_req_id=383 ... queue_depth=1 turn_present=0
[ATOMIC-STATUS] reqId=383 status=2 active=1
```

即一个普通 ReadReq 仍占着 home order 责任，后续 LL 排在同一行；
没有新的提交，最终主循环进入 safe-timestamp 空转。

更关键的遗留状态：对 home1 的 `AtomicLiveness` 做只读 gdb 审计，发现
**17 条 line 都有 turn，绝大多数 `claimed=true`，而且 deadline 已经早于当前 tick**
（例如 24.76e9 / 60.82e9，而当前约 66.6e9）。典型形态：

```text
parent.key = {node=0, reqId=7209}
token.id=5675 token.epoch=1303 line=0x100180100c0
deadline=56791829010 claimed=true
```

也就是说：

1. LL 已经建立了 reservation/turn；
2. SC 已经 `claim()` 了这个 turn；
3. 但 turn 没有被释放，`_atomics=0`，也没有 active context 能释放它；
4. 过期释放只在 `wakeup()` 里执行，而 tick 已经冻结，所以永远不执行。

这不是 `18/17` 的 existing-sharer RU 计数形态，但同样会造成永久无提交。

## r02 的现场（上一轮）

`ua09r2-b01-r02-64off` 的现场更明确：

```text
opType=GRANT_HANDSHAKE
stage=WAITING_CLEAR
requesterNode=0
reqId=21780
baseEpoch=21780
reservedEpoch=5442
respTick=0
intendedState=G_S
```

同时 home `ordinary_pending=1 clear_pending=1 order_retained=1`，
但 `_pendingRequesters=0`，EP 侧 `pending_clear=1`。
`respTick=0` 说明该 grant 没有完成 push-grant 发送，不是已发出的 ClearResp 丢失；
请求已经创建 outstanding，但主循环没有继续跑，读响应也没有完成。

`baseEpoch=21780` 与 `reservedEpoch=5442` 的差异需要单独确认；至少可以确定
该 ReadReq 在 home 侧进入了 `WAITING_CLEAR`，requester 在 EP 侧等待 Clear。

## 代码级嫌疑

### 1. 新加的 ordinary-read atomic-liveness gate

未提交的 `UBCCController.cc:1642–1650`：

```cpp
const AtomicKey fairKey{{0,uint16_t(requesterNode),uint16_t(requesterSocket)},reqId};
if(!recovery && (_atomicLiveness.pinned(line_pa) || _atomics.count(line_pa))) {
    if(!_atomicLiveness.admit(...,1) ||
       !_atomicLiveness.eligible(...,1) || _atomics.count(line_pa))
        return -1;
}
```

并且 `1980` 行：

```cpp
if(_atomicLiveness.eligible(line_pa,fairKey,1))
    _atomicLiveness.begin(line_pa,curTick());
```

问题：

- 普通 ReadReq 被放进 `AtomicLiveness` 的 queue（kind=1）；
- `selectAtomic()` 只处理 `_atomicWaiting`，没有处理普通 read 的 kind=1；
- 这个 parent 可能永久留在 liveness queue，`pinned()` 持续为真；
- 后续 read/atomic 被继续挡在这条队列后面。

这是当前工作树新增代码，建议优先做 A/B：移除该 gate，或改成正常的
`_pendingRequesters` 排队，而不是放进 atomic liveness。

### 2. SC claim 失败时 turn 不释放

`commitAtomic()` 只有 `a.claim.valid` 时才：

```cpp
_atomicLiveness.release(line,a.claim.token.ll);
_atomicReplay.releaseContinuation(a.claim.token.ll);
```

如果 SC 是非 continuation（例如 token/epoch 不匹配、重复 SC、claim 已被其它路径撤销），
`claim.valid=false`，但 turn 仍可能保持 `claimed=true`；随后 `_atomics.erase` 删掉上下文，
turn/token/continuation credit 成为孤儿。r03 的 17 个已 claim turn 符合该形态。

### 3. tick 冻结让 expiry 失效

即使 `AtomicReservation::expire()` 逻辑正确，它只在 `UBCCController::wakeup()` 中调用；
`wakeup()` 又只在 `minTs > tick` 时调用。现在 safe timestamp 不前进，所以：

- lease 过期不执行；
- tombstone/recall 不清理；
- push-grant retry 不执行；
- 任何依赖时间推进的恢复都不会发生。

因此修复不能只依赖 `wakeup()`；需要让空闲 PDES 也能推进/重启一个 tick，或把
lease/turn 的有效性检查放到消息处理路径并在停滞时触发。

## 证据

远端：

```text
/mnt/data-xfs/cgc/cc-ep-remote/p6-ru-fix-20261113/until-fail09-4way48g-r3/
```

关键文件：

```text
status.json
complete.json                 # FIRST_FAIL
ua09r3-b01-r03-64off/captures/1795114612/
  ubio-0.bt.txt
  ubio-1.bt.txt
  network.bt.txt
  ubio-0-live.json
  ubio-1-live.json
  gem5-0-live.json
  gem5-1-live.json
ua09r3-b01-r03-64off/manual-stall.ps.txt
```

本地轻量回拷：

```text
build/tigon/existing-sharer-ru-20261113/until-fail09-4way48g-r3-receipts/
```

3 个 PASS 的 `result.json` 已回拷到该目录的 `pass/`。
`r03` 手工停止只使用容器内精确 PID：

```text
10 networksim, 12/18 ubio, 24/30 gem5, 9 run_sim.py
```

未使用 `pkill -f`/`killall`，未修改 gunicorn/lab-web/user@1006/systemd-oomd。

## 下一步

1. 先做 `processOuterRequest` gate 的 A/B：把普通 read 从 `AtomicLiveness` queue 移除，
   改用正常的 `_pendingRequesters`，验证 r03 的 ReadReq 是否恢复。
2. 对 SC `claim.valid=false` 的 turn 释放做单元测试，再在 `commitAtomic` 增加
   受控的 turn 回收；不要无条件释放其它 monitor 的 turn。
3. 修 PDES 空闲时间推进：让 `EmitSync/SafeTimestamp` 在双方同 tick 且无消息时仍能
   发放一个未来心跳，或在停滞检测下推进一个 tick；否则 lease/retry 仍可能永久停住。
4. 修完后仍用 4x48GiB 复测；原始 `18/17` 必须单独等待自然 timeout，不能把本批
   手工停止当成 `18/17` 复现。
