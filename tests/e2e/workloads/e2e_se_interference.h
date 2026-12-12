/* Fixed sequence seeded by SE_TC. Real exclusives; no syscall between LL/SC.
 * TC251: requester dirties the line, remote read recalls/downgrades it.
 * TC252: conflict loads evict the reserved line from the 32KiB/2-way L1D.
 * TC255: Home=2, initial/remote writer owner=1, LL/SC requester=0.
 */
#include "dsm_access.h"
#include "e2e_common.h"
#ifndef SE_ROUNDS
#define SE_ROUNDS 5000
#endif
#if SE_ROUNDS < 1 || SE_ROUNDS > 1000000
#error "SE_ROUNDS must be in [1, 1000000]"
#endif
#if SE_TC == 255 && NUM_NODES != 8
#error "TC255 requires eight nodes"
#endif

int main(int argc, char **argv)
{
    int node = argc > 1 ? parse_int(argv[1]) : 0;
    int cpu = argc > 2 ? parse_int(argv[2]) : 0;
    const unsigned rounds = argc > 3 ? (unsigned)parse_int(argv[3]) : SE_ROUNDS;
    if (cpu % 4) { _exit_program(0); return 0; }
    emit_e2e_meta(node, SE_NAME);
    const unsigned mask = (1U << NUM_NODES) - 1;
    const int home = SE_TC == 255 ? 2 : 1;
    volatile uint32_t *p = dsm_addr(home, 0x40000);
    volatile uint32_t *ready = dsm_addr(0, 0x40100);
    volatile uint32_t *done = dsm_addr(1, 0x40200);
    if (node == 0) {
        *ready = 0; *done = 0;
        if (SE_TC != 255) *p = SE_TC;
    }
    if (node == 1 && SE_TC == 255) *p = SE_TC;
    arch_sync_wait(mask);
    unsigned successes = 0, errors = 0;
    for (unsigned i = 1; i <= rounds; ++i) {
        if (node == 0) {
#if SE_TC == 251
            *p = SE_TC + i - 1;
            __asm__ volatile("dsb sy" ::: "memory");
#endif
            uint32_t old, status;
            __asm__ volatile("ldxr %w0, [%1]" : "=&r"(old) : "r"(p) : "memory");
#if SE_TC == 252
            /* All four addresses have the target's L1 set index. Distinct
             * lines, real reads, no writes to the reserved cache line. */
            for (unsigned j = 1; j <= 4; ++j) {
                uint32_t scratch;
                volatile uint32_t *q = dsm_addr(home, 0x40000 + j * 0x4000);
                __asm__ volatile("ldr %w0, [%1]" : "=&r"(scratch) : "r"(q) : "memory");
            }
#else
            __asm__ volatile("dmb sy" ::: "memory");
            *ready = i;
            while (*done != i) __asm__ volatile("yield" ::: "memory");
#endif
            __asm__ volatile("dmb sy" ::: "memory");
            uint32_t unwanted = 0xffffffffU;
            __asm__ volatile("stxr %w0, %w1, [%2]" : "=&r"(status)
                             : "r"(unwanted), "r"(p) : "memory");
            successes += status == 0;
            errors += status == 0;
#if SE_TC == 255
            errors += old != SE_TC + i - 1 || *p != SE_TC + i;
#elif SE_TC == 251
            errors += old != SE_TC + i - 1 || *p != old;
#else
            errors += old != SE_TC || *p != SE_TC;
#endif
        } else if (node == 1 && SE_TC != 252) {
            while (*ready != i) __asm__ volatile("yield" ::: "memory");
            __asm__ volatile("dmb sy" ::: "memory");
#if SE_TC == 251
            errors += *p != SE_TC + i - 1;
#else
            *p = SE_TC + i;
#endif
            __asm__ volatile("dsb sy" ::: "memory");
            *done = i;
        }
        if(node==0 && (rounds<=100 || i%100==0 || i==rounds)) {
            char b[128]; int n=0; const char *s="[SE-ROUND] node=0 round=";
            while(*s) b[n++]=*s++;
            n=fmt_int(b,n,i);
            s=" errors="; while(*s) b[n++]=*s++;
            n=fmt_int(b,n,errors); b[n++]='\n'; _raw_write(b,n);
        }
    }
    /* Every participant reports errors, including the remote recall reader. */
    char buf[256]; int n = 0;
    const char *fields[] = {"[SE-RESULT] tc=", " node=", " rounds=", " successes=", " errors="};
    unsigned values[] = {SE_TC, node, rounds, successes, errors};
    for (int j = 0; j < 5; ++j) {
        const char *s = fields[j]; while (*s) buf[n++] = *s++;
        n = fmt_int(buf, n, values[j]);
    }
    buf[n++] = '\n'; _raw_write(buf, n);
    arch_sync_wait(mask);
    emit_phase_done(node, "done");
    _exit_program(errors ? 1 : 0);
    return 0;
}
