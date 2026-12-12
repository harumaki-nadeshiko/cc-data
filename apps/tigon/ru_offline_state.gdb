set pagination off
set confirm off
set print elements 20
python
import gdb,os
gdb.execute('file '+os.environ['RU_GUEST_ELF'])
gdb.execute('core-file '+os.environ['RU_GUEST_CORE'])
def show(v,names):
    for name in names:
        try:print('FIELD',name,v[name])
        except gdb.error:pass
def unq(v):
    for f in v.type.strip_typedefs().fields():
        if f.name=='_M_t':
            t=v['_M_t']
            try:return t['_M_t']['_M_head_impl']
            except gdb.error:pass
    raise RuntimeError('unique_ptr unresolved')
for thread in gdb.selected_inferior().threads():
    thread.switch();print('THREAD',thread.num,thread.ptid)
    gdb.execute('bt 24')
    frame=gdb.newest_frame()
    for n in range(24):
        if not frame:break
        frame.select();name=frame.name() or ''
        if name.startswith('star::Executor<') and name.endswith('::start'):
            print('EXECUTOR_FRAME',n)
            gdb.execute('info locals')
            try:
                ex=gdb.parse_and_eval('*this')
                print('EXECUTOR',gdb.parse_and_eval('this'))
                show(ex,('coordinator_id','id','transaction','n_commit','n_abort_lock','n_abort_read_validation','last_seed'))
                # GDB's unique_ptr visualizer avoids executing get().
                tx=gdb.parse_and_eval('transaction._M_t._M_t._M_head_impl')
                print('TRANSACTION_PTR',tx)
                if int(tx):
                    obj=tx.dereference();show(obj,('transaction_id','tid','abort_lock','abort_read_validation','pendingResponses','readSet','writeSet'))
                    try:
                        derived=tx.cast(gdb.lookup_type('star::ycsb::ReadModifyWrite<star::TwoPLPashaTransaction>').pointer()).dereference()
                        print('QUERY',derived['query'])
                    except gdb.error:pass
                    for setname in ('readSet','writeSet'):
                        vec=obj[setname]['_M_impl'];start=vec['_M_start'];finish=vec['_M_finish']
                        count=int(finish-start);print('SET',setname,'SIZE',count)
                        for i in range(min(count,32)):
                            item=start[i];print('KEY',setname,i,item)
                            try:
                                key=item['key'];print('KEY_VALUE',int(key),key.cast(gdb.lookup_type('int').pointer()).dereference())
                                migrated=item['cached_migrated_row']
                                if int(migrated):
                                    sm=migrated.cast(gdb.lookup_type('star::TwoPLPashaMetadataShared').pointer()).dereference()
                                    print('ADVISORY_FUNCTIONAL_READ_NOT_COHERENT_PROOF',hex(int(migrated)),sm)
                                    word=int(sm['atomic_word']['value_'])
                                    print('ADVISORY_LOCK_WORD',hex(word),'latch',(word>>63)&1,'write',(word>>41)&1,'readers',(word>>42)&31,
                                        'compact_scc_offset',hex(word&((1<<37)-1)))
                            except gdb.error as e:print('KEY_UNAVAILABLE',e)
            except Exception as e:print('EX_ERROR',e)
        if 'TwoPLPasha' in name:
            print('TWOPL_FRAME',n,name)
            for e in ('smeta','lmeta','migrated_row','key','tid','success','value'):
                try:print('LOCAL',e,gdb.parse_and_eval(e))
                except gdb.error:pass
        frame=frame.older()
end
