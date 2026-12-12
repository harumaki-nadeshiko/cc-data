set pagination off
set confirm off
set print pretty on
set print elements 64
set breakpoint pending on
break build/ARM/mem/ruby/protocol/CHI/Cache_Transitions.cc:3053
handle SIGABRT stop print nopass
run
python
import gdb
if gdb.selected_inferior().pid == 0: gdb.execute('quit 0')
end
bt 18
info args
print this->m_machineID
print *m_tbe_ptr
print *m_cache_entry_ptr
print *this->m_rspIn_ptr
print *this->m_TBEs_ptr
print *this->m_snpTBEs_ptr
print *this->m_replTBEs_ptr
quit
