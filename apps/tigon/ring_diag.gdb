set pagination off
set confirm off
set print pretty on
set print elements 64
python
import gdb
def pairs(value):
    tree=value['_M_t']; typ=tree.type.strip_typedefs().template_argument(1)
    rows=[]
    def visit(p):
        if not int(p): return
        node=p.dereference(); visit(node['_M_left'])
        v=gdb.Value(int(p)+32).cast(typ.pointer()).dereference()
        rows.append((v['first'],v['second']));visit(node['_M_right'])
    visit(tree['_M_impl']['_M_header']['_M_parent'])
    return rows
class Sample(gdb.Breakpoint):
    count=0
    def stop(self):
        self.count+=1
        return self.count==120
Sample('gem5::ruby::EPBackend::printOuterOrderState')
end
run
python
if gdb.selected_inferior().pid == 0:
    gdb.execute('quit 0')
ep=gdb.parse_and_eval('*this')
gdb.write('P6 RING DIAG node='+str(ep['_nodeId'])+'\n')
for stream,state in pairs(ep['_outerOrder']['_streams']):
    for seq,entry in pairs(state['entries']):
        gdb.write('P6 PENDING stream='+str(stream)+' seq='+str(seq)+' entry='+str(entry)+'\n')
for key in ('_pendingReadTxns','_pendingGrantTxns','_orderChildren','_orderFences','_archStoreQueues'):
    gdb.write(key+'='+str(ep[key])+'\n')
# Inspect actual cache copies rather than stale DRAM backing: ring0/1 compact
# headers occupy 0x100100c0/0x10010100; include slot headers (1024B stride).
targets={0x100100c0,0x10010100,0x10010140}
targets.update(0x10010180+i*1024 for i in range(8))
targets.update(0x100121c0+i*1024 for i in range(8))
targets.update(x+(int(ep['_nodeId'])<<40) for x in list(targets))
ruby=ep['_ruby_system'].dereference()
controllers=[p for _,p in gdb.default_visualizer(ruby['m_abs_cntrl_vec']).children()]
for _,table in gdb.default_visualizer(ruby['m_abstract_controls']).children():
    controllers += [p for _,p in pairs(table)]
gdb.write('P6 CONTROLLERS %d\n'%len(controllers))
for ptr in controllers:
    if 'Cache_Controller' not in str(ptr.dynamic_type): continue
    ctrl=ptr.cast(ptr.dynamic_type).dereference()
    cache=ctrl['m_cache_ptr']
    if not int(cache):continue
    for _,ways in gdb.default_visualizer(cache.dereference()['m_cache']).children():
        for _,entry in gdb.default_visualizer(ways).children():
            if not int(entry):continue
            try:
                e=entry.cast(gdb.lookup_type('gem5::ruby::CHI::Cache_CacheEntry').pointer()).dereference()
                addr=int(e['m_Address'])
                if addr not in targets:continue
                data=bytes(gdb.selected_inferior().read_memory(e['m_DataBlk']['m_data'],64))
                gdb.write('P6 CACHE_COPY controller='+str(ctrl['m_machineID'])+' addr=%#x state=%s bytes=%s\n'%(addr,str(e['m_state']),data.hex()))
            except gdb.error as error:gdb.write('CACHE_ERROR '+str(error)+'\n');break
for _,ptr in gdb.default_visualizer(gdb.parse_and_eval('gem5::BaseCPU::cpuList')).children():
    cpu=ptr.cast(gdb.lookup_type('gem5::o3::CPU').pointer()).dereference()
    gdb.write('P6 CPU id='+str(cpu['_cpuId'])+' status='+str(cpu['_status'])+'\n')
    for _,pc in gdb.default_visualizer(cpu['commit']['pc'][0]).children():
        gdb.write('PC '+str(pc.cast(gdb.lookup_type('gem5::ArmISA::PCState').pointer()).dereference())+'\n')
end
quit
