set pagination off
set confirm off
set print pretty on
set breakpoint pending on
break gem5::ArmISA::UndefinedInstruction::invoke
run
bt 16
info args
print *tc
print *inst.data
print *(gem5::o3::ThreadContext*)tc
up 1
print *head_inst.data
python
pc = gdb.default_visualizer(gdb.parse_and_eval('head_inst.data->pc'))
for name, value in pc.children():
    gdb.write('FAULT_PC_STATE ' + str(value.cast(gdb.lookup_type('gem5::ArmISA::PCState').pointer()).dereference()) + '\n')
end
print *head_inst.data->thread
python
table = gdb.parse_and_eval('head_inst.data->thread->process->pTable->pTable')
items = list(gdb.default_visualizer(table).children())
rows = []
for i in range(0, len(items), 2):
    va = int(items[i][1]); entry = items[i+1][1]
    pa = int(entry['paddr'])
    rows.append((va, pa))
fault_va = 0x5622e4
fault_pa = next(pa + (fault_va & 4095) for va, pa in rows if va == (fault_va & ~4095))
gdb.write('FAULT_TRANSLATION va=%#x pa=%#x\n' % (fault_va, fault_pa))
for va, pa in rows:
    if pa == (fault_pa & ~4095): gdb.write('ALIAS va=%#x pa=%#x\n' % (va, pa))
end
info locals
quit
