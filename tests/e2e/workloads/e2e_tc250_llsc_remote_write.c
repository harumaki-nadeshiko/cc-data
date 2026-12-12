/* Deterministic handshake: LL < ready < remote store < done < SC.
 * Control words occupy separate cache lines; no syscall/context switch is
 * permitted inside the exclusive interval. Seed: 250 (fixed sequence).
 */
#include "dsm_access.h"
#include "e2e_common.h"
#ifndef SE_ROUNDS
#define SE_ROUNDS 5000
#endif
#if SE_ROUNDS < 1 || SE_ROUNDS > 1000000
#error "SE_ROUNDS must be in [1, 1000000]"
#endif

int main(int argc, char **argv)
{
    int node = argc > 1 ? parse_int(argv[1]) : 0;
    int cpu = argc > 2 ? parse_int(argv[2]) : 0;
    const unsigned rounds=argc>3 ? (unsigned)parse_int(argv[3]):SE_ROUNDS;
    if (cpu % 4) {
        _exit_program(0);
        return 0;
    }
    volatile uint32_t *p = dsm_addr(1, 0x40000);
    volatile uint32_t *ready = dsm_addr(0, 0x40100);
    volatile uint32_t *done = dsm_addr(1, 0x40200);
    emit_e2e_meta(node, "TC250");
    if (node == 0) {
        *p = 250;
        *ready = 0;
        *done = 0;
    }
    arch_sync_wait((1U << NUM_NODES) - 1);
    unsigned successes = 0, errors = 0;
    if (node == 0 || node == 1) {
        for (unsigned i = 1; i <= rounds; ++i) {
            if (node == 0) {
                uint32_t old, status;
                __asm__ volatile("ldxr %w0, [%1]" : "=&r"(old)
                                 : "r"(p) : "memory");
                __asm__ volatile("dmb sy" ::: "memory");
                *ready = i;
                while (*done != i)
                    __asm__ volatile("yield" ::: "memory");
                __asm__ volatile("dmb sy" ::: "memory");
                uint32_t unwanted = 0xffffffffU;
                __asm__ volatile("stxr %w0, %w1, [%2]" : "=&r"(status)
                                 : "r"(unwanted), "r"(p) : "memory");
                successes += status == 0;
                errors += status == 0 || old != 249 + i || *p != 250 + i;
                if(rounds<=100 || i%100==0 || i==rounds) {
                    char b[128]; int n=0; const char *s="[SE-ROUND] node=0 round=";
                    while(*s) b[n++]=*s++;
                    n=fmt_int(b,n,i);
                    s=" errors="; while(*s) b[n++]=*s++;
                    n=fmt_int(b,n,errors); b[n++]='\n'; _raw_write(b,n);
                }
            } else {
                while (*ready != i)
                    __asm__ volatile("yield" ::: "memory");
                __asm__ volatile("dmb sy" ::: "memory");
                *p = 250 + i;
                __asm__ volatile("dsb sy" ::: "memory");
                *done = i;
            }
        }
    }
    if (node == 0) {
        char buf[256];
        int n = 0;
        const char *fields[] = {"[SE-RESULT] tc=", " node=", " rounds=",
                                " successes=", " errors="};
        unsigned values[] = {250, 0, rounds, successes, errors};
        for (int j = 0; j < 5; ++j) {
            const char *s = fields[j];
            while (*s) buf[n++] = *s++;
            n = fmt_int(buf, n, values[j]);
        }
        buf[n++] = '\n';
        _raw_write(buf, n);
    }
    arch_sync_wait((1U << NUM_NODES) - 1);
    emit_phase_done(node, "done");
    _exit_program(errors ? 1 : 0);
    return 0;
}
