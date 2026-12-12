set pagination off
set confirm off
set sysroot /
set print elements 8
set print object off
set max-value-size 1048576
set may-call-functions off
set auto-load python-scripts off
disable pretty-printer
python
import gdb,os,time
pid=int(os.environ['RU_AUDIT_PID'])
gdb.execute('file /proc/%d/exe'%pid)
gdb.execute('attach %d'%pid)
instances=int(gdb.parse_and_eval("&'gem5::ruby::EPBackend::_backendInstances'"))
gdb.execute('add-symbol-file /campaign/audit-ep-types.o 0')
try:
    def pairs(m):
        t=m['_M_t'];v=t.type.strip_typedefs().template_argument(1)
        seen=set()
        def walk(p,depth=0):
            if not int(p):return
            if int(p) in seen or len(seen)>=4096 or depth>=64:
                raise RuntimeError('bounded map traversal: cycle/size/depth')
            seen.add(int(p))
            n=p.dereference();yield from walk(n['_M_left'],depth+1)
            q=gdb.Value(int(p)+32).cast(v.pointer()).dereference()
            try:yield q['first'],q['second']
            except gdb.error:print('UNDECODED_PAIR',q.type)
            yield from walk(n['_M_right'],depth+1)
        return walk(t['_M_impl']['_M_header']['_M_parent'])
    typ=gdb.parse_and_eval('ru_ep_instances').type
    m=gdb.Value(instances).cast(typ.pointer()).dereference()
    print('CAPTURE_WALL',time.time())
    for key,ptr in pairs(m):
        ep=ptr.dereference();print('EP',key,ptr)
        for name in ('_pendingReadTxns','_pendingGrantTxns','_ruRecoveries','_ruPredecessors','_orderChildren','_orderFences'):
            print('MAP',name)
            for i,(k,v) in enumerate(pairs(ep[name])):
                if i>=24:print('TRUNCATED');break
                print('ENTRY',k,v)
        for stream,state in pairs(ep['_outerOrder']['_streams']):
            entries=state['entries'];count=int(entries['_M_t']['_M_impl']['_M_node_count'])
            if not count:continue
            print('STREAM',stream,'next',state['next'],'completed',state['completed'],'count',count)
            for i,(seq,entry) in enumerate(pairs(entries)):
                if i>=4:break
                print('HEAD',seq,entry)
        vec=ep['_ubAdapters']['_M_impl'];p=vec['_M_start']
        for i in range(int(vec['_M_finish']-p)):
            if not int(p[i]):continue
            ad=p[i].dereference();print('ADAPTER',i)
            for name in ('_readRequests','_inflightReadReqs','_pendingByReqId','_readyResponses','_ordinaryRetries','_pendingAtomics'):
                try:
                    print('ADAPTER_MAP',name)
                    for j,(k,v) in enumerate(pairs(ad[name])):
                        if j>=12:break
                        print('ADAPTER_ENTRY',k,v)
                except gdb.error as e:print('ADAPTER_ERROR',e)
except Exception as e:print('EP_AUDIT_ERROR',e)
finally:
    gdb.execute('detach')
end
