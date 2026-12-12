set pagination off
set confirm off
set print object off
set max-value-size unlimited
python
import gdb,os,json
gdb.execute('file '+os.environ['RU_GUEST_ELF'])
gdb.execute('core-file '+os.environ['RU_GUEST_CORE'])
rows=[]
for thread in gdb.selected_inferior().threads():
    thread.switch();frame=gdb.newest_frame()
    for _ in range(30):
        if not frame:break
        frame.select();name=frame.name() or ''
        if name.startswith('star::Executor<') and name.endswith('::start'):
            try:
                tx=gdb.parse_and_eval('transaction._M_t._M_t._M_head_impl').dereference()
                row=dict(txn=int(tx['transaction_id']),abort_lock=bool(tx['abort_lock']),pendingResponses=int(tx['pendingResponses']),
                    commits=int(gdb.parse_and_eval('p6_commits')),last_seed=int(gdb.parse_and_eval('last_seed')),sets={})
                for setname in ('readSet','writeSet'):
                    v=tx[setname]['_M_impl'];p=v['_M_start'];entries=[]
                    for i in range(int(v['_M_finish']-p)):
                        x=p[i];bits=int(x['bitvec']);key=int(x['key'].cast(gdb.lookup_type('int').pointer()).dereference())
                        item=dict(index=i,key=key,bits=bits,read_held=bool(bits&2),write_held=bool(bits&4),read_request=bool(bits&8),write_request=bool(bits&16),
                            processed=bool(x['processed']),reference_counted=bool(x['reference_counted']),smeta=int(x['cached_migrated_row']),tid=int(x['tid']))
                        entries.append(item)
                    row['sets'][setname]=entries
                rows.append(row)
            except Exception as e:print('ERROR',e)
            break
        frame=frame.older()
json.dump(rows,open(os.environ['RU_TXN_OUT'],'w'),indent=2)
end
