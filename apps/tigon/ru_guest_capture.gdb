set pagination off
set confirm off
set print elements 12
set auto-load safe-path /
set may-write-registers off
set may-write-memory off
set breakpoint auto-hw on
set architecture aarch64
python
import gdb, os, time
gdb.execute('file /work/build/tigon/bench_ycsb.elf')
gdb.execute('target remote 127.0.0.1:'+os.environ.get('RU_GDB_PORT','7000'))
print('GUEST_CAPTURE_WALL',time.time())
gdb.execute('info threads')
for thread in gdb.selected_inferior().threads():
    thread.switch()
    print('GUEST_THREAD',thread.num,thread.ptid)
    gdb.execute('info registers x0 x1 x2 x3 x19 x20 x21 x22 x23 x24 x25 x26 x27 x28 x29 x30 sp pc')
    gdb.execute('bt 24')
    frame=gdb.newest_frame()
    for index in range(24):
        if not frame:break
        frame.select();name=frame.name() or ''
        if any(s in name for s in ('Executor','TwoPLPasha','Migration','transaction')):
            print('GUEST_FRAME',index,name)
            gdb.execute('info args');gdb.execute('info locals')
            for expr in ('*this','*transaction','*txn','readSet','writeSet','*smeta','*lmeta'):
                try:print('VALUE',expr,gdb.parse_and_eval(expr))
                except gdb.error:pass
        frame=frame.older()
gdb.execute('detach')
end
quit
