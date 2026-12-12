"""Transport-only diagnostics/changes for the pinned source overlay."""
def adapt(name, text):
    import os
    mode = os.environ.get('P6_RING_TRACE','0')
    fixed = os.environ.get('P6_RING_FIX','1') == '1'
    if name == 'common/MPSCRingBuffer.h':
        text=text.replace('uint64_t get_entry_num()', '''void p6_quiescent_check(unsigned node) {
            auto h=head.load(),t=tail.load(),c=count.load();
            uint64_t ready=0;
            for(uint64_t i=0;i<entry_num;++i) {
                auto *e=reinterpret_cast<Entry *>(entries_buffer.get()+i*entry_struct_size);
                ready+=e->is_ready.load();
            }
            fprintf(stdout,"P6 RING_FINAL node=%u head=%lu tail=%lu count=%lu ready=%lu\\n",node,h,t,c,ready);
            CHECK(h==t && c==0 && ready==0);
        }
        uint64_t get_entry_num()''')
    if name == 'core/Coordinator.h':
        text=text.replace('auto remaining=cxl_ringbuffers[id].size();',
                          'cxl_ringbuffers[id].p6_quiescent_check(id);\n            auto remaining=cxl_ringbuffers[id].size();')
    if name == 'common/MPSCRingBuffer.h' and fixed:
        # Different owners must not compete over count/head/tail permission on
        # one cache line. Keep the upstream bounded MPSC reservation algorithm.
        text=text.replace('tigon_dsm::atomic64 head;', 'alignas(64) tigon_dsm::atomic64 head;')
        text=text.replace('tigon_dsm::atomic64 tail;', 'alignas(64) tigon_dsm::atomic64 tail;')
        text=text.replace('tigon_dsm::atomic64 count;', 'alignas(64) tigon_dsm::atomic64 count;')
        text=text.replace('entry->is_ready.store(1, std::memory_order_release);',
                          'entry->is_ready.exchange(1, std::memory_order_acq_rel);')
        text=text.replace('entry->is_ready.store(0, std::memory_order_relaxed);',
                          'entry->is_ready.exchange(0, std::memory_order_acq_rel);')
        text=text.replace('head.store(cur_head + 1, std::memory_order_release);',
                          'head.exchange(cur_head + 1, std::memory_order_acq_rel);')
    if mode == '0':
        return text
    if name == 'common/MPSCRingBuffer.h':
        anchor = 'uint64_t get_entry_num()'
        assert anchor in text
        text = text.replace(anchor, '''void p6_snapshot(const char *phase, int type = -1) {
            uint64_t h=head.load(), t=tail.load(), c=count.load();
            fprintf(stderr,"P6 RING node=%u phase=%s type=%d ring=%lx head=%lu tail=%lu count=%lu capacity=%lu\\n",
                tigon_dsm::node_id(),phase,type,tigon_dsm::encode(this),h,t,c,entry_num);
            for(uint64_t i=0;i<entry_num;++i) {
                auto *e=reinterpret_cast<Entry *>(entries_buffer.get()+i*entry_struct_size);
                fprintf(stderr,"P6 SLOT node=%u ring=%lx index=%lu ready=%lu remaining=%u\\n",
                    tigon_dsm::node_id(),tigon_dsm::encode(this),i,e->is_ready.load(),e->remaining_size);
            }
            fflush(stderr);
        }
        void p6_stage(const char *phase, uint64_t ticket) {
            fprintf(stderr,"P6 RING_STAGE node=%u phase=%s ring=%lx ticket=%lu\\n",
                tigon_dsm::node_id(),phase,tigon_dsm::encode(this),ticket);
            fflush(stderr);
        }
        uint64_t get_entry_num()''')
        for old,new in [
            ('cur_count = count.fetch_add(1, std::memory_order_acquire);',
             'p6_stage("reserve-count",0);\n                cur_count = count.fetch_add(1, std::memory_order_acquire);\n                p6_stage("count-done",cur_count);'),
            ('cur_tail %= entry_num;', 'p6_stage("tail-done",cur_tail);\n                cur_tail %= entry_num;'),
            ('entry->is_ready.store(1, std::memory_order_release);',
             'p6_stage("publish-ready",cur_tail);\n                entry->is_ready.store(1, std::memory_order_release);\n                p6_stage("published",cur_tail);'),
            ('while (entry->is_ready.load(std::memory_order_acquire) != 1);',
             'p6_stage("wait-ready",cur_head);\n                while (entry->is_ready.load(std::memory_order_acquire) != 1);\n                p6_stage("ready-seen",cur_head);'),
            ('entry->is_ready.store(0, std::memory_order_relaxed);',
             'p6_stage("clear-ready",cur_head);\n                        entry->is_ready.store(0, std::memory_order_relaxed);\n                        p6_stage("ready-cleared",cur_head);'),
            ('head.store(cur_head + 1, std::memory_order_release);',
             'p6_stage("advance-head",cur_head);\n                        head.store(cur_head + 1, std::memory_order_release);\n                        p6_stage("head-advanced",cur_head);'),
            ('count.fetch_sub(1, std::memory_order_release);\n                }',
             'count.fetch_sub(1, std::memory_order_release);\n                        p6_stage("consumed",cur_head);\n                }')]:
            if fixed:
                old=old.replace('entry->is_ready.store(1, std::memory_order_release);','entry->is_ready.exchange(1, std::memory_order_acq_rel);').replace('entry->is_ready.store(0, std::memory_order_relaxed);','entry->is_ready.exchange(0, std::memory_order_acq_rel);').replace('head.store(cur_head + 1, std::memory_order_release);','head.exchange(cur_head + 1, std::memory_order_acq_rel);')
                new=new.replace('entry->is_ready.store(1, std::memory_order_release);','entry->is_ready.exchange(1, std::memory_order_acq_rel);').replace('entry->is_ready.store(0, std::memory_order_relaxed);','entry->is_ready.exchange(0, std::memory_order_acq_rel);').replace('head.store(cur_head + 1, std::memory_order_release);','head.exchange(cur_head + 1, std::memory_order_acq_rel);')
            assert old in text, old
            text=text.replace(old,new)
    if name == 'common/CXLTransport.h':
        text=text.replace('uint64_t bytes_sent = 0;', '''auto type=(*(message->begin())).get_message_type();
                fprintf(stderr,"P6 MSG phase=SEND_BEGIN src=%lu dst=%lu worker=%lu type=%u bytes=%lu\\n",
                    uint64_t(message->get_source_node_id()),uint64_t(dest_node_id),uint64_t(message->get_worker_id()),unsigned(type),message_length);
                if(type<4) cxl_ringbuffers[dest_node_id].p6_snapshot("control-before-send",type);
                fflush(stderr);
                uint64_t bytes_sent = 0;''')
        text=text.replace('CHECK(bytes_sent == message_length);', '''CHECK(bytes_sent == message_length);
                fprintf(stderr,"P6 MSG phase=SEND_DONE src=%lu dst=%lu worker=%lu type=%u bytes=%lu\\n",
                    uint64_t(message->get_source_node_id()),uint64_t(dest_node_id),uint64_t(message->get_worker_id()),unsigned(type),message_length);
                fflush(stderr);''')
    if name == 'core/Dispatcher.h':
        text=text.replace('// check coordinator message', '''fprintf(stderr,"P6 MSG phase=DISPATCH node=%zu src=%lu dst=%lu worker=%lu type=%u\\n",
                    coord_id,uint64_t(message->get_source_node_id()),uint64_t(message->get_dest_node_id()),
                    uint64_t(message->get_worker_id()),unsigned((*(message->begin())).get_message_type()));
                fflush(stderr);
                // check coordinator message''')
    if name == 'core/Manager.h':
        text=text.replace('CHECK(type == ControlMessage::STOP);', '''CHECK(type == ControlMessage::STOP);
            fprintf(stderr,"P6 MSG phase=STOP_CONSUMED node=%zu src=%lu\\n",coordinator_id,uint64_t(message->get_source_node_id()));
            fflush(stderr);''')
        text=text.replace('CHECK(type == ControlMessage::ACK);', '''CHECK(type == ControlMessage::ACK);
            fprintf(stderr,"P6 MSG phase=ACK_CONSUMED node=%zu src=%lu\\n",coordinator_id,uint64_t(message->get_source_node_id()));
            fflush(stderr);''')
    if mode == 'control':
        import re
        text=re.sub(r'p6_stage\("[^"]+",[^;]+;', '',text)
        text=text.replace('if(type<4) cxl_ringbuffers[dest_node_id].p6_snapshot("control-before-send",type);','')
    return text
