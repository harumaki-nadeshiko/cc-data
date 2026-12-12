set pagination off
set confirm off
set sysroot /
set logging file /work/stall64-home-path.log
set logging on
attach 10
break cc::glob::UBCCController::processOuterRequest
condition 1 $rsi == 0x1001b2c0
continue
delete 1
python
import gdb
try:
    base=int(gdb.parse_and_eval('$pc'))-0xc2980
    for i in range(2500):
        pc=int(gdb.parse_and_eval('$pc'))
        if not 0xc2980 <= pc-base < 0xc9760:
            print('RETURN',hex(pc-base),gdb.parse_and_eval('$rax'));break
        print('PATH',hex(pc-base),gdb.execute('x/i $pc',to_string=True).strip())
        gdb.execute('nexti',to_string=True)
except Exception as exc: print('DIAG_ERROR',exc)
finally:gdb.execute('detach')
end
