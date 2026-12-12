#ifndef E2E_MEMORY_ORDER_COMMON_H
#define E2E_MEMORY_ORDER_COMMON_H
/* AArch64 Normal coherent, aligned 64-bit memory.  The test rendezvous is
 * strictly outside each instruction window. Never use m1_barrier in a pair. */
#include "dsm_access.h"
#include "e2e_common.h"
#include <stddef.h>

#define ORDER_CONTROL 438
#define ORDER_CHUNK 64
#define ORDER_GUARD 0x5a5aa5a5ULL
enum order_variant { O_RELAXED, O_AR, O_DMB_ISH, O_DMB_OSH, O_DMB_SY,
                     O_DSB_ISH, O_DSB_OSH, O_DSB_SY };
static const char *const order_variants[] = {
    "relaxed", "ar", "dmb-ish", "dmb-osh", "dmb-sy",
    "dsb-ish", "dsb-osh", "dsb-sy"
};
static unsigned onode, ocpu, othread, othreads, orounds, oseed, oroles;
static unsigned oerrors, ovar;
static unsigned oqueue_default = 64;
static const char *ovariant, *odomain;
static int omapped_role = -1;
static char obuf[1024];
static int olen;
static int oequal(const char *a, const char *b)
{ while (*a && *a == *b) { ++a; ++b; } return *a == *b; }
static void ot(const char *s) { while (*s) obuf[olen++] = *s++; }
static void ou(uint64_t x)
{
    char digits[24]; unsigned n = 0;
    do { digits[n++] = '0' + x % 10; x /= 10; } while (x);
    while (n) obuf[olen++] = digits[--n];
}
static void of(const char *key, uint64_t x) { ot(key); ou(x); }
static void os(const char *key, const char *x) { ot(key); ot(x); }
static void obegin(const char *tag)
{ olen = 0; ot("["); ot(tag); ot("]"); of(" tc=", ORDER_TC); }
static void oemit(void) { ot("\n"); _raw_write(obuf, olen); }
static uint64_t oldr(volatile uint64_t *p)
{
    uint64_t x;
    __asm__ volatile("ldr %0, [%1]" : "=r"(x) : "r"(p) : "memory");
    return x;
}
static uint64_t oldar(volatile uint64_t *p)
{
    uint64_t x;
    __asm__ volatile("ldar %0, [%1]" : "=r"(x) : "r"(p) : "memory");
    return x;
}
static void ostr(volatile uint64_t *p, uint64_t x)
{ __asm__ volatile("str %1, [%0]" :: "r"(p), "r"(x) : "memory"); }
static void ostlr(volatile uint64_t *p, uint64_t x)
{ __asm__ volatile("stlr %1, [%0]" :: "r"(p), "r"(x) : "memory"); }
static uint64_t oll(volatile uint64_t *p)
{
    uint64_t x;
    __asm__ volatile("ldxr %0, [%1]" : "=r"(x) : "r"(p) : "memory");
    return x;
}
static unsigned osc(volatile uint64_t *p, uint64_t x)
{
    unsigned status;
    __asm__ volatile("stxr %w0, %2, [%1]" : "=&r"(status) : "r"(p), "r"(x) : "memory");
    return status;
}
static unsigned ofresh_pair(volatile uint64_t *p, uint64_t *before)
{
    uint64_t old, next; unsigned status;
    __asm__ volatile("ldxr %0, [%3]\nadd %1, %0, #1\nstxr %w2, %1, [%3]"
        : "=&r"(old), "=&r"(next), "=&r"(status) : "r"(p) : "memory");
    *before = old; return status;
}
static unsigned ocontrolled_pair(volatile uint64_t *p, unsigned op, unsigned round,
                                 uint64_t desired, uint64_t *before, long *control)
{
    uint64_t old; unsigned status;
    register long x8 __asm__("x8") = ORDER_CONTROL;
    register long x0 __asm__("x0") = op;
    register long x1 __asm__("x1") = round;
    register long x2 __asm__("x2") = 0;
    /* A and B control calls must not accidentally clear their own monitor via
     * compiler spill stores. The whole real LL/control/SC sequence is one asm. */
    __asm__ volatile("ldxr %[old], [%[p]]\nsvc #0\nstxr %w[status], %[desired], [%[p]]"
        : [old]"=&r"(old), [status]"=&r"(status), "+&r"(x0)
        : [p]"r"(p), [desired]"r"(desired), "r"(x8), "r"(x1), "r"(x2)
        : "x16", "x17", "memory");
    *before = old; *control = x0; return status;
}

static void ofence(unsigned variant)
{
    switch (variant) {
      case O_DMB_ISH: __asm__ volatile("dmb ish" ::: "memory"); break;
      case O_DMB_OSH: __asm__ volatile("dmb osh" ::: "memory"); break;
      case O_DMB_SY: __asm__ volatile("dmb sy" ::: "memory"); break;
      case O_DSB_ISH: __asm__ volatile("dsb ish" ::: "memory"); break;
      case O_DSB_OSH: __asm__ volatile("dsb osh" ::: "memory"); break;
      case O_DSB_SY: __asm__ volatile("dsb sy" ::: "memory"); break;
      default: break;
    }
}
static void obarrier(void)
{
    __asm__ volatile("dsb sy" ::: "memory");
    _syscall3(SYS_SYNC_WAIT, (1U << NUM_NODES) - 1, othreads, 0);
}
static long ocontrol(unsigned op, unsigned round, unsigned argument)
{ return _syscall3(ORDER_CONTROL, op, round, argument); }
static volatile uint64_t *optr(unsigned home, unsigned socket, unsigned offset)
{ return (volatile uint64_t *)dsm_addr_plane(home, socket, offset); }
static unsigned ological(void)
{ return othreads == 2 && NUM_SOCKETS == 2 ? ocpu / 2 : ocpu; }
static int orole(void)
{
    return omapped_role;
}
static void oround(unsigned round, const char *stage)
{
    obegin("ORDER_ROUND_DONE"); of(" round=", round); os(" stage=", stage);
    of(" errors=", oerrors); oemit();
}
static void ometa(void)
{
    char name[16]; int n = 0; name[n++] = 'T'; name[n++] = 'C';
    name[n++] = '0' + ORDER_TC / 100; name[n++] = '0' + ORDER_TC / 10 % 10;
    name[n++] = '0' + ORDER_TC % 10; name[n] = 0;
    if (!othread) emit_e2e_meta(onode, name);
    int role = orole();
    obegin(role >= 0 ? "ORDER-META" : "ORDER-WORKER");
    if (role >= 0) of(" role=", role);
    of(" node=", onode); of(" thread=", ocpu); of(" cpu=", ocpu);
    of(" socket=", NUM_SOCKETS == 2 ? ocpu / 2 : 0);
    os(" variant=", ovariant); os(" domain=", odomain);
    of(" rounds=", orounds); of(" seed=", oseed); of(" roles=", oroles);
    of(" nodes=", NUM_NODES); of(" sockets=", NUM_SOCKETS);
    of(" threads=", othreads); oemit();
    if (role >= 0) {
        obegin("ORDER-ROLE"); of(" role=", role); of(" node=", onode);
        of(" thread=", ocpu); of(" socket=", NUM_SOCKETS == 2 ? ocpu / 2 : 0);
        of(" cpu=", ocpu); os(" cpu_model=", "o3"); oemit();
    }
}

/* Complete pairs live in a single asm statement: neither a function call nor
 * a C conditional/dependency is inserted between the architected operations.
 * In particular LB stores use a constant independent of the load value. */
#define O_PAIR_CASE(V, FENCE, BODY) case V: BODY(FENCE); break
#define O_FENCE_CASES(BODY) \
    O_PAIR_CASE(O_RELAXED, "", BODY); \
    O_PAIR_CASE(O_DMB_ISH, "dmb ish\n", BODY); \
    O_PAIR_CASE(O_DMB_OSH, "dmb osh\n", BODY); \
    O_PAIR_CASE(O_DMB_SY, "dmb sy\n", BODY); \
    O_PAIR_CASE(O_DSB_ISH, "dsb ish\n", BODY); \
    O_PAIR_CASE(O_DSB_OSH, "dsb osh\n", BODY); \
    O_PAIR_CASE(O_DSB_SY, "dsb sy\n", BODY)
static void oww(volatile uint64_t *x, volatile uint64_t *y)
{
#define WW(F) __asm__ volatile("str %[one], [%[x]]\n" F "str %[one], [%[y]]" \
    :: [one]"r"(1ULL), [x]"r"(x), [y]"r"(y) : "memory")
    switch (ovar) {
      case O_AR: __asm__ volatile("str %0, [%1]\nstlr %0, [%2]"
                     :: "r"(1ULL), "r"(x), "r"(y) : "memory"); break;
      O_FENCE_CASES(WW);
    }
#undef WW
}
static void orr(volatile uint64_t *x, volatile uint64_t *y, uint64_t *a, uint64_t *b,
                int mp)
{
    uint64_t first, second;
#define RR(F) __asm__ volatile("ldr %[a], [%[x]]\n" F "ldr %[b], [%[y]]" \
    : [a]"=&r"(first), [b]"=&r"(second) : [x]"r"(x), [y]"r"(y) : "memory")
    if (ovar == O_AR) {
        if (mp) __asm__ volatile("ldar %0, [%2]\nldr %1, [%3]"
            : "=&r"(first), "=&r"(second) : "r"(x), "r"(y) : "memory");
        else __asm__ volatile("ldar %0, [%2]\nldar %1, [%3]"
            : "=&r"(first), "=&r"(second) : "r"(x), "r"(y) : "memory");
    } else switch (ovar) { O_FENCE_CASES(RR); }
    *a = first; *b = second;
#undef RR
}
static uint64_t owr(volatile uint64_t *x, volatile uint64_t *y)
{
    uint64_t a;
#define WR(F) __asm__ volatile("str %[one], [%[x]]\n" F "ldr %[a], [%[y]]" \
    : [a]"=&r"(a) : [one]"r"(1ULL), [x]"r"(x), [y]"r"(y) : "memory")
    switch (ovar) {
      case O_AR: __asm__ volatile("stlr %1, [%2]\nldar %0, [%3]"
        : "=&r"(a) : "r"(1ULL), "r"(x), "r"(y) : "memory"); break;
      O_FENCE_CASES(WR);
    }
    return a;
#undef WR
}
static uint64_t orw(volatile uint64_t *x, volatile uint64_t *y)
{
    uint64_t a;
#define RW(F) __asm__ volatile("ldr %[a], [%[x]]\n" F "str %[one], [%[y]]" \
    : [a]"=&r"(a) : [one]"r"(1ULL), [x]"r"(x), [y]"r"(y) : "memory")
    switch (ovar) {
      case O_AR: __asm__ volatile("ldar %0, [%2]\nstlr %1, [%3]"
        : "=&r"(a) : "r"(1ULL), "r"(x), "r"(y) : "memory"); break;
      O_FENCE_CASES(RW);
    }
    return a;
#undef RW
}
static void olitmus(void)
{
    uint64_t results[ORDER_CHUNK][4]; unsigned buffered = 0;
    int role = orole();
    for (unsigned g = 0; g < orounds; ++g) {
        unsigned home = (g + oseed) % NUM_NODES, socket = g % NUM_SOCKETS;
        unsigned owner = (home + 1 + g / NUM_NODES) % NUM_NODES;
        unsigned offset = 0x100000 + (g % 16) * 0x1000;
        volatile uint64_t *x = optr(home, socket, offset);
        volatile uint64_t *y = optr((home + 1) % NUM_NODES, socket, offset + 64);
        volatile uint64_t *r = optr(0, 0, 0x180000);
        if (onode == owner && !othread) { ostr(x, 0); ostr(y, 0); }
        if (!onode && !othread) {
            for (unsigned i = 0; i < 4; ++i) ostr(r + i * 8, 0);
        }
        obarrier();                         /* start, outside window */
        uint64_t a = 0, b = 0;
#if ORDER_TC == 256
        if (role == 0) oww(x, y);
        if (role == 1) orr(y, x, &a, &b, 1);
        if (role == 1) { ostr(r, a); ostr(r + 8, b); }
#elif ORDER_TC == 257
        if (role == 0) { a = owr(x, y); ostr(r, a); }
        if (role == 1) { a = owr(y, x); ostr(r + 8, a); }
#elif ORDER_TC == 258
        if (role == 0) { a = orw(x, y); ostr(r, a); }
        if (role == 1) { a = orw(y, x); ostr(r + 8, a); }
#elif ORDER_TC == 259
        if (role == 0) { if (ovar == O_AR) ostlr(x, 1); else ostr(x, 1); }
        if (role == 1) { if (ovar == O_AR) ostlr(y, 1); else ostr(y, 1); }
        if (role == 2) { orr(x, y, &a, &b, 0); ostr(r, a); ostr(r + 8, b); }
        if (role == 3) { orr(y, x, &a, &b, 0); ostr(r + 16, a); ostr(r + 24, b); }
#endif
        obarrier();                         /* collect, outside window */
        if (!onode && !othread) {
            for (unsigned i = 0; i < 4; ++i) results[buffered][i] = oldr(r + i * 8);
            obegin("ORDER-ADDRESS"); of(" iteration=", g); of(" x_home=", home);
            of(" y_home=", (home + 1) % NUM_NODES); of(" socket=", socket);
            of(" owner=", owner); oemit();
            ++buffered;
            if (buffered == ORDER_CHUNK || g + 1 == orounds) {
                for (unsigned j = 0; j < buffered; ++j) {
                    unsigned iteration = g + 1 - buffered + j;
                    obegin("LITMUS-RESULT"); of(" iteration=", iteration);
                    of(" a=", results[j][0]); of(" b=", results[j][1]);
                    of(" c=", results[j][2]); of(" d=", results[j][3]); oemit();
                    obegin("LITMUS_ITERATION_DONE"); of(" iteration=", iteration);
                    of(" errors=", oerrors); oemit();
                }
                buffered = 0;
            }
        }
        /* No third rendezvous is needed here. The next start rendezvous
         * cannot release until node0/thread0 has copied and emitted this
         * round's evidence and reset r. Only that same collector resets r;
         * role writers cannot overwrite it until the next start releases.
         * Other workers may reset next round's x/y meanwhile, but consecutive
         * rounds use different offsets (g % 16). The collect rendezvous has
         * already completed every current instruction window before reuse.
         * Thus output stays outside all pairs, with unchanged per-round
         * start/collect DSBs, role instructions and exhaustive evidence. */
    }
}
static void omonitor(void)
{
    unsigned op = oequal(ovariant, "context") ? 1 : oequal(ovariant, "migration") ? 2 :
                  oequal(ovariant, "drain") ? 3 : 4;
    volatile uint64_t *p = optr(NUM_NODES - 1, 0, 0x40000);
    volatile uint64_t *other = optr(NUM_NODES - 1, 0, 0x40100);
    if (!onode && !othread) { ostr(p, 0); ostr(other, 0); }
    obarrier();
    if (!onode && !othread) {
        /* Exactly one cold LL/SC preparation. No ordinary preheat read of p
         * follows it. The real lifecycle control closes that preparation. */
        uint64_t cold; unsigned status;
        __asm__ volatile("ldxr %0, [%2]\nstxr %w1, %0, [%2]"
            : "=&r"(cold), "=&r"(status) : "r"(p) : "memory");
        obegin("ORDER-COLD"); of(" status=", status); of(" old=", cold); oemit();
        if (ocontrol(3, orounds, 1) < 0) ++oerrors;
    }
    obarrier();
    for (unsigned g = 0; g < orounds; ++g) {
        if (!onode && !othread) {
            if (ocontrol(9, g, op) < 0) ++oerrors;
            if (op == 4 && ocontrol(4, g, 0) < 0) ++oerrors;
            uint64_t old; long control = 0; unsigned status;
            if (op == 4) {
                /* The armed simulator hook pauses this actual in-flight LL. */
                __asm__ volatile("ldxr %0, [%2]\nstxr %w1, %3, [%2]"
                    : "=&r"(old), "=&r"(status) : "r"(p), "r"((uint64_t)g + 0x10000) : "memory");
            } else status = ocontrolled_pair(p, op, g, (uint64_t)g + 0x10000, &old, &control);
            oerrors += control < 0;
            uint64_t value = oldr(p);
            uint64_t fresh;
            unsigned fresh_status = ofresh_pair(p, &fresh);
            uint64_t final = oldr(p);
            oerrors += status == 0 || value != g || old != g || fresh_status != 0 || final != g + 1;
            obegin("ORDER-MONITOR"); of(" round=", g); os(" variant=", ovariant);
            of(" old=", old); of(" status=", status); of(" value=", value);
            of(" fresh_status=", fresh_status); of(" fresh_value=", final);
            of(" errors=", oerrors); oemit(); oround(g, "main");
            if (op == 2 && ocontrol(10, g, 0) < 0) ++oerrors;
        } else if (!onode && othread == 1 && op == 1) {
            /* B is a different real PE/context. The controller pauses B at
             * op8 until A is suspended, then B takes an independent LL before
             * op7 reactivates A. No memory access/syscall log replaces SC. */
            if (ocontrol(8, g, 0) < 0) ++oerrors;
            if (ocontrol(9, g, 7) < 0) ++oerrors;
            uint64_t old; long control;
            unsigned status = ocontrolled_pair(other, 7, g, (uint64_t)g + 1, &old, &control);
            oerrors += control < 0;
            uint64_t value = oldr(other);
            oerrors += status != 0 || old != g || value != g + 1;
            obegin("ORDER-MONITOR-B"); of(" round=", g); of(" old=", old);
            of(" status=", status); of(" value=", value); of(" errors=", oerrors); oemit();
        }
        obarrier();
    }
}
static uint64_t oatomic(volatile uint64_t *p, unsigned llsc)
{
    uint64_t old, next; unsigned status;
    if (!llsc) {
        __asm__ volatile("ldaddal %2, %0, [%1]" : "=&r"(old) : "r"(p), "r"(1ULL) : "memory");
        return old;
    }
    __asm__ volatile("1: ldaxr %0, [%3]\nadd %1, %0, #1\nstlxr %w2, %1, [%3]\ncbnz %w2, 1b"
        : "=&r"(old), "=&r"(next), "=&r"(status) : "r"(p) : "memory");
    return old;
}
static void ofence_completion(void)
{
    /* TEST-ONLY primitive: correctness tests only; MUST NOT be used by
     * production application workloads. Rejection is fatal, never a skip. */
    static const char *const stages[] = {"publication", "invalidate", "clear", "install"};
    for (unsigned stage = 0; stage < 4; ++stage) {
        for (unsigned g = 0; g < orounds; ++g) {
            unsigned local_ish = (ovar == O_DMB_ISH || ovar == O_DSB_ISH) &&
                                 oequal(odomain, "split-ISH");
            unsigned home = local_ish ? 0 : (oseed + g) % NUM_NODES;
            /* Keep the primary target on the initiator's socket. y still
             * covers the second Home plane; target identity must not migrate
             * between planes across ARM epochs. */
            volatile uint64_t *x = optr(home, 0, 0x200000);
            volatile uint64_t *y = optr(local_ish ? 0 : (home + 1) % NUM_NODES,
                                        local_ish ? NUM_SOCKETS - 1 : 0, 0x201000);
            volatile uint64_t *z = optr(home, 0, 0x202000);
            volatile uint64_t *load = optr(local_ish ? 0 : (home + 1) % NUM_NODES,
                                            local_ish ? NUM_SOCKETS - 1 : 0, 0x205000);
            volatile uint64_t *cold = optr(local_ish ? 0 : (home + 1) % NUM_NODES,
                                            local_ish ? NUM_SOCKETS - 1 : 0, 0x206000);
            volatile uint64_t *finished = optr(0, 0, 0x204000);
            if (!onode && !othread) { ostr(x, 0); ostr(y, 0); ostr(z, 0); ostr(finished, 0); }
            obarrier();
            if (onode == 1 && !othread) {
                /* A has no warm/read of this acquire line. Remote same-value
                 * reset invalidates A's prior shared copy before each round. */
                ostr(load, 0);
                ostr(cold, 0);
                (void)oldr(x); (void)oldr(y); (void)oldr(z);
            }
            obarrier();
            if (!onode && !othread) {
                /* Real shared copies on BOTH nodes; Home stays in ISH. Strong
                 * operations precede ARM, so they cannot drain the final STRs. */
                (void)oldr(x); (void)oldr(y);
                uint64_t read = oldar(load); (void)oatomic(z, 0);
                if (ocontrol(6, g, stage + 1) < 0 ||
                    ocontrol(8, g, (NUM_NODES - 1) * 4) < 0) {
                    obegin("ORDER-ERROR"); os(" reason=", "TEST_ONLY_PRIMITIVE_REJECTED");
                    of(" round=", g); oemit(); ++oerrors;
                } else {
                ostr(x, g + 1); ostr(y, g + 1);
                if (stage >= 2) read |= oldr(cold); /* first real Read/Clear */
                uint64_t marker;
                switch (ovar) {
#define COMPLETION(V, INS) case V: __asm__ volatile(INS "\nmov %0, #1" : "=r"(marker) :: "memory"); break
                  COMPLETION(O_DMB_ISH, "dmb ish"); COMPLETION(O_DMB_OSH, "dmb osh");
                  COMPLETION(O_DMB_SY, "dmb sy"); COMPLETION(O_DSB_ISH, "dsb ish");
                  COMPLETION(O_DSB_OSH, "dsb osh"); COMPLETION(O_DSB_SY, "dsb sy");
#undef COMPLETION
                  default: marker = 0;
                }
                oerrors += marker != 1 || read != 0;
                obegin("ORDER-FENCE"); of(" round=", g); os(" stage=", stages[stage]);
                of(" marker=", marker); of(" errors=", oerrors); oemit();
                oround(g, stages[stage]);
                }
                /* Even rejection reaches the external rendezvous. The final
                 * nonzero workload exit is explicit; peers cannot hang. */
                ostlr(finished, 1);
            } else if (onode == NUM_NODES - 1 && !othread) {
                /* Independent line traffic while the initiator's fence waits. */
                volatile uint64_t *q = optr(onode, 0, 0x203000);
                unsigned count = 0;
                do { ostr(q, ++count); (void)oldr(q); } while (!oldar(finished));
            }
            obarrier();
        }
    }
}
static void ostore_order(void)
{
    volatile uint64_t *p = optr(NUM_NODES - 1, 0, 0x240000);
    volatile uint64_t *done = optr(0, 0, 0x241000);
    if (!onode && !othread) { ostr(p, 0); ostr(p + 1, ORDER_GUARD); ostr(done, 0); }
    obarrier();
    /* A real dirty-owner transfer precedes the single-writer measurement.
     * This preparatory same-value write is outside the monotonic history. */
    if (onode == 1 && !othread) ostr(p, 0);
    obarrier();
    if (!onode && !othread) {
        for (unsigned g = 0; g < orounds; ++g) {
            /* Adjacent same-value writes are actual STRs, not optimized C. */
            uint64_t next = g + 1;
            __asm__ volatile("str %1, [%0]\nstr %1, [%0]" :: "r"(p), "r"(next) : "memory");
            if (g % ORDER_CHUNK == ORDER_CHUNK - 1 || g + 1 == orounds) {
                unsigned first = g - g % ORDER_CHUNK;
                for (unsigned round = first; round <= g; ++round) oround(round, "main");
            }
        }
        __asm__ volatile("dsb sy" ::: "memory"); ostlr(done, 1);
    } else {
        uint64_t previous = 0; unsigned sample = 0;
        uint64_t values[ORDER_CHUNK], prior[ORDER_CHUNK]; unsigned buffered = 0;
        /* Every observation is checked and retained. Raw output is bounded to
         * chunks so a logging syscall is not inserted between continuous LDRs. */
        while (sample < orounds) {
            uint64_t value = oldr(p);
            oerrors += value < previous || value > orounds;
            values[buffered] = value; prior[buffered++] = previous;
            previous = value; ++sample;
            if (buffered == ORDER_CHUNK || sample == orounds) {
                for (unsigned j = 0; j < buffered; ++j) {
                    obegin("ORDER-OBSERVE"); of(" node=", onode); of(" thread=", ocpu);
                    of(" sample=", sample - buffered + j); of(" value=", values[j]);
                    of(" previous=", prior[j]); of(" errors=", oerrors); oemit();
                }
                buffered = 0;
            }
        }
        while (!oldar(done)) __asm__ volatile("nop");
    }
    obarrier();
    uint64_t final = oldr(p), guard = oldr(p + 1);
    oerrors += final != orounds || guard != ORDER_GUARD;
    if (orole() != 0) {
        obegin("ORDER-STORE-FINAL"); of(" node=", onode); of(" thread=", ocpu);
        of(" value=", final); of(" guard=", guard); of(" expectedGuard=", ORDER_GUARD);
        of(" drained=", 1); of(" errors=", oerrors); oemit();
    }
}
static void oqueue(void)
{
    static const char *const stages[] = {"capacity-1", "capacity-2", "capacity-default"};
    static const unsigned capacities[] = {1, 2, 0};
    for (unsigned stage = 0; stage < 3; ++stage) {
        if (!onode && !othread) {
            unsigned profile = oequal(ovariant, "data-reorder") ? 1 : oequal(ovariant, "ack-loss") ? 2 : 0;
            if (ocontrol(6, 0, 0x100 | (profile << 4) | capacities[stage]) < 0) ++oerrors;
        }
        obarrier();
        for (unsigned g = 0; g < orounds; ++g) {
            unsigned home = (g + oseed) % NUM_NODES;
            volatile uint64_t *p = optr(home, g % NUM_SOCKETS, 0x280000);
            volatile uint64_t *q = optr((home + 1) % NUM_NODES, 0, 0x281000);
            if (!onode && !othread) {
                if (ocontrol(7, g, 0) < 0) ++oerrors;
                uint64_t first = (uint64_t)g * 2 + 1, second = first + 1;
                /* Same-line stores without an intervening fence. Data/ACK
                 * reordering is performed by real endpoints, not by C. */
                unsigned burst = (capacities[stage] ? capacities[stage] : oqueue_default) + 1;
                /* At least capacity+1 real architecture stores exercise both
                 * the full queue and a refused/retried demand, including the
                 * default-capacity stage. Same-value tail STRs are deliberate.
                 * Endpoint checker still requires actual maxDepth/retry proof;
                 * O3 store combining cannot be counted as fabricated entries. */
                __asm__ volatile("str %[first], [%[p]]\n"
                    "1: str %[second], [%[p]]\nsubs %w[count], %w[count], #1\nb.ne 1b\n"
                    "str %[first], [%[q]]"
                    : [count]"+&r"(burst) : [p]"r"(p), [q]"r"(q),
                      [first]"r"(first), [second]"r"(second) : "cc", "memory");
            }
            obarrier();
            if (onode == 1 && !othread) {
                uint64_t second = oldr(p), independent = oldr(q);
                oerrors += second != (uint64_t)g * 2 + 2 || independent != (uint64_t)g * 2 + 1;
                obegin("ORDER-QUEUE"); of(" round=", g); os(" stage=", stages[stage]);
                of(" first=", (uint64_t)g * 2 + 1); of(" second=", second);
                of(" independent=", independent); of(" errors=", oerrors); oemit();
                oround(g, stages[stage]);
            }
            obarrier();
        }
    }
}
static void orelay(void)
{
    unsigned phases = oequal(ovariant, "release-relay") ? 1 : 2;
    int role = orole();
    for (unsigned phase = 0; phase < phases; ++phase) {
        const char *stage = phases == 1 ? "release" : phase ? "llsc" : "lse";
        for (unsigned g = 0; g < orounds; ++g) {
            unsigned home = (g + oseed) % NUM_NODES;
            volatile uint64_t *x = optr(home, g % NUM_SOCKETS, 0x2c0000);
            volatile uint64_t *y = optr((home + 1) % NUM_NODES, 0, 0x2c1000);
            volatile uint64_t *z = optr(home, 0, 0x2c2000);
            if (!onode && !othread) { ostr(x, 0); ostr(y, 0); ostr(z, 0); }
            obarrier();
            uint64_t acquired = 0, rmw_old = 0, flag = 0, value = 0;
            if (role == 0) {
                __asm__ volatile("str %0, [%1]\nstlr %0, [%2]"
                    :: "r"(1ULL), "r"(x), "r"(y) : "memory");
            }
            if (role == 1) {
                do { acquired = oldar(y); } while (acquired != 1);
                if (phases == 1) ostlr(z, 1);
                else {
                    /* Acquire/release RMW reads the relay flag and publishes
                     * its next value; both LSE and LL/SC run in one lifetime. */
                    rmw_old = oatomic(z, phase);
                    oerrors += rmw_old != 0;
                }
            }
            if (role == 2) {
                do { flag = oldar(z); } while (!flag);
                value = oldr(x); oerrors += flag != 1 || value != 1;
                obegin("ORDER-RELAY"); of(" iteration=", g); os(" stage=", stage);
                of(" flag=", flag); of(" value=", value); of(" errors=", oerrors); oemit();
                oround(g, stage);
            }
            /* Receipts describe the actual returned instructions and values.
             * No cross-process tick comparison or invented reads-from IDs. */
            if (role >= 0) {
                obegin("ORDER-RELAY"); os(" phase=", "ROLE"); os(" stage=", stage);
                of(" iteration=", g); of(" role=", role); of(" node=", onode);
                of(" cpu=", ocpu); of(" xHome=", home);
                of(" yHome=", (home + 1) % NUM_NODES); of(" xSocket=", g % NUM_SOCKETS);
                of(" acquiredY=", acquired); of(" rmwOld=", rmw_old);
                of(" flag=", flag); of(" value=", value);
                os(" entry=", stage); of(" errors=", oerrors); oemit();
            }
            obarrier();
        }
    }
}
static void oscope(void)
{
    static const char *const stages[] = {"ish", "osh", "sy"};
    volatile uint64_t *stop = optr(0, 0, 0x301000);
    volatile uint64_t *q = optr(NUM_NODES - 1, 0, 0x302000);
    if (!onode && !othread) ostr(stop, 0);
    obarrier();
    /* Six real instructions execute in place on the same measurement O3. */
    if (ocontrol(7, 0, 1) < 0) ++oerrors;
    uint64_t precheck = 1;
    __asm__ volatile("dmb ish\ndmb osh\ndmb sy\ndsb ish\ndsb osh\ndsb sy\nadd %0, %0, #1"
                      : "+r"(precheck) :: "memory");
    if (ocontrol(7, 0, 0) < 0) ++oerrors;
    if (precheck != 2) ++oerrors;
    obegin("ORDER-CPU-PRECHECK"); of(" node=", onode); of(" cpu=", ocpu);
    os(" cpu_model=", "o3"); of(" instructions=", 6); of(" marker=", precheck);
    of(" switches=", 0); of(" errors=", oerrors); oemit();
    obarrier();
    if (!onode && !othread) {
        for (unsigned stage = 0; stage < 3; ++stage) {
            for (unsigned g = 0; g < orounds; ++g) {
                volatile uint64_t *p = optr(stage == 0 && oequal(odomain, "split-ISH") ? 0 : NUM_NODES - 1,
                                           g % NUM_SOCKETS, 0x300000);
                if (ocontrol(7, g, stage + 2) < 0) ++oerrors;
                /* A cached local STR/fence can finish before another PE has
                 * even one observable return. Keep a real, non-rendezvous
                 * observation window: cold independent reads before the cut,
                 * never a delay or a dependency in fence completion itself. */
                for (unsigned sample = 0; sample < 16; ++sample)
                    (void)oldr(optr(NUM_NODES - 1, 0,
                        0x340000 + (stage * orounds + g) * 0x400 + sample * 64));
                ostr(p, g + 1); ofence(O_DMB_ISH + stage);
                if (ocontrol(7, g, 0) < 0) ++oerrors;
                uint64_t marker;
                __asm__ volatile("mov %0, #1" : "=r"(marker));
                obegin("ORDER-SCOPE"); of(" round=", g); os(" stage=", stages[stage]);
                of(" marker=", marker); of(" errors=", oerrors); oemit();
                oround(g, stages[stage]);
            }
        }
        ostlr(stop, 1);
    } else {
        unsigned count = 0;
        /* These PEs never enter a test rendezvous or execute a fence until
         * the initiator has completed all three scopes and published stop. */
        while (!oldar(stop)) {
            ostr(q + (onode * 4 + ocpu) * 8, ++count);
            (void)oldr(q + (onode * 4 + ocpu) * 8);
            /* Keep real remote work in flight, rather than sampling only hot
             * L1 hit gaps as 'unrelated pending'. This is independent traffic:
             * it never waits for the initiator or participates in its fence. */
            (void)oldr(optr((onode + 1) % NUM_NODES, 0,
                0x380000 + ((count * 4 + ocpu) % 4096) * 64));
            if (count % ORDER_CHUNK == 0) {
                obegin("ORDER-TRAFFIC"); of(" node=", onode); of(" thread=", ocpu);
                of(" completed=", count); oemit();
            }
        }
    }
    obarrier();
}
static int order_run(int argc, char **argv)
{
    if (argc < 9) return 2;
    onode = parse_int(argv[1]); ocpu = parse_int(argv[2]) % 4;
    orounds = parse_int(argv[3]); othreads = parse_int(argv[4]);
    ovariant = argv[5]; oseed = parse_int(argv[6]); odomain = argv[7];
    if (argc > 9) oqueue_default = parse_int(argv[9]);
    if (!orounds || (othreads != 1 && othreads != 2 && othreads != 4) ||
        (NUM_NODES != 2 && NUM_NODES != 8) ||
        (!oequal(odomain, "split-ISH") && !oequal(odomain, "wide-ISH")) ||
        !oqueue_default || oqueue_default > 4096) return 2;
    if ((othreads == 1 && ocpu != 0) ||
        (othreads == 2 && (NUM_SOCKETS == 2 ? (ocpu != 0 && ocpu != 2) : ocpu > 1))) {
#if ORDER_TC == 254
        if (ocpu == 3 && oequal(ovariant, "migration")) {
            /* Keep an unused context Suspended, not exited/halted, so real
             * cross-socket context transfer can use its intact O3 state. */
            if (ocontrol(11, 0, 0) < 0) { _exit_program(2); return 2; }
            /* Re-park after TimingSimple->O3 takeover so the destination's
             * real O3 control state identifies this exact spare context. */
            if (ocontrol(11, 0, 1) < 0) { _exit_program(2); return 2; }
            _exit_program(0); return 0; /* resumes only after A has migrated back */
        }
#endif
        _exit_program(0); return 0;
    }
    othread = ological();
    oroles = 0;
    /* Parse exact manifest mapping role:node:socket:cpu, not a topology-name
     * approximation. All roles execute on genuinely distinct physical CPUs. */
    const char *map = argv[8];
    while (*map) {
        unsigned values[4] = {0, 0, 0, 0};
        for (unsigned field = 0; field < 4; ++field) {
            if (*map < '0' || *map > '9') return 2;
            while (*map >= '0' && *map <= '9') values[field] = values[field] * 10 + *map++ - '0';
            if (field != 3 && *map++ != ':') return 2;
        }
        if (values[1] == onode && values[3] == ocpu) omapped_role = values[0];
        if (values[0] + 1 > oroles) oroles = values[0] + 1;
        if (*map && *map++ != ',') return 2;
    }
    ovar = O_RELAXED;
    for (unsigned i = 0; i < sizeof(order_variants) / sizeof(order_variants[0]); ++i)
        if (oequal(ovariant, order_variants[i])) ovar = i;
    ometa();
#if ORDER_TC == 254
    if (oequal(ovariant, "migration") && ocontrol(12, 0, 0) < 0) ++oerrors;
#endif
    obarrier();
#if ORDER_TC >= 256 && ORDER_TC <= 259
    olitmus();
#elif ORDER_TC == 254
    omonitor();
#elif ORDER_TC == 260
    ofence_completion();
#elif ORDER_TC == 261
    ostore_order();
#elif ORDER_TC == 262
    oqueue();
#elif ORDER_TC == 263
    orelay();
#elif ORDER_TC == 264
    oscope();
#endif
    obarrier();
    obegin(orole() >= 0 ? "ORDER-RESULT" : "ORDER-WORKER-RESULT");
    of(" node=", onode); of(" thread=", ocpu);
    unsigned stages = ORDER_TC == 260 ? 4 : ORDER_TC == 262 || ORDER_TC == 264 ? 3 :
                      ORDER_TC == 263 && oequal(ovariant, "acquire-rmw-relay") ? 2 : 1;
    of(" completed=", (uint64_t)orounds * stages);
    of(" forbidden=", 0); of(" errors=", oerrors); oemit();
    obarrier();
#if ORDER_TC == 254
    if (oequal(ovariant, "migration") && !othread &&
        ocontrol(13, orounds, 0) < 0) ++oerrors;
#endif
    if (!othread) emit_phase_done(onode, "done");
    _exit_program(oerrors ? 1 : 0); return 0;
}
#endif
