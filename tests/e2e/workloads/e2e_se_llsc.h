/* Real AArch64 exclusive instructions, not C-side reservation emulation. */
#include "dsm_access.h"
#include "e2e_common.h"

#ifndef SE_ROUNDS
#define SE_ROUNDS 100000
#endif
#if SE_ROUNDS < 1 || SE_ROUNDS > 1000000
#error "SE_ROUNDS must be in [1, 1000000]"
#endif

int main(int argc, char **argv)
{
    int node = argc > 1 ? parse_int(argv[1]) : 0;
    int cpu = argc > 2 ? parse_int(argv[2]) : 0;
    const unsigned rounds = argc > 3 ? (unsigned)parse_int(argv[3]) : SE_ROUNDS;
    if (cpu % 4) {
        _exit_program(0);
        return 0;
    }
    emit_e2e_meta(node, SE_NAME);
    unsigned mask = (1U << NUM_NODES) - 1;
    /* Node 0 is the requester, node 1 the Home. Other nodes stay alive. */
    volatile uint32_t *p = dsm_addr(1, 0x40000);
    if (node == 0) {
        *p = 0;
        __asm__ volatile("dsb sy" ::: "memory");
    }
    arch_sync_wait(mask);
    unsigned successes = 0, errors = 0;
    volatile uint32_t unrelated = 0x241253;
    if (node == 0) {
        /* First-round contract: one same-line cold attempt stores only the
         * original zero. No ordinary target access follows it before formal
         * LL #1; reading back here would reinstall the self-recalled copy.
         * Formal old=0 and final=rounds check preservation without that read.
         * A real snoop still cancels LL; never re-arm its monitor in software. */
        uint32_t probe_old, probe_status;
        __asm__ volatile("ldxr %w0, [%2]\n stxr %w1, %w0, [%2]"
                         : "=&r"(probe_old), "=&r"(probe_status) : "r"(p) : "memory");
        __asm__ volatile("dsb sy" ::: "memory");
        errors += probe_old != 0;
        char probe[256]; int pn = 0;
        const char *pf[] = {"[SE-COLD] tc=", " node=", " attempt=", " old=", " status=", " stored_original="};
        unsigned pv[] = {SE_TC, 0, 1, probe_old, probe_status, probe_old};
        for (int j = 0; j < 6; ++j) {
            const char *s = pf[j]; while (*s) probe[pn++] = *s++;
            pn = fmt_int(probe, pn, pv[j]);
        }
        const char *contract = " readback=deferred first_round=no_target_access\n";
        while (*contract) probe[pn++] = *contract++;
        _raw_write(probe, pn);
        for (unsigned i = 0; i < rounds; ++i) {
            uint32_t old, status, next;
#if SE_TC == 253
            uint32_t scratch;
            __asm__ volatile(
                "ldxr %w0, [%4]\n"
                "ldr %w3, [%5]\n"
                "add %w2, %w0, #1\n"
                "stxr %w1, %w2, [%4]\n"
                : "=&r"(old), "=&r"(status), "=&r"(next), "=&r"(scratch)
                : "r"(p), "r"(&unrelated) : "memory");
            errors += scratch != 0x241253;
#else
            __asm__ volatile(
                "ldxr %w0, [%3]\n"
                "add %w2, %w0, #1\n"
                "stxr %w1, %w2, [%3]\n"
                : "=&r"(old), "=&r"(status), "=&r"(next)
                : "r"(p) : "memory");
#endif
            errors += old != i;
            errors += status != 0;
            successes += status == 0;
            if (i == 0) {
                char b[128]; int n = 0;
                const char *f[] = {"[SE-FIRST] tc=", " round=", " old=", " status="};
                unsigned v[] = {SE_TC, 1, old, status};
                for (int j = 0; j < 4; ++j) {
                    const char *s = f[j]; while (*s) b[n++] = *s++;
                    n = fmt_int(b, n, v[j]);
                }
                b[n++] = '\n'; _raw_write(b, n);
            }
            if(rounds <= 100 || (i+1)%100==0 || i+1==rounds) {
                char b[128]; int n=0; const char *s="[SE-ROUND] node=0 round=";
                while(*s) b[n++]=*s++;
                n=fmt_int(b,n,i+1);
                s=" errors="; while(*s) b[n++]=*s++;
                n=fmt_int(b,n,errors); b[n++]='\n'; _raw_write(b,n);
            }
        }
        __asm__ volatile("dsb sy" ::: "memory");
        uint32_t final = *p;
        errors += final != rounds;
        char last[128]; int ln = 0;
        const char *lf[] = {"[SE-FINAL] tc=", " value="};
        unsigned lv[] = {SE_TC, final};
        for (int j = 0; j < 2; ++j) {
            const char *s = lf[j]; while (*s) last[ln++] = *s++;
            ln = fmt_int(last, ln, lv[j]);
        }
        last[ln++] = '\n'; _raw_write(last, ln);
        char buf[256];
        int n = 0;
        const char *prefix = "[SE-RESULT] tc=";
        while (*prefix) buf[n++] = *prefix++;
        n = fmt_int(buf, n, SE_TC);
        const char *fields[] = {" node=", " rounds=", " successes=", " errors="};
        unsigned values[] = {0, rounds, successes, errors};
        for (int j = 0; j < 4; ++j) {
            const char *s = fields[j];
            while (*s) buf[n++] = *s++;
            n = fmt_int(buf, n, values[j]);
        }
        buf[n++] = '\n';
        _raw_write(buf, n);
    }
    arch_sync_wait(mask);
    emit_phase_done(node, "done");
    _exit_program(errors ? 1 : 0);
    return 0;
}
