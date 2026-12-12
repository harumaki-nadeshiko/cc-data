"""Create a reproducible build overlay; the pinned checkout stays pristine."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
from ring_overlay import adapt as adapt_ring

assert Path('/.dockerenv').exists(), 'Generated-code builds require Docker'
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
UP = HERE / "upstream"
OUT = ROOT / "build/tigon/source"
lock = json.loads((HERE / "upstream.lock.json").read_text())
assert subprocess.check_output(["git", "-C", str(UP), "rev-parse", "HEAD"], text=True).strip() == lock["commit"]
assert not subprocess.check_output(["git", "-C", str(UP), "status", "--porcelain"]), "upstream checkout must be pristine"
manifest = {}
for name in subprocess.check_output(["git", "-C", str(UP), "ls-files"], text=True).splitlines():
    if not name.endswith((".h", ".hpp", ".cpp")):
        continue
    raw = (UP / name).read_text()
    text = raw
    # No x86 intrinsic headers in either native reference or ARM HWDSM builds.
    text = re.sub(r'#include <(?:immintrin|xmmintrin)\.h>', '#include "apps/tigon/platform.h"', text)
    text = text.replace('_mm_pause()', 'tigon_dsm::relax()')
    text = text.replace('__asm volatile("pause" : :);', 'tigon_dsm::relax();')
    text = text.replace('std::atomic<uint64_t>', 'tigon_dsm::atomic64')
    text = text.replace('std::atomic<std::uint64_t>', 'tigon_dsm::atomic64')
    text = text.replace('boost::interprocess::offset_ptr<', 'tigon_dsm::offset_ptr<')
    if name == 'protocol/TwoPLPasha/TwoPLPashaHelper.h':
        begin = text.index('struct TwoPLPashaMetadataShared {')
        end = text.index('uint64_t TwoPLPashaMetadataLocalInit', begin)
        # Packed metadata updates, including latch release, must compete via
        # the token atomic path. An ordinary STLR upgrade can be perpetually
        # recalled by a remote LDAR poll while the latch remains held.
        packed = text[begin:end].replace('tigon_dsm::atomic64 atomic_word',
                                         'tigon_dsm::metadata_atomic64 atomic_word')
        packed = packed.replace('// so it is safe to just do regular store instead compare_and_swap',
            '// Value is latch-protected; metadata_atomic64::store commits it via token CAS.')
        text = text[:begin] + packed + text[end:]
    if name == "common/MPSCRingBuffer.h":
        text = text.replace('std::atomic<uint8_t> is_ready', 'tigon_dsm::atomic64 is_ready')
        text = text.replace('entry_struct_size - 9', 'entry_struct_size - offsetof(Entry, data)')
        for op in ('add', 'sub'):
            text = re.sub(r'std::atomic_fetch_' + op + r'_explicit\(&([a-z_]+), ([^,]+), ([^)]+)\)',
                          r'\1.fetch_' + op + r'(\2, \3)', text)
        text = text.replace('clwb(entry->data, data_size);', 'tigon_dsm::coherent_publish();')
        text = text.replace('clflush(entry->data, dequeue_size);', 'tigon_dsm::coherent_publish();')
    # SCC paths cannot silently turn into a coherent-memory comparison.
    text = text.replace('_mm_clflushopt((void *)ptr)', 'tigon_dsm::unsupported_swcc()')
    text = text.replace('_mm_clwb((void *)ptr)', 'tigon_dsm::unsupported_swcc()')
    text = text.replace('_mm_sfence()', 'tigon_dsm::coherent_publish()')
    # Avoid libc DC ZVA for shared initialization and use coherent byte copies.
    text = re.sub(r'(?<![\w:])(?:std::)?memcpy\(', 'tigon_dsm::copy(', text)
    text = re.sub(r'(?<![\w:])(?:std::)?memset\(', 'tigon_dsm::zero(', text)
    if name == 'common/Time.h':
        text = text.replace('auto now = std::chrono::steady_clock::now();\n\t\treturn std::chrono::duration_cast<std::chrono::nanoseconds>(now - startTime).count();',
                            'return tigon_dsm::monotonic_ns();')
    if name == 'core/Coordinator.h':
        text = text.replace('void connectToPeers()\n\t{',
                            'void connectToPeers()\n\t{\n        if (context.use_cxl_transport) return;')
        text = text.replace('dest_socket.write_n_bytes(message->get_raw_ptr(), message->get_message_length());',
                            'if (context.use_cxl_transport) cxl_transport->send(message);\n        else dest_socket.write_n_bytes(message->get_raw_ptr(), message->get_message_length());')
        text = text.replace('void close_sockets()\n\t{',
                            'void close_sockets()\n\t{\n        if (context.use_cxl_transport) return;')
        text = text.replace('static tigon_dsm::atomic64 core_id{ 0 };',
                            'if (!context.cpu_affinity) return;\n        static tigon_dsm::atomic64 core_id{ 0 };')
        text = text.replace('void measure_round_trip()\n\t{',
                            'void measure_round_trip()\n\t{\n        if (coordinator_num < 2 || context.use_cxl_transport) return;')
        text = text.replace('context.master_logger->print_sync_stats();',
                            'context.master_logger->close();\n            context.master_logger->print_sync_stats();')
        text = text.replace('CXLMemory::commit_shared_data_initialization(CXLMemory::cxl_global_epoch_root_index, cxl_global_epoch);',
                            'new(cxl_global_epoch) tigon_dsm::atomic64(0);\n                                        CXLMemory::commit_shared_data_initialization(CXLMemory::cxl_global_epoch_root_index, cxl_global_epoch);')
    if name == 'common/Socket.h':
        # Default sockets are only placeholders in HWDSM. Allocate at connect,
        # rather than issuing forbidden/unused AF_INET syscalls in SE.
        text = text.replace('fd = socket(AF_INET, SOCK_STREAM, 0);\n\t\tDCHECK(fd >= 0);', 'fd = -1;')
        text = text.replace('int connect(const char *addr, int port)\n\t{',
                            'int connect(const char *addr, int port)\n\t{\n        if (fd < 0) fd = socket(AF_INET, SOCK_STREAM, 0);')
    if name == 'common/BufferedReader.h':
        text = text.replace('DCHECK(socket != nullptr);',
            'DCHECK(use_cxl_transport ? cxl_ringbuffer != nullptr : socket != nullptr);')
    if name == 'protocol/TwoPLPasha/TwoPLPasha.h':
        # This upstream dead replication bookkeeping rejects even a migrated
        # shared row. In HWDSM its redo was logged by the executing coordinator
        # above; updates below write that exact shared row, no replica exists.
        text = text.replace('// replication not supported\n                                DCHECK(false);',
            '''// HWDSM shared-row path: no private replica to persist.
                                continue;''')
        # Deletes have a key but intentionally no after-image/value.
        before, delete_section = text.split('// Redo logging for deletes', 1)
        delete_section = delete_section.replace('DCHECK(value);', '', 1)
        text = before + '// Redo logging for deletes' + delete_section
    if name.startswith('benchmark/tpcc/'):
        # Explicit miniature, non-TPC-C-compliant dataset; keep 10 districts
        # and all five transaction algorithms and consistency assertions.
        if name.endswith('Schema.h'):
            text = text.replace('#define CUSTOMER_PER_DISTRICT 3000', '#define CUSTOMER_PER_DISTRICT 10')
            text = text.replace('#define ORDER_PER_DISTRICT 3000', '#define ORDER_PER_DISTRICT 10')
            text = text.replace('#define STOCK_PER_WAREHOUSE 100000', '#define STOCK_PER_WAREHOUSE 100')
            text = text.replace('#define ITEM_NUM 100000', '#define ITEM_NUM 100')
        if name.endswith(('Database.h', 'Query.h')):
            text = text.replace('non_uniform_distribution(255, 0, 999)', 'non_uniform_distribution(255, 0, CUSTOMER_PER_DISTRICT - 1)')
            text = text.replace('1, 3000)', '1, CUSTOMER_PER_DISTRICT)')
            text = text.replace('1, 100000)', '1, ITEM_NUM)')
            text = text.replace('value.D_NEXT_O_ID = 3001;', 'value.D_NEXT_O_ID = ORDER_PER_DISTRICT + 1;')
            text = text.replace('2101', '(ORDER_PER_DISTRICT * 7 / 10 + 1)')
            text = text.replace('j <= 3000', 'j <= ORDER_PER_DISTRICT')
            text = text.replace('new_order_scan_results.size() == 900',
                                'new_order_scan_results.size() == ORDER_PER_DISTRICT * 3 / 10')
    if name == 'common/WALLogger.h':
        # O_DIRECT on std::vector/new buffers fails EINVAL. This functional
        # backend uses checked synchronous buffered writes + fdatasync, no AIO.
        text = text.replace('O_WRONLY | O_CREAT | O_TRUNC | O_DIRECT', 'O_WRONLY | O_CREAT | O_TRUNC')
        text = text.replace('::write(fd, str, roundUp(size, block_size));', '''long done = 0;
                while (done < size) {
                    ssize_t n = ::write(fd, str + done, size - done);
                    if (n < 0 && errno == EINTR) continue;
                    CHECK(n > 0) << "WAL write failed errno=" << errno;
                    done += n;
                }''')
        text = text.replace('fdatasync(fd);', 'CHECK(fdatasync(fd) == 0);')
        # Flush each worker's last epoch while its logger is still alive.
        old = 'void close() override\n\t{\n\t}\n\n        uint64_t get_global_epoch() override'
        new = '''void close() override
        {
            if (cur_log_buffer && cur_log_buffer->size) {
                log_buffer_queue.push(cur_log_buffer);
                cur_log_buffer = new LogBuffer;
            }
        }

        uint64_t get_global_epoch() override'''
        assert old in text
        text = text.replace(old, new)
        text = text.replace('file_writer.close();', 'do_sync();\n                file_writer.close();')
    if name == 'core/Executor.h':
        text = '#include "apps/tigon/RetryBackoff.hh"\n' + text
        text = text.replace('uint64_t last_seed = 0;',
            'uint64_t last_seed = 0;\n        tigon_dsm::RetryBackoff retry_backoff(coordinator_id, id);')
        assert text.count('random.uniform_dist(0, context.sleep_time)') == 2
        text = text.replace('random.uniform_dist(0, context.sleep_time)',
                            'retry_backoff.delay(context.sleep_time)')
        text = text.replace('bool retry_transaction = false;',
            'bool retry_transaction = false;\n        uint64_t p6_commits = 0;\n        const uint64_t p6_limit = getenv("TIGON_TXNS") ? strtoull(getenv("TIGON_TXNS"), nullptr, 10) : 0;')
        text = text.replace('if (!partitioner->is_backup()) {',
            'if (!partitioner->is_backup() && (!p6_limit || p6_commits < p6_limit)) {')
        text = text.replace('db.global_total_commit.fetch_add(1);',
            'db.global_total_commit.fetch_add(1);\n                                                ++p6_commits;\n                                                if (p6_limit) tigon_dsm::transaction_marker(coordinator_id, id, p6_commits);')
        text = text.replace('n_started_workers.fetch_add(1);',
            'n_started_workers.fetch_add(1);\n        tigon_dsm::phase_marker(coordinator_id, tigon_dsm::marker_kind::run_begin);')
        text = text.replace('LOG(INFO) << "Executor " << id << " exits.";',
            'if (context.log_path != "" && id < context.slave_loggers.size()) context.slave_loggers[id]->close();\n                tigon_dsm::print_metadata_stats(coordinator_id, "worker");\n                LOG(INFO) << "Executor " << id << " exits.";')
    if name == 'core/Manager.h':
        text = text.replace('wait4_stop(1);\n\t\tset_worker_status(ExecutorStatus::STOP);',
            'wait4_stop(1);\n        if (getenv("TIGON_TXNS")) while (!stopFlag.load()) std::this_thread::yield();\n\t\tset_worker_status(ExecutorStatus::STOP);')
    if name == 'core/Coordinator.h':
        text = text.replace('LOG(INFO) << "Coordinator starts to run "',
            'tigon_dsm::phase_marker(id, tigon_dsm::marker_kind::load_end);\n        LOG(INFO) << "Coordinator starts to run "')
        text = text.replace('workerStopFlag.store(true);',
            'tigon_dsm::phase_marker(id, tigon_dsm::marker_kind::run_end, total_commit);\n        workerStopFlag.store(true);')
        text = text.replace('n_commit += workers[i]->n_commit.load();\n\t\t\t\tworkers[i]->n_commit.store(0);',
                            'n_commit += workers[i]->n_commit.exchange(0);')
        text = text.replace('LOG(INFO) << "Coordinator exits.";',
            'if (context.use_cxl_transport) {\n            auto remaining=cxl_ringbuffers[id].size();\n            CHECK(remaining == 0);\n            fprintf(stdout,"P6 QUEUE node=%zu remaining=%lu\\n",id,remaining);\n        }\n        tigon_dsm::print_metadata_stats(id,"coordinator");\n        LOG(INFO) << "Coordinator exits.";')
        text = text.replace('auto timeToRun = context.time_to_run, warmup = context.time_to_warmup, cooldown = 0;',
            'auto timeToRun = context.time_to_run, warmup = context.time_to_warmup, cooldown = 0;\n        const uint64_t p6_limit = getenv("TIGON_TXNS") ? strtoull(getenv("TIGON_TXNS"), nullptr, 10) : 0;')
        text = text.replace('if (count > warmup && count <= timeToRun - cooldown)',
                            'if (p6_limit || (count > warmup && count <= timeToRun - cooldown))')
        text = text.replace('std::this_thread::sleep_for(std::chrono::seconds(1));',
            'std::this_thread::sleep_for(std::chrono::microseconds(p6_limit ? 100 : 1000000));')
        text = text.replace('} while (std::chrono::duration_cast<std::chrono::seconds>(std::chrono::steady_clock::now() - startTime).count() < timeToRun);',
            '} while (p6_limit ? total_commit < p6_limit * context.worker_num : std::chrono::duration_cast<std::chrono::seconds>(std::chrono::steady_clock::now() - startTime).count() < timeToRun);')
    if name == 'core/Macros.h':
        text = text.replace('context.set_star_partitioner();',
            'context.set_star_partitioner(); \\\n        CHECK(!context.enable_scc && context.scc_mechanism == "NoOP") << "HWDSM requires --enable_scc=false --scc_mechanism=NoOP";')
    if name in ('bench_ycsb.cpp', 'bench_tpcc.cpp'):
        text = '#include "apps/tigon/business_barrier.h"\n' + text
        anchor='        db.check_consistency(context);' if name=='bench_tpcc.cpp' else 'c.start();'
        at=text.rfind(anchor)
        assert at>=0
        text=text[:at]+text[at:].replace(anchor,anchor+'\n    tigon_dsm::business_end_barrier(FLAGS_id, context.coordinator_num);',1)
        text = text.replace('db.initialize(context);',
            'db.initialize(context);\n    tigon_dsm::phase_marker(FLAGS_id, tigon_dsm::marker_kind::init_end);')
        text = text.replace('c.start();',
            'c.start();\n    tigon_dsm::phase_marker(FLAGS_id, tigon_dsm::marker_kind::exit,\n        getenv("TIGON_TXNS") ? strtoull(getenv("TIGON_TXNS"), nullptr, 10) : 0);')
    if name == 'common/atomic_offset_ptr.hpp':
        text = '''#pragma once
#include "apps/tigon/platform.h"
template<class T> class AtomicOffsetPtr {
    tigon_dsm::atomic64 bits{0};
  public:
    T *load(std::memory_order o = std::memory_order_acquire) const { return static_cast<T *>(tigon_dsm::decode(bits.load(o))); }
    T *Load(std::memory_order o = std::memory_order_acquire) const { return load(o); }
    T *load_relaxed() const { return load(); }
    void store(T *p, std::memory_order o = std::memory_order_release) { bits.store(tigon_dsm::encode(p), o); }
    void Store(T *p, std::memory_order o = std::memory_order_release) { store(p, o); }
    void store_relaxed(T *p) { store(p); }
    bool compare_exchange_strong(T *&e, T *v, std::memory_order s, std::memory_order f) {
        auto b = tigon_dsm::encode(e); bool ok = bits.compare_exchange_strong(b, tigon_dsm::encode(v), s, f);
        if (!ok) e = static_cast<T *>(tigon_dsm::decode(b)); return ok;
    }
    bool compare_exchange_weak(T *&e, T *v, std::memory_order s, std::memory_order f) { return compare_exchange_strong(e, v, s, f); }
    bool CompareExchangeStrongAcqRel(T *&e, T *v) { return compare_exchange_strong(e, v, std::memory_order_acq_rel, std::memory_order_acquire); }
    bool CompareExchangeWeakAcqRel(T *&e, T *v) { return CompareExchangeStrongAcqRel(e, v); }
};
'''
    text = adapt_ring(name, text)
    text = '#include "apps/tigon/platform.h"\n' + text
    dest = OUT / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(text)
    manifest[name] = dict(upstream_sha256=hashlib.sha256(raw.encode()).hexdigest(),
                          overlay_sha256=hashlib.sha256(text.encode()).hexdigest())
(OUT.parent / 'overlay-manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
print('Prepared', len(manifest), 'pinned source files:', OUT)
