set pagination off
set confirm off
set sysroot /
set print elements 8
set max-value-size 1048576
set print object off
set may-call-functions off
set auto-load python-scripts off
disable pretty-printer
python
import gdb,os,json,struct,time
pid=int(os.environ['RU_AUDIT_PID']);prefix=os.environ['RU_CAPTURE_PREFIX']
gdb.execute('file /proc/%d/exe'%pid)
gdb.execute('attach %d'%pid)
objects=int(gdb.parse_and_eval("&'gem5::SimObject::simObjectList'"))
gdb.execute('add-symbol-file /campaign/audit-frozen-types.o 0')
try:
    inf=gdb.selected_inferior()
    def vec(v):
        d=v['_M_impl'];p=d['_M_start'];count=int(d['_M_finish']-p)
        if not 0<=count<=16384:raise RuntimeError('invalid vector size '+str(count))
        return [p[i] for i in range(count)]
    def unq(v):return v['_M_t']['_M_t']['_M_head_impl']
    def u64(a):return struct.unpack('<Q',inf.read_memory(a,8))[0]
    v=gdb.Value(objects).cast(gdb.parse_and_eval('ru_objects').type.pointer()).dereference()
    cpus=[];mems=[];caches=[]
    for ptr in vec(v):
        name=ptr.dereference()['_name']['_M_dataplus']['_M_p'].string()
        if name.startswith('system.cpu') and name[10:].isdigit():cpus.append((name,ptr.cast(gdb.parse_and_eval('ru_cpu').type).dereference()))
        if '.dram' in name or name.startswith('system.mem'):
            try:
                m=ptr.cast(gdb.parse_and_eval('ru_mem').type).dereference()
                lo=int(m['range']['_start']);hi=int(m['range']['_end']);addr=int(m['pmemAddr'])
                if addr and hi>lo:mems.append((lo,hi,addr,name))
            except Exception:pass
        if name.endswith(('cache','l1d','l2','l3')):
            try:caches.append((name,ptr.cast(gdb.parse_and_eval('ru_cache').type).dereference()))
            except Exception:pass
    print('FROZEN_WALL',time.time(),'PID',pid,'CPUS',len(cpus),'MEMS',mems)
    pages={};threads=[];cachelines=[]
    for name,cpu in cpus:
        try:
            ts=vec(cpu['thread'])[0];thread=ts.dereference();proc=thread['process'].dereference()
            regsmap=cpu['commitRenameMap']['_M_elems'][0]['renameMaps']['_M_elems'][0]['map']
            ids=vec(regsmap);rf=cpu['regFile']['intRegFile'];raw=int(rf['data']['_M_impl']['_M_start']);shift=int(rf['_regShift'])
            isa=vec(cpu['isa'])[0].cast(gdb.parse_and_eval('ru_arm_isa').type).dereference()
            mapping=isa['intRegMap']
            indices=[int(mapping[i]['regIdx']) for i in range(31)]+[38]
            regs=[u64(raw+(int(ids[i].dereference()['regIdx'])<<shift)) for i in indices]
            pcptr=unq(cpu['commit']['pc'][0]);pc=pcptr.cast(gdb.parse_and_eval('ru_arm_pc').type).dereference()
            pcval=int(pc['_pc']);pidguest=int(proc['_pid'])
            print('THREAD',name,'PID',pidguest,'PC',hex(pcval),'REGS',[hex(x) for x in regs])
            threads.append(dict(cpu=name,pid=pidguest,pc=pcval,regs=regs,status=int(thread['_status'])))
            pt=proc['pTable'].dereference()['pTable'];hashtable=pt['_M_h'];node=hashtable['_M_before_begin']['_M_nxt']
            pair=gdb.lookup_type('gem5::EmulationPageTable::Entry')
            visited=set()
            while int(node):
                address=int(node);va=u64(address+8);pa=u64(address+16)
                if address in visited or len(visited)>20000:raise RuntimeError('page table cycle/bound')
                visited.add(address)
                if va<0xffff00000000 or (va&0x7ffffff)<0x80000:pages[va]=pa
                node=node.dereference()['_M_nxt']
        except Exception as e:print('THREAD_CAPTURE_ERROR',name,e)
    for name,cache in caches:
        try:
            sets=cache['m_cache'].cast(gdb.parse_and_eval('ru_cache_sets').type)
            for set_ in vec(sets):
                for entry in vec(set_.cast(gdb.parse_and_eval('ru_cache_set').type)):
                    if not int(entry):continue
                    ce=entry.cast(gdb.parse_and_eval('ru_entry').type).dereference()
                    pa=int(ce['m_Address']);block=ce['m_DataBlk'];ptr=int(block['m_data'])
                    if ptr and int(block['m_block_size'])==64:
                        cachelines.append((name,pa,str(ce['m_state']),str(ce['m_Permission']),bytes(inf.read_memory(ptr,64))))
        except Exception as e:print('CACHE_DECODE_ERROR',name,e)
    prefix=os.environ['RU_CAPTURE_PREFIX']
    print('SNAPSHOT_OUTPUT',prefix,'PAGES',len(pages))
    meta=open(prefix+'.snapshot.txt','w');data=open(prefix+'.snapshot.bin','wb');offset=0
    for t in threads:
        meta.write('THREAD %s %d %d 0 %x %s\n'%(t['cpu'][10:],t['pid'],t['status'],t['pc'],' '.join('%x'%x for x in t['regs'])))
    for va,pa in pages.items():
        for lo,hi,addr,name in mems:
            if lo<=pa and pa+4096<=hi:
                try:b=bytes(inf.read_memory(addr+pa-lo,4096))
                except Exception:break
                # Overlay private pages with captured valid cache lines. The
                # raw candidates and states are retained separately below.
                if va<0xffff00000000:
                    b=bytearray(b)
                    for name,line,state,permission,content in sorted(cachelines,key=lambda x:('l1d' in x[0], 'l2' in x[0])):
                        if pa<=line<pa+4096 and not any(s in permission for s in ('Invalid','NotPresent')):
                            at=line-pa;b[at:at+64]=content
                data.write(b);meta.write('PAGE %x %x %d\n'%(va,pa,offset));offset+=4096;break
    meta.write('END bytes=%d\n'%offset);meta.close();data.close()
    json.dump(dict(threads=threads,pages=pages,memory_ranges=mems),open(prefix+'.registers.json','w'),indent=2)
    # Raw cache lines remain distinct from backing memory; never claim a
    # backing page alone is a coherent shared metadata observation.
    cacheout=open(prefix+'.cache.txt','w')
    for name,pa,state,permission,content in cachelines:
        cacheout.write('%s pa=%#x state=%s permission=%s data=%s\n'%(name,pa,state,permission,content.hex()))
    cacheout.close()
except Exception as e:print('FROZEN_CAPTURE_ERROR',e)
finally:
    gdb.execute('detach')
end
