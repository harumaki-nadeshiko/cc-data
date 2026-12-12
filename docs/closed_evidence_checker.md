# 闭合证据检查器：流式路径、内存预算与真实磁盘

## 2026-11-02 流式 TC260 / TC264 路径

入口为 `scripts/check_streaming_order.py`，`verify.py` 的 TC260/264 默认使用
该入口；`--full-history` 保留原完整历史实现用于等价回归。构建必须在
`ubcc-dev:ubuntu20.04` 中运行 `bash scripts/build_streaming_checker.sh`。

* C++ helper 通过 libzstd 的 streaming ABI 每次解码 128 KiB，物理行上限
  仍为 4 MiB；每个输入只读一遍，逐字节核对归档 SHA256 / decoded_bytes。
  不创建 `decoded/`。确定性拒绝后仍消费并认证剩余归档，完整吞吐不冒充前缀吞吐。
* 多个有序 producer 文件以 `(tick,eventSeq)` 小顶堆合并；同时间桶不人为添加
  依赖。输入文件时间逆序返回带文件/记录位置的 `ERROR(tooling)`，不伪造 DUT FAIL。
* RAM 中只有受预算约束的 write-back access/child 缓存、未闭合 fence 描述符、
  有界 alias/prefix 摘要及每个输入一个 head。完整 identity、重复检测 tombstone、
  round 唯一性和累计前缀放真实磁盘 SQLite/顺序文件，mmap 禁用、cache 4 MiB。
  每次 fence 闭合清空 access 缓存并释放 fence/chunk 状态；后续累计 cut 用磁盘
  精确 identity 序列与固定大小摘要，不将已退休 generation 留在 RAM。
  超过 32 个并发 fence 的完整描述符/进度也刷入真实磁盘，取回时恢复成员游标。
* 累计 snapshot 的有序常见路径逐块 **精确比较原始成员字节**，不是 hash/set
  近似；序列不同则回退磁盘 membership 集合，保留旧 schema 的无序集合语义。
  chunk index/count/descriptor/total/重复、cut 数量/成员/filter、Home/elision、
  每个 child proof/REGISTER/terminal、DSB、scope、注入等断言保留。
* 不构造全局 DAG：旧图中 access/cut 是无时间源，能成环的 timed 依赖只有
  REGISTER→terminal、BEGIN→SNAPSHOT→RETURN、terminal→RETURN，其他时间边只向前。
  每条依赖的时间方向和原严格不等式直接检查，因此保留环的判定；不为 equal-time
  bucket 任意排序。配置/role/round/value/单 O3 模型/端点归零仍调用原 Python 检查。
* `--max-rss-mib` 同时设置主动 cache 预算和紧急 AS 上限。cache 超限刷到真实
  磁盘继续，不由监控器 SIGKILL；存储/分配不可完成时输出 `ERROR(tooling)` 和
  progress。Python 前端用 `disk_directory()` 拒绝 tmpfs/ramfs。

性能的 N 包括实际解码字节和序列化成员。解码/合并/有序成员比较为线性，heap
成本为 `log(producer_count)`；SQLite identity 索引为对数操作。乱序成员回退只
处理当前 fence 的磁盘集合。TC264 前缀 proof/Home 摘要只扩展新增访问，避免
每个 fence 再解码整个 generation 的 child 历史。

测试：`TMPDIR=/work/build PYTHONPATH=tests/e2e:scripts python3 -m unittest
test_streaming_order -v`。包括 26 组旧 full/native 判定对照、12 组 chunk
有序/乱序/破坏性对照、公共 metadata/exit 对照、截断 zstd、1.338 GB 压缩
合成输入，以及 45 万条 authoritative 记录的 96 MiB cap/spill 测试。

以下保留原 full-history/CSR 参考路径说明，不是新默认路径的 RAM 模型。

## 判定合同

只处理已关闭的有限证据，EOF 后不等待生产者。缺失/重复的身份、轮次、
BEGIN/SNAPSHOT/RETURN、REGISTER、COMPLETE/CANCEL、chunk、ACK、端点仍然
按原合同拒绝；保留 domain/filter、同 generation 前缀、Home、注入、scope、
DSB retire、O3 单模型及最终责任归零检查。工具资源失败不算 DUT FAIL 或 PASS。

## 数据路径及复杂度

1. 流式解码 v2 alias，4096 项 LRU 加真实磁盘上的完整 alias 索引。alias 不能
   重绑，显式字段冲突仍拒绝。每个证据事件写入磁盘 spool 一次。
2. 三个顺序 SQL 游标分别排序 access/child/scope/injection、fence、BEGIN。
   按 `(session,node,cpu,contextGeneration)` 合并；没有 per-fence/per-edge 查询。
   access/child 使用无损字符串列编码；累计 snapshot 每次只重组一个 fence。
3. 每个 stream 内 access/cut sequence 只排序一次，线性累计 3×3 个
   domain/filter 计数。逐个验证序列化 snapshot 成员，不做 fence×全历史扫描。
4. 图在直接内存中构造：32 位顶点/邻接表、64 位 CSR offsets、byte 颜色、
   数组显式 DFS 栈。顶点/边/栈没有 SQL，排序后 DFS 为 O(V+E)。同时间戳仍为
   fan-in/fan-out 桶，不制造输入顺序。灰边输出含重复起终点的完整闭环路径。
5. 图逐 stream 检查并释放。非时间依赖不跨 stream；所有跨 stream 的时间边只
   向前。全局有环当且仅当某 stream 的带时间桶图有环。cut 顶点均无入边，合并
   为公共源不改变环；selected terminal 已由时间桶连向最大 terminal，只需
   最大 terminal→RETURN，保持全部原始依赖的可达性。每个原始 terminal 的
   proof、身份和严格时间不等式仍逐一验证。

令 N 含输入字节和实际序列化 snapshot 成员，整体时间为
**O(N log N) 排序 + O(N+V+E) 扫描**。没有每边 SQL 往返。

## RAM 上界

`verify.py --max-rss-mib M`（或 `EP_CHECKER_MAX_RSS_MIB`）默认 M=768。
通过 `RLIMIT_AS` 限制整个检查器的地址空间，不只限制 SQLite cache；因此
**TC260 和 TC264 每个检查器的设计 RSS 上界均为 768 MiB**（可配置，已有更低
限制不会被调高）。MemoryError/SQLite/I/O 错误返回 `ERROR(tooling)`，不伪造结论。

算法工作集是最大活动 stream 的列编码、索引、当前 fence 及 CSR；已退休
stream 不累积。CSR 核心构建峰值约 `16V + 12E` 字节，DFS 阶段约
`21V + 4E` 字节，另有 labels/offsets、时间排序、活动证据和 Python/runtime。
所有这些分配均处于同一 AS 上限内，不能把数组公式误报为全进程 RSS。

SQLite cache 8 MiB，禁用 mmap，外排使用文件。输入按 64 KiB 读取，物理行
4 MiB 上限；截断标记保留。单个超大 stream/fence 超过容量返回工具错误。

## 为什么不能用 tmpfs

tmpfs 把“磁盘”索引/排序占用变成内存占用，既不受进程 RSS/AS 完整约束，
又与真实工作集重复占内存；并行检查会耗尽 tmpfs 配额并产生 disk-full。
改用 tmpfs 不是外存算法，也不能证明内存有界。

新设计不创建 tmpfs、不使用 `/scratch`。DAG 直接使用内存；需要外排的事件
spool、SQLite temp、解压文件放在运行目录的真实磁盘（远端 `/mnt/data-xfs`）。
`disk_directory()` 检查 `/proc/self/mountinfo`，拒绝 tmpfs/ramfs，包括 bind mount。

## 自验与复核

所有可执行测试和证据复核在 Docker `ubcc-dev:ubuntu20.04` 内执行。
测试覆盖有环/无环、相同时间桶、精确闭环路径、缺失 RETURN、正负例等价、
无 per-edge SQL、fence 固定三个顺序游标、无损列编码、tmpfs 拒绝及硬内存上限。
50 万条 gzip 输入和 10 万 DAG 顶点在独立进程的 192 MiB AS 上限下运行。

`scripts/check_csr_equivalence.py` 用未改动的旧 checker 源码对照新实现的
TC260/TC264 golden 正例和破坏性负例；可再指定原始 golden run/旧 PASS 收据。
`scripts/check_closed_serial.py` 逐项串行解压、核对归档 SHA256/长度，独立计量
checker wall time 和 `/proc/<pid>/status` VmHWM，保留每项命令、日志及结果。
