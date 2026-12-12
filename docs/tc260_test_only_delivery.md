# TC260 真实注入目标与交付握手

## TEST-ONLY primitive: correctness tests only; MUST NOT be used by production application workloads

`ocontrol(8, round, observer_node * 4 + observer_cpu)` 仅用于 TC260 correctness
测试。宿主必须显式设置 `EP_SE_PRIMITIVES=1`，并由同一发起 PE 先 ARM 本轮
真实注入。缺少任一条件返回 EOPNOTSUPP；生产应用没有新增可用 ABI。
门控位于 syscall 和 EPBackend 两层，关闭时不创建/映射测试共享页，也不改变
publication、Clear、fence 的交付条件。workload 收到拒绝输出
`ORDER-ERROR reason=TEST_ONLY_PRIMITIVE_REJECTED` 并以非零码退出，不能跳过。

控制页沿用测试 IPC session 命名空间，与生产协议数据和 wire ABI 分离。
op=8 指定真实 observer。真实 fence BEGIN 记录 observer 的真实 CPU access
completion 计数并发布 CUT_OPEN。publication 或真实 wire InvalidateAck/ClearReq
到达后，只在 epoch、generation、seq≤cut 相符时开始本地时钟计时；达到
200001 ticks 且指定 observer 计数增长才交付原始责任/报文。握手使窗口确定，
不再用原来的 20000001 ticks 盲延迟维持数千次无效轮询。不同进程时钟
不相减。不写入或伪造 observation 计数，不修改 `OuterOrder::fenceReady`。
原始 wire 重试按完整事务身份合并，不能绕过延迟。

O3 原先在发起 barrier 前等待 SQ 所有 store 回包，wire ACK 持有会阻止到达
BEGIN。测试专用 op=8 在所有前驱 store 已成功提交给 Ruby（不是仅进入 SQ）
后允许发起真实 DMB/DSB；不提前完成 store、不修改返回或退休规则。该分支
同时受 host gate 和当前 PE 的 op=8 状态保护，生产关闭时保留原 SQ 等待规则。

Clear/install 的 relaxed 首次读存在 load→Clear→BEGIN 环：测试专用 op=8
允许真实 ReadResp 数据先安装，真实 Clear child 继续保持未完成，直至真实
ClearReq 交付并接收 ClearResp。该分支只接受显式测试页、指定目标和非 acquire
load；不是生产优化。COMPLETE 依据交付者记录的真实 transaction/ACCESS_ID、
reqId 和 measured delay，不能由当前 ARM 参数推断成功。

测试目标：publication/invalidate 为 x (offset 0x200000)，Clear/install 为
独立首次读行 (0x206000)，目标描述共用 `TestOnlyOrderDelivery.hh`。
node1 预热 x/y，node0 在 ARM 前读取 x/y，形成跨节点 shared；LDAR 和
LDADDAL 前移到 ARM 之前，随后普通 STR、目标 relaxed LDR、真实 fence。

验收使用原始 verifier，保留 unrelatedProgress>0、完整 cut、实际目标注入、
DSB register-retire、afterReturn EXPIRED 与 REJECTED 检查。外层协议 watchdog
保持每 5 秒采样、业务停滞 120 秒失败；ticks 增长不算业务进展。
