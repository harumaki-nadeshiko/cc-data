set pagination off
set confirm off
set print elements 8
set breakpoint pending on
python
import gdb
manager = None
samples = 0
class Drain(gdb.Breakpoint):
    def stop(self):
        global manager
        manager = gdb.parse_and_eval('this')
        gdb.write('P6_DIAG_DRAIN_BEGIN\n')
        return False
class State(gdb.Breakpoint):
    def stop(self):
        global samples
        if manager is None: return False
        samples += 1
        if samples < 2: return False
        gdb.write('P6_DIAG_REMAINING '+str(manager.dereference()['_count'])+'\n')
        for _, ptr in gdb.default_visualizer(manager.dereference()['_allDrainable']).children():
            if 'Draining' not in str(ptr.dereference()['_drainState']): continue
            obj = ptr.cast(ptr.dynamic_type).dereference()
            gdb.write('P6_DIAG_OBJECT '+str(ptr.dynamic_type)+'\n')
            if 'o3::CPU' not in str(ptr.dynamic_type): continue
            for expr in ('_cpuId', '_status', 'activeThreads', 'instcount', 'instList', 'removeList',
                         'exitingThreads', 'tickEvent', 'threadExitEvent',
                         'bac.bacStatus', 'bac.stalls', 'fetch.fetchStatus', 'fetch.stalls',
                         'decode.decodeStatus', 'rename.renameStatus', 'rename.instsInProgress',
                         'iew.dispatchStatus', 'commit.drainPending', 'commit.drainImminent'):
                value = obj
                for field in expr.split('.'): value = value[field]
                gdb.write(expr+'='+str(value)+'\n')
        return True
Drain('gem5::DrainManager::tryDrain')
State('gem5::ruby::EPBackend::printOuterOrderState')
end
run
bt 8
quit
