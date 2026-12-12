set pagination off
set confirm off
set print pretty on
set print elements 32
set breakpoint pending on
python
import gdb
class Sample(gdb.Breakpoint):
    count=0
    def stop(self):
        self.count+=1
        return self.count==20
Sample('gem5::ruby::EPBackend::printOuterOrderState')
end
run
print this->_outerOrder
print this->_pendingReadTxns
print this->_pendingGrantTxns
print this->_archStoreQueues
print this->_atomicSequencers
python
cpus=gdb.parse_and_eval('gem5::BaseCPU::cpuList')
for _,ptr in gdb.default_visualizer(cpus).children():
    cpu=ptr.cast(gdb.lookup_type('gem5::o3::CPU').pointer()).dereference()
    gdb.write('P6_CPU '+str(cpu['_cpuId'])+'\n')
    for name in ('instcount','_status','activeThreads','commit','rob'):
        gdb.write(name+'='+str(cpu[name])+'\n')
end
quit
