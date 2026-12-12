set pagination off
set confirm off
set print elements 64
set sysroot /
set print object off
set max-value-size 1048576
set may-call-functions off
set auto-load python-scripts off
disable pretty-printer
python
import gdb, os, json, time
pid=int(os.environ['RU_AUDIT_PID'])
gdb.execute('file /proc/%d/exe'%pid)
gdb.execute('attach %d'%pid)
instances=int(gdb.parse_and_eval("&'cc::glob::UBCCController::_instances'"))
gdb.execute('add-symbol-file /campaign/audit-types.o 0')
try:
    typ=gdb.lookup_type('cc::glob::UBCCController')
    def pairs(m):
        t=m['_M_t'];v=t.type.strip_typedefs().template_argument(1)
        seen=set()
        def walk(p,depth=0):
            if not int(p):return
            if int(p) in seen or len(seen)>=8192 or depth>=64:
                raise RuntimeError('bounded map traversal')
            seen.add(int(p));n=p.dereference()
            yield from walk(n['_M_left'],depth+1)
            q=gdb.Value(int(p)+32).cast(v.pointer()).dereference()
            yield q['first'],q['second']
            yield from walk(n['_M_right'],depth+1)
        return walk(t['_M_impl']['_M_header']['_M_parent'])
    mt=gdb.parse_and_eval('ru_audit_instances').type
    m=gdb.Value(instances).cast(mt.pointer()).dereference()
    print('ATOMIC_AUDIT_WALL',time.time(),'PID',pid)
    for key,ptr in pairs(m):
        obj=ptr.cast(typ.pointer()).dereference()
        print('HOME',key,'NODE',obj['_nodeId'],'SOCKET',obj['_socketId'])
        live=obj['_atomicLiveness']
        print('LIVENESS lines',live['lines']['_M_t']['_M_impl']['_M_node_count'])
        for line,state in pairs(live['lines']):
            print('LIVE_LINE',hex(int(line)),'turn',bool(state['turn']))
            print('LIVE_QUEUE',state['queue'])
            if bool(state['turn']): print('LIVE_TURN',state['turn'])
        for name in ('_pendingRequesters','_atomics'):
            value=obj[name]
            print('COUNT',name,value['_M_t']['_M_impl']['_M_node_count'])
            for pa,st in pairs(value):
                print('ENTRY',name,hex(int(pa)),st)
except Exception as exc:
    print('ATOMIC_AUDIT_ERROR',exc)
finally:
    gdb.execute('detach')
end
