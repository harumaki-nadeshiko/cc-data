# Phase 3 最小透明 SE 存储路线

应用仅使用 Linux syscall，无 m5 hook、无 mailbox、无需修改应用源码。

```sh
# 所有构建/测试/模拟均在标准 Docker 镜像；不覆盖旧 gem5 二进制。
docker run --rm --network none \
  -v "$PWD:$PWD" -w "$PWD" ubcc-dev:ubuntu20.04 \
  python3 scripts/phase3_build.py --jobs 16
bash scripts/run_phase3.sh --freeze   # 首次显式冻结
bash scripts/run_phase3.sh            # 按冻结源码/二进制复验
# 完整链路单轮验收（会清空专用datadir；本轮已运行一次，失败停下）
bash scripts/run_phase3.sh --mysql
```

新二进制：`apps/phase3/transparent/gem5.opt`。
默认关闭拦截；`configs/phase3/transparent_se.py` 显式设置
`P3_PERSISTENT_DEVICE=1`，`--disable-device` 关闭。
一次性清单 `configs/phase3/syscall_manifest.json` 的allow/passthrough/implement/
deny决定C++入口白名单；未列路径明确ENOSYS，manifest与源码都冻结。
仅支持 ARM64 Linux SE，1ps/tick。每个 gem5 System 对应一个节点本地设备。
每个节点使用独立的 cwd/宿主数据目录，避免跨节点共享宿主文件。

`apps/phase3/PersistentDevice.hh` 在 SyscallDesc executor 入口拦截
open/openat/close/read/write/pread64/pwrite64/fsync/fdatasync/fallocate/
ftruncate/rename/stat/fstat（包括 ARM64 的 at/64 ABI 名称）。
新增放行 unlinkat/faccessat/getdents64/lseek/readlinkat，复用 stock executor，
不消耗设备带宽；umask 保存并返回旧mask。read/write与lseek共用同一host fd
offset，pread/pwrite不改变该offset，`offset_probe.c`覆盖混用。
元数据操作复用原有 gem5 executor，在同一 FIFO 排序，服务下限 1ps；
data IO 按请求长度向上取整至 512B，在 380MB/s 设备上计费；
fsync/fdatasync 调宿主 fsync，并计费 100μs。单服务器 `busyUntil`，队列深度64
包含服务中请求，满返回 EAGAIN，单请求上限16MiB，超限明确 EINVAL。
host IO 在完成事件中执行，结束后写返回值并唤醒线程，不使用宿主墙钟。

控制台/pipe 维持原有非存储语义；匿名 mmap、线程、futex、时钟等未增加成本。
ELF 动态加载器的 code mapping 允许，应用 data-file mmap 返回 ENOSYS。
AIO、io_uring、msync、sync_file_range、vector IO 等清单外存储路径显式 ENOSYS；
不支持的其他 SE syscall 在 P3 opt-in 时 ENOSYS，关闭时维持原 fatal 行为。
MySQL 必须使用 `innodb_use_native_aio=0`、`innodb_flush_method=fsync`。

`UnixSocket.hh` 提供pathname AF_UNIX/SOCK_STREAM：socket、bind、listen、
accept/accept4、connect、getsockname、SO_REUSEADDR/RCVTIMEO/SNDTIMEO、
read/write/send/recv和close。guest路径按rootfs重定向；host fd始终nonblocking，
guest阻塞由gem5事件/线程挂起表示，每1us模拟时间检查一次就绪，host poll超时0。
AF_INET STREAM、AF_INET6、AF_UNIX DGRAM、sendmsg/recvmsg（包括SCM_RIGHTS）明确拒绝。
例外：AF_INET/DGRAM/protocol0为ioctl-only探测stub，ioctl返回ENOTTY。
SO_KEEPALIVE与shutdown已补；poll/ppoll按socket POLLIN/POLLOUT提供gem5事件
等待和timeout；epoll仍禁用。Compat.hh补dup/dup3/fcntl、prctl、sleep/priority、
trace内capget/statfs/信号等待子集，compat_probe及socket dup/poll/shutdown回归通过。

当前 **微基准和小回归已通过，MySQL 正常读写未通过**：stock mysqld
1MiB ibdata1写EFAULT已由逐页日志和最小复现证明为Read模式不fault-in，
`GuestBuffer.hh`安全修复并有开关对照；真实MySQL该写已完成。
PMULL阻塞已用下面方案A移除错误广告。最新单变量实验：wall7200/redo64M/
log-buffer1M/cores64使init rc0（5172墙秒，5.132模拟秒）；server ready后client
认证阶段因现有ppoll EINVAL断连，SQL未执行，整体仍FAIL。faccessat2探测
ENOSYS记为预期fallback。见REPORT.md最新节及timeout-campaign-summary.json。
未扩syscall或修改ISA。

`phase3_mysql_chain.py --init-timeout 7200 --redo-capacity 64M --run-tag <unique>`
会清空专用datadir并跑init/server/client；每轮日志、120秒进度JSONL在
`transparent-evidence/timeout-campaign/`，已有run-tag拒绝覆盖。
`phase3_mysql_campaign_summary.py`只后处理已完成证据。

根因复现（Docker内）：
`python3 scripts/phase3_buffer_diagnose.py`。
同一个普通ARM程序用P3_IO_FAULT_IN=0/1对照first-page-touch/all-touch/heap/
file-mmap以及非法VA，共10项。`P3_IO_VERBOSE=1`打印name/fd/VA/逐页VMA与PTE；
默认仅在复制失败或fault-in时输出诊断。file-backed页只通过stock fixupFault
装入实际文件内容；不盲目allocate，非法VA始终EFAULT。

## P3 SE feature policy（方案A）

`transparent_se.py`中的`Phase3SERelease(ArmDefaultSERelease)`只移除
FEAT_PMULL，保留默认其余features，逐CPU设置`cpu.isa[].release_se`。
不修改全局ArmDefaultSERelease、ISA decoder、MySQL或glibc；`--disable-device`
仍使用默认release，`--default-se-release`仅用作probe对照。

Docker中运行`python3 scripts/phase3_hwcap_probe.py`：guest getauxval观察
AT_HWCAP PMULL bit清零，AES/SHA1/SHA2/CRC32保持；probe-only启动checkpoint
的实际ID_AA64ISAR0.aes由2变1。直接guest MRS在此gem5未实现，故没有为probe
修改ISA；完整观测保存在`transparent-evidence/hwcap-results.json`。
此策略与HWCAP probe、既有EFAULT十项回归一起进入默认验证与冻结参数。
见 `REPORT.md`，不以合成 IO 冒称 MySQL 通过。

冻结：`configs/phase3/frozen.json`。
可保留的小体积证据：`apps/phase3/transparent-evidence/`。
构建树、rootfs、二进制和完整运行目录在被忽略的 `transparent/`。
networksim 相关 C++ 文件保留，本次透明存储切换没有修改它们。
