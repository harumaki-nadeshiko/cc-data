"""GDB Python: stop only at invalid transition, read state without inferior calls."""
import gdb
import json
import os
from pathlib import Path

def show(expr):
    try: return gdb.execute('print '+expr,to_string=True)
    except Exception as e:return 'UNAVAILABLE '+expr+': '+str(e)+'\n'

class InvalidTransition(gdb.Breakpoint):
    def stop(self):
        target=Path(os.environ['P5_GDB_SNAPSHOT'])
        with target.open('w') as out:
            out.write(gdb.execute('bt 12',to_string=True))
            out.write(gdb.execute('info args',to_string=True))
            out.write(gdb.execute('info locals',to_string=True))
            for expr in ('addr','event','state','next_state','this->m_version',
                         '*m_tbe_ptr','*m_cache_entry_ptr',
                         '*this->m_TBEs_ptr','*this->m_replTBEs_ptr','*this->m_snpTBEs_ptr',
                         '*this->m_directory_ptr',
                         '*((gem5::ruby::CHI::CHIResponseMsg*)this->m_rspIn_ptr->m_prio_heap._M_impl._M_start[0]._M_ptr)'):
                out.write('\nEXPR '+expr+'\n'+show(expr))
            # PC snapshots through the actual O3 SimpleThread architecture state.
            for expr in ('gem5::System::systemList','gem5::BaseCPU::cpuList'):
                out.write('\nEXPR '+expr+'\n'+show(expr))
            try:
                cpus=gdb.parse_and_eval('gem5::BaseCPU::cpuList')
                begin=cpus['_M_impl']['_M_start'];end=cpus['_M_impl']['_M_finish']
                for i in range(int(end-begin)):
                    cpu=(begin+i).dereference().cast(gdb.lookup_type('gem5::o3::CPU').pointer())
                    out.write('\nCPU '+str(i)+'\n')
                    out.write(show('((gem5::o3::CPU*)'+str(int(cpu))+')->commit.pc[0]'))
                    # libstdc++ unique_ptr debugger printer exposes pointee via _M_t tuple.
                    pc=cpu.dereference()['commit']['pc'][0]
                    out.write(str(pc)+'\n')
                    visual=gdb.default_visualizer(pc)
                    if visual:
                        for label,value in visual.children():
                            if value.type.code==gdb.TYPE_CODE_PTR and int(value):
                                out.write('ARCH_PC '+str(value.dereference().cast(value.dynamic_type.target()))+'\n')
                    out.write(show('*((gem5::o3::CPU*)'+str(int(cpu))+')->thread._M_impl._M_start[0]'))
            except Exception as e:out.write('CPU snapshot unavailable: '+str(e)+'\n')
        gdb.write('P5 GDB snapshot saved '+str(target)+'\n')
        # Returning false resumes the original panic; no register/state mutation.
        return False

gdb.execute('set pagination off')
gdb.execute('set print pretty on')
gdb.execute('set print elements 0')
gdb.execute('set print repeats 8')
gdb.execute('handle SIGUSR1 nostop noprint pass')
gdb.execute('handle SIGUSR2 nostop noprint pass')
path=Path(os.environ['P5_TRANSITIONS_SOURCE'])
lines=path.read_text().splitlines()
line=next(i for i,s in enumerate(lines,1) if 'panic("Invalid transition' in s)
InvalidTransition(str(path)+':'+str(line))
gdb.execute('run')
