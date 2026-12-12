set pagination off
set confirm off
set print elements 16
set sysroot /
python
import gdb, os, time
gdb.execute('set logging file /work/stall64-node%s-%d.gdb.log' % (os.environ.get('P6_DIAG_PID', '22'), time.time()))
gdb.execute('set logging on')
pid = int(os.environ.get('P6_DIAG_PID', '22'))
gdb.execute('attach %d' % pid)
try:
    objects_addr = int(gdb.parse_and_eval("&'gem5::SimObject::simObjectList'"))
    # The fast executable has symbols but no DWARF. Use opt only for types;
    # never use opt symbol addresses to access the fast process or call code.
    # IMPORTANT: NDEBUG can change layouts. EP identities are corroborated
    # independently at the UBIO function ABI; other decoded layouts are advisory.
    gdb.execute('symbol-file /symbols/build/tigon/stability-study/gem5-validate.opt')
    typ = gdb.lookup_type('gem5::SimObject::SimObjectList')
    objects = gdb.Value(objects_addr).cast(typ.pointer()).dereference()
    start = objects['_M_impl']['_M_start']
    count = int(objects['_M_impl']['_M_finish'] - start)
    print('OBJECT_COUNT', count)
    assert 0 < count < 10000
    def fields(value, names):
        for key in names:
            try: print(key, value[key])
            except Exception as exc: print('FIELD_ERROR', key, exc)
    def pairs(value):
        tree = value['_M_t']
        pt = tree.type.strip_typedefs().template_argument(1)
        def walk(p):
            if not int(p): return
            node = p.dereference()
            yield from walk(node['_M_left'])
            pair = gdb.Value(int(p)+32).cast(pt.pointer()).dereference()
            yield pair['first'], pair['second']
            yield from walk(node['_M_right'])
        return walk(tree['_M_impl']['_M_header']['_M_parent'])
    for i in range(count):
        ptr = start[i]
        obj = ptr.dereference()
        try:
            name = obj['_name']['_M_dataplus']['_M_p'].string()
        except Exception as exc:
            print('NAME_ERROR', i, exc)
            continue
        if name.endswith('ep_backend'):
            print('OBJECT', name, hex(int(ptr)))
            ep = ptr.cast(gdb.lookup_type('gem5::ruby::EPBackend').pointer()).dereference()
            fields(ep, ('_nodeId','_pendingReadTxns','_pendingGrantTxns','_orderChildren','_orderFences','_archStoreQueues'))
            for key, state in pairs(ep['_outerOrder']['_streams']):
                print('STREAM', key)
                fields(state, ('next','visible','completed','entries'))
        if 'ub_adapter' in name:
            print('OBJECT', name, hex(int(ptr)))
            ad = ptr.cast(gdb.lookup_type('gem5::ruby::UBAdapter').pointer()).dereference()
            fields(ad, ('_nodeId','_inflightReadReqs','_pendingByReqId','_readyResponses','_ordinaryRetries','_pendingAtomics','_atomicProbes','_inflightHAPermissionReqs','_port'))
        if name.endswith('.l2') or name.endswith('.l1d') or '.hnf_' in name and name.endswith('.ctrl'):
            print('CACHE', name, hex(int(ptr)))
            try:
                ca = ptr.cast(gdb.lookup_type('gem5::ruby::CHI::Cache_Controller').pointer()).dereference()
                for key in ('m_TBEs_ptr','m_snpTBEs_ptr','m_replTBEs_ptr','m_storTBEs_ptr','m_storSnpTBEs_ptr'):
                    try: print('TBE_TABLE', key, ca[key].dereference())
                    except Exception as exc: print('TBE_ERROR', key, exc)
            except Exception as exc: print('CACHE_ERROR', exc)
except Exception as exc:
    print('DIAG_ERROR', exc)
finally:
    gdb.execute('detach')
end
