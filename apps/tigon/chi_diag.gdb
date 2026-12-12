set pagination off
set confirm off
set print pretty on
set print elements 64
set breakpoint pending on
directory /work/gem5
python
import gdb
eps = {}
drain_manager = None
drain_samples = 0
def pairs(value):
    tree = value['_M_t']
    pair_type = tree.type.strip_typedefs().template_argument(1)
    root = tree['_M_impl']['_M_header']['_M_parent']
    rows = []
    def visit(ptr):
        if int(ptr) == 0: return
        node = ptr.dereference()
        visit(node['_M_left'])
        # libstdc++ x86_64 _Rb_tree_node_base = color/pad + 3 pointers.
        pair = gdb.Value(int(ptr)+32).cast(pair_type.pointer()).dereference()
        rows.append((pair['first'],pair['second']))
        visit(node['_M_right'])
    visit(root)
    return rows
def snapshot(label):
    gdb.write('\nP6_PENDING_SNAPSHOT '+label+'\n')
    for addr in eps:
        ep = gdb.Value(addr).cast(gdb.lookup_type('gem5::ruby::EPBackend').pointer()).dereference()
        gdb.write('EP node='+str(ep['_nodeId'])+'\n')
        for stream, state in pairs(ep['_outerOrder']['_streams']):
            for seq, entry in pairs(state['entries']):
                gdb.write('P6_PENDING stream='+str(stream)+' seq='+str(seq)+' entry='+str(entry)+'\n')
        for key in ('_pendingReadTxns','_pendingGrantTxns','_orderChildren','_orderFences'):
            gdb.write(key+'='+str(ep[key])+'\n')
class EP(gdb.Breakpoint):
    def stop(self):
        global drain_samples
        eps[int(gdb.parse_and_eval('this'))] = True
        if bool(gdb.parse_and_eval('final')): snapshot('exit_callback')
        if drain_manager is not None:
            drain_samples += 1
            if drain_samples == 3:
                snapshot('during_explicit_drain')
                manager = gdb.Value(drain_manager).cast(gdb.lookup_type('gem5::DrainManager').pointer()).dereference()
                gdb.write('P6_DRAIN_COUNT '+str(manager['_count'])+'\n')
                for _, p in gdb.default_visualizer(manager['_allDrainable']).children():
                    obj=p.dereference()
                    if 'Draining' in str(obj['_drainState']):
                        gdb.write('P6_STILL_DRAINING '+str(p.dynamic_type)+' '+str(p)+'\n')
                        actual=p.cast(p.dynamic_type).dereference()
                        if 'CPU' in str(p.dynamic_type):
                            for key in ('_cpuId','_status','activeThreads','instcount','commit','iew'):
                                try: gdb.write(key+'='+str(actual[key])+'\n')
                                except gdb.error: pass
                return True
        return False
class Drain(gdb.Breakpoint):
    def stop(self):
        global drain_manager
        drain_manager = int(gdb.parse_and_eval('this'))
        gdb.write('P6_DRAIN_TRY\n')
        gdb.execute('print *this')
        return False
class Exit(gdb.Breakpoint):
    def stop(self):
        gdb.write('P6_EXIT_EVENT '+str(gdb.parse_and_eval('message'))+'\n')
        snapshot('before_exit_event')
        return False
class Data(gdb.Breakpoint):
    def stop(self):
        try:
            msg = gdb.parse_and_eval('*in_msg_ptr')
            if 'CBWrData_I' not in str(msg['m_type']): return False
            tbe = gdb.parse_and_eval('*m_tbe_ptr')
            responder = msg['m_responder']
            bits = tbe['m_dir_sharers']['m_bits']['_M_impl']['_M_start'][int(responder['type'])]['bits']
            raw = bits['_M_w']
            try: word = int(raw[int(responder['num'])//64])
            except gdb.error: word = int(raw)
            present = (word >> (int(responder['num'])%64)) & 1
            gdb.write('P6_CBWRDATA_I addr=%#x responder=%s present=%d req=%s\n' % (int(msg['m_addr']),str(responder),present,str(tbe['m_reqType'])))
            if not present: return False
            gdb.execute('print *in_msg_ptr')
            gdb.execute('print *m_tbe_ptr')
            gdb.execute('print this->m_machineID')
            return True
        except gdb.error as e: gdb.write('P6_GDB_ERROR '+str(e)+'\n')
        return False
EP('gem5::ruby::EPBackend::printOuterOrderState')
Drain('gem5::DrainManager::tryDrain')
Exit('gem5::exitSimLoop')
Data('build/ARM/mem/ruby/protocol/CHI/Cache_Controller.cc:7198')
end
handle SIGABRT stop print nopass
run
bt 18
python
f = gdb.newest_frame()
for i in range(18):
    if f is None: break
    name = f.name() or ''
    if 'UpdateDirState' in name or 'doTransition' in name:
        f.select()
        gdb.execute('info args')
        gdb.execute('info locals')
        for expr in ('*m_tbe_ptr','*in_msg_ptr','*tbe','addr','address'):
            try: gdb.execute('print '+expr)
            except gdb.error: pass
    f = f.older()
snapshot('debugger_stop')
end
quit
