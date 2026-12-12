set pagination off
set confirm off
set sysroot /
python
import gdb, os, struct, time
pid=int(os.environ.get('P6_DIAG_PID','10'))
gdb.execute('set logging file /work/stall64-ubio%s-%d.gdb.log' % (pid,time.time()))
gdb.execute('set logging on')
gdb.execute('attach %d'%pid)
try:
    inf=gdb.selected_inferior()
    def u64(a): return struct.unpack('<Q',inf.read_memory(a,8))[0]
    def nodes(m):
        def walk(p):
            if not p:return
            yield from walk(u64(p+16))
            yield p
            yield from walk(u64(p+24))
        assert u64(m+40)<100000
        return walk(u64(m+16))
    m=int(gdb.parse_and_eval("&'cc::glob::UBCCController::_instances'"))
    for p in nodes(m):
        obj=u64(p+40)
        print('UBCC_OBJECT',hex(obj),'instance_key',hex(u64(p+32)))
        # Offsets read from this exact ubio's UBCCController::wakeup disassembly.
        print('STATE', 'last_state_tick',u64(obj+0x29f8),'dir',u64(obj+0x668),'outstanding',u64(obj+0x1798))
        for label,off in [('tombstones',0x17a0),('resident_waiters',0x1880),('pending_requesters',0x1850),('outstanding',0x1770)]:
            print('MAP',label,'lines',u64(obj+off+40))
            for i,p in enumerate(nodes(obj+off)):
                if i>=20: print('TRUNCATED');break
                print('ENTRY',label,'key',hex(u64(p+32)),'node',hex(p),'raw',bytes(inf.read_memory(p+40,160)).hex())
        print('CAPACITY',u64(obj+0x630))
        print('COMPLETED_READ_IDENTITIES',u64(obj+0x17d0+40))
        for p in nodes(obj+0x17d0):
            raw=bytes(inf.read_memory(p+32,24))
            req,socket,node,line=struct.unpack('<QiiQ',raw)
            if line==0x1001b2c0:
                print('COMPLETED_TARGET',hex(line),node,socket,req,raw.hex())
except Exception as exc: print('DIAG_ERROR',exc)
finally: gdb.execute('detach')
end
