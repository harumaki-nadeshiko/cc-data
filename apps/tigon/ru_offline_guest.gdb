set pagination off
set confirm off
set print elements 12
set print pretty on
python
import gdb,os
gdb.execute('file '+os.environ['RU_GUEST_ELF'])
gdb.execute('core-file '+os.environ['RU_GUEST_CORE'])
gdb.execute('info threads')
for thread in gdb.selected_inferior().threads():
    thread.switch();print('GUEST_THREAD',thread.num,thread.ptid)
    gdb.execute('info registers x0 x1 x2 x3 x19 x20 x21 x22 x23 x24 x25 x26 x27 x28 x29 x30 sp pc')
    gdb.execute('bt 30')
    frame=gdb.newest_frame()
    for n in range(30):
        if not frame:break
        frame.select();name=frame.name() or ''
        if any(s in name for s in ('Executor','TwoPLPasha','Migration','Transaction','YCSB')):
            print('FRAME',n,name);gdb.execute('info args');gdb.execute('info locals')
            for e in ('*this','*txn','*smeta','*lmeta','*transaction','*transaction.get()'):
                try:print('VALUE',e,gdb.parse_and_eval(e))
                except gdb.error as x:print('UNAVAILABLE',e,x)
        frame=frame.older()
end
