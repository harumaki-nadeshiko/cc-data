set pagination off
set confirm off
set print pretty on
set print elements 48
set breakpoint pending on
handle SIGABRT stop print nopass
break build/ARM/mem/ruby/protocol/CHI/Cache_Wakeup.cc:140
condition 1 tbe != 0 && tbe->m_is_snp_tbe && tbe->m_is_req_hazard && (in_msg_ptr->m_type == gem5::ruby::CHI::CHIResponseType_SnpResp_I || in_msg_ptr->m_type == gem5::ruby::CHI::CHIResponseType_SnpResp_SC)
break build/ARM/mem/ruby/protocol/CHI/Cache_Wakeup.cc:208
condition 2 dtbe != 0 && dtbe->m_is_snp_tbe && dtbe->m_is_req_hazard && (in_msg_ptr->m_type == gem5::ruby::CHI::CHIDataType_SnpRespData_I_PD || in_msg_ptr->m_type == gem5::ruby::CHI::CHIDataType_SnpRespData_SC_PD)
run
python
import gdb
if gdb.selected_inferior().pid==0:gdb.execute('quit 0')
gdb.execute('bt 12')
gdb.execute('info args')
gdb.execute('info locals')
for expr in ('*in_msg_ptr','*tbe','*dtbe','this->m_machineID','*this->m_TBEs_ptr','*this->m_snpTBEs_ptr'):
    try:gdb.execute('print '+expr)
    except gdb.error as e:gdb.write(str(e)+'\n')
end
quit
