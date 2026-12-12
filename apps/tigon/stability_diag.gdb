set pagination off
set confirm off
set print pretty on
set print elements 32
set breakpoint pending on
handle SIGABRT stop print nopass
break build/ARM/mem/ruby/protocol/CHI/Cache_Transitions.cc:3053
run
python
import gdb,collections
if gdb.selected_inferior().pid==0:gdb.execute('quit 0')
gdb.execute('bt 20')
f=gdb.newest_frame()
while f:
    name=f.name() or ''
    if 'doTransitionWorker' in name:
        f.select();gdb.execute('info args');gdb.execute('info locals')
        for expr in ('this->m_machineID','*m_tbe_ptr','*m_cache_entry_ptr','*this->m_rspIn_ptr','*this->m_datIn_ptr','*this->m_TBEs_ptr','*this->m_snpTBEs_ptr','*this->m_replTBEs_ptr'):
            try:gdb.execute('print '+expr)
            except gdb.error as e:gdb.write(str(e)+'\n')
        break
    if 'DynInst::DynInst' in name:
        f.select();gdb.execute('info args')
        try:
            cpu=gdb.parse_and_eval('this->cpu')
            gdb.write('P6_DYNINST_CPU '+str(cpu.dereference()['_cpuId'])+' count='+str(cpu.dereference()['instcount'])+'\n')
            gdb.execute('print *this->staticInst.data')
            entries=list(gdb.default_visualizer(cpu.dereference()['instList']).children())
            gdb.write('P6_INSTLIST size=%d\n'%len(entries))
            groups=collections.Counter()
            for _,ptr in entries:
                inst=ptr['data'].dereference()
                label=str(inst['staticInst']['data'].dereference()['mnemonic'])
                groups[label]+=1
            gdb.write('P6_INSTLIST_MNEMONICS '+str(groups)+'\n')
            for _,ptr in entries[-12:]:gdb.write('P6_INST '+str(ptr['data'].dereference())+'\n')
        except (gdb.error,AttributeError) as e:gdb.write('P6_DIAG_ERROR '+str(e)+'\n')
        break
    f=f.older()
end
quit
