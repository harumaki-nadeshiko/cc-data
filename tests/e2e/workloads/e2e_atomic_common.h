#ifndef E2E_ATOMIC_COMMON_H
#define E2E_ATOMIC_COMMON_H
#include "dsm_access.h"
#include "e2e_common.h"
#include <stdint.h>
static int m1_llsc;
static uint32_t m1_cas32(volatile uint32_t *p,uint32_t expected,uint32_t desired)
{
    if(m1_llsc) {
        uint32_t old,failed;
        do {
            __asm__ volatile("ldxr %w0, [%1]" : "=&r"(old) : "r"(p) : "memory");
            if(old!=expected) { __asm__ volatile("clrex" ::: "memory"); return old; }
            __asm__ volatile("stxr %w0, %w2, [%1]" : "=&r"(failed) : "r"(p),"r"(desired) : "memory");
        } while(failed);
        return old;
    }
    __asm__ volatile("cas %w0, %w2, [%1]" : "+r"(expected) : "r"(p),"r"(desired) : "memory");
    return expected;
}
static uint32_t m1_exchange32(volatile uint32_t *p,uint32_t value)
{
    uint32_t old,failed;
    if(m1_llsc) {
        do {
            __asm__ volatile("ldxr %w0, [%1]" : "=&r"(old) : "r"(p) : "memory");
            __asm__ volatile("stxr %w0, %w2, [%1]" : "=&r"(failed) : "r"(p),"r"(value) : "memory");
        } while(failed);
        return old;
    }
    __asm__ volatile("swp %w2, %w0, [%1]" : "=&r"(old) : "r"(p),"r"(value) : "memory");
    return old;
}
#ifndef M1_DEFAULT_ROUNDS
#define M1_DEFAULT_ROUNDS 1000
#endif

/* No syscall or global barrier occurs inside any primitive. The LL/SC entry
 * executes the architectural algorithm, not a compare-value imitation of SC. */
static uint64_t m1_cas(volatile uint64_t *p,uint64_t expected,uint64_t desired)
{
    if(!m1_llsc) {
        __asm__ volatile("cas %0, %2, [%1]" : "+r"(expected) : "r"(p),"r"(desired) : "memory");
        return expected;
    }
    uint64_t old; unsigned failed;
    do {
        __asm__ volatile("ldxr %0, [%1]" : "=&r"(old) : "r"(p) : "memory");
        if(old!=expected) { __asm__ volatile("clrex" ::: "memory"); return old; }
        __asm__ volatile("stxr %w0, %2, [%1]" : "=&r"(failed) : "r"(p),"r"(desired) : "memory");
    } while(failed);
    return old;
}
static uint64_t m1_add(volatile uint64_t *p,uint64_t value)
{
    uint64_t old,next; unsigned failed;
    if(!m1_llsc) {
        __asm__ volatile("ldadd %2, %0, [%1]" : "=&r"(old) : "r"(p),"r"(value) : "memory");
        return old;
    }
    do {
        __asm__ volatile("ldxr %0, [%1]" : "=&r"(old) : "r"(p) : "memory");
        next=old+value;
        __asm__ volatile("stxr %w0, %2, [%1]" : "=&r"(failed) : "r"(p),"r"(next) : "memory");
    } while(failed);
    return old;
}
static uint64_t m1_exchange(volatile uint64_t *p,uint64_t value)
{
    uint64_t old; unsigned failed;
    if(!m1_llsc) {
        __asm__ volatile("swp %2, %0, [%1]" : "=&r"(old) : "r"(p),"r"(value) : "memory");
        return old;
    }
    do {
        __asm__ volatile("ldxr %0, [%1]" : "=&r"(old) : "r"(p) : "memory");
        __asm__ volatile("stxr %w0, %2, [%1]" : "=&r"(failed) : "r"(p),"r"(value) : "memory");
    } while(failed);
    return old;
}
static uint32_t m1_add32(volatile uint32_t *p,uint32_t value)
{
    uint32_t old,next,failed;
    if(!m1_llsc) {
        __asm__ volatile("ldadd %w2, %w0, [%1]" : "=&r"(old) : "r"(p),"r"(value) : "memory");
        return old;
    }
    do {
        __asm__ volatile("ldxr %w0, [%1]" : "=&r"(old) : "r"(p) : "memory");
        next=old+value;
        __asm__ volatile("stxr %w0, %w2, [%1]" : "=&r"(failed) : "r"(p),"r"(next) : "memory");
    } while(failed);
    return old;
}
static unsigned m1_sc(volatile uint64_t *p,uint64_t value)
{
    unsigned failed;
    __asm__ volatile("stxr %w0, %2, [%1]" : "=&r"(failed) : "r"(p),"r"(value) : "memory");
    return failed;
}
static uint64_t m1_ll(volatile uint64_t *p)
{
    uint64_t old;
    __asm__ volatile("ldxr %0, [%1]" : "=&r"(old) : "r"(p) : "memory");
    return old;
}
static int m1_dec(char *b,int n,uint64_t v)
{
    char tmp[24]; int k=0;
    do { tmp[k++]='0'+v%10; v/=10; } while(v);
    while(k) b[n++]=tmp[--k];
    return n;
}
static int m1_text(char *b,int n,const char *s)
{ while(*s) b[n++]=*s++; return n; }
static void m1_record(const char *kind,unsigned node,unsigned thread,
                      unsigned generation,uint64_t old,uint64_t value,unsigned errors)
{
    char b[512]; int n=0;
    n=m1_text(b,n,"[M1-"); n=m1_text(b,n,kind); n=m1_text(b,n,"] tc=");
    n=m1_dec(b,n,M1_TC);
    const char *fields[]={" node="," thread="," generation="," old="," value="," errors="};
    uint64_t values[]={node,thread,generation,old,value,errors};
    for(unsigned i=0;i<6;++i) { n=m1_text(b,n,fields[i]); n=m1_dec(b,n,values[i]); }
    b[n++]='\n'; _raw_write(b,n);
}
static void m1_barrier(unsigned mask,unsigned threads)
{
    __asm__ volatile("dsb sy" ::: "memory");
    _syscall3(SYS_SYNC_WAIT,mask,threads,0);
}
static unsigned m1_arg(int argc,char **argv,int index,unsigned fallback)
{ return argc>index ? (unsigned)parse_int(argv[index]) : fallback; }

static int m1_run(int argc,char **argv)
{
    const unsigned node=m1_arg(argc,argv,1,0), cpu=m1_arg(argc,argv,2,0)%4;
    const unsigned rounds=m1_arg(argc,argv,3,M1_DEFAULT_ROUNDS);
    const unsigned threads=m1_arg(argc,argv,4,1);
    const unsigned seed=m1_arg(argc,argv,6,101);
    m1_llsc=argc>5 && argv[5][0]=='l' && argv[5][1]=='l';
    if(threads!=1 && threads!=4) return 2;
    if(cpu>=threads) { _exit_program(0); return 0; }
    char name[24]; int len=m1_text(name,0,"TC"); len=m1_dec(name,len,M1_TC); name[len]=0;
    if(!cpu) emit_e2e_meta(node,name);
    const unsigned mask=(1U<<NUM_NODES)-1;
    unsigned errors=0;
    unsigned home=NUM_NODES>1 ? 1 : 0;
    volatile uint64_t *p=(volatile uint64_t*)dsm_addr(home,0x60000);
    if(node==0 && cpu==0) *p=0;
    m1_barrier(mask,threads);
#if M1_TC == 241
    for(unsigned g=0;g<rounds;++g) {
        const uint64_t token=1+node*threads+cpu;
        uint64_t old=m1_cas(p,0,token);
        m1_record("OP",node,cpu,g,old,token,0);
        // Reset is outside the operation, after every contender has returned.
        m1_barrier(mask,threads);
        if(node==0 && cpu==0) {
            uint64_t winner=m1_exchange(p,0);
            errors+=winner<1 || winner>NUM_NODES*threads;
            m1_record("RESET",node,cpu,g,winner,0,errors);
        }
        m1_barrier(mask,threads);
    }
    if(node==0 && cpu==0) {
        errors+=m1_cas(p,0,0)!=0; // same-value CAS is still a write action
        errors+=m1_cas(p,7,13)!=0; // explicit compare mismatch
        volatile uint32_t *word=(volatile uint32_t*)dsm_addr(home,0x600c4);
        errors+=m1_cas32(word,0,0x1234)!=0;
        errors+=m1_cas32(word,1,0x7777)!=0x1234;
        m1_record("CAS-BOUNDARY",node,cpu,0,0,0,errors);
    }
#elif M1_TC == 242
    for(unsigned g=0;g<rounds;++g) {
        uint64_t old=m1_add(p,1);
        m1_record("OP",node,cpu,g,old,1,0);
    }
    m1_barrier(mask,threads);
    if(node==0 && cpu==0) {
        uint64_t final=m1_add(p,0);
        errors+=final!=(uint64_t)NUM_NODES*threads*rounds;
        m1_record("FINAL",node,cpu,rounds,final,final,errors);
        // Wraparound and neighbour bytes are real values, not checksums.
        volatile uint64_t *q=(volatile uint64_t*)dsm_addr(home,0x60080);
        m1_exchange(q,0xa5a5a5a5ffffffffULL);
        uint32_t before=m1_add32((volatile uint32_t*)q,1);
        uint64_t after=m1_add(q,0);
        errors+=before!=0xffffffffU || after!=0xa5a5a5a500000000ULL;
        m1_record("GUARD",node,cpu,0,before,after,errors);
    }
#elif M1_TC == 247
    if(NUM_NODES<3) return 2;
    for(unsigned g=0;g<rounds;++g) {
        unsigned h=(g+seed)%NUM_NODES, owner=(h+NUM_NODES-1)%NUM_NODES;
        unsigned socket=g%NUM_SOCKETS;
        /* Three independently judged primitives. A fresh generation begins
         * with an ordinary dirty-owner write on each dedicated line. */
        for(unsigned op=0;op<3;++op) {
            volatile uint64_t *line=(volatile uint64_t*)dsm_addr_plane(h,socket,0x61000+op*64);
            uint64_t base=op==0 ? 0 : (uint64_t)g*0x10000;
            if(node==owner && cpu==0) *line=base;
            m1_barrier(mask,threads);
            uint64_t token=1+(uint64_t)g*NUM_NODES*threads+node*threads+cpu;
            uint64_t old=op==0 ? m1_cas(line,0,token) :
                         op==1 ? m1_add(line,1) : m1_exchange(line,token);
            m1_record(op==0 ? "CAS" : op==1 ? "ADD" : "XCHG",node,cpu,g,old,token,0);
            m1_record("ROUTE",node,cpu,g,h,owner,0);
            m1_barrier(mask,threads);
            if(node==0 && cpu==0) {
                uint64_t final=m1_add(line,0);
                if(op==0) errors+=final<1 || final>(uint64_t)(g+1)*NUM_NODES*threads;
                if(op==1) errors+=final!=base+NUM_NODES*threads;
                m1_record(op==0 ? "CAS-FINAL" : op==1 ? "ADD-FINAL" : "XCHG-FINAL",node,cpu,g,final,base,errors);
            }
            m1_barrier(mask,threads);
        }
    }
#elif M1_TC == 243 || M1_TC == 248
    for(unsigned g=0;g<rounds;++g) {
        uint64_t token=1+(uint64_t)g*NUM_NODES*threads+node*threads+cpu;
        uint64_t old=m1_exchange(p,token);
        m1_record("OP",node,cpu,g,old,token,0);
    }
    m1_barrier(mask,threads);
    if(node==0 && cpu==0) {
        uint64_t final=m1_add(p,0);
        m1_record("FINAL",node,cpu,rounds,final,final,errors);
    }
#elif M1_TC == 244
    for(unsigned g=0;g<rounds;++g) {
        if(node==0 && cpu==0) m1_exchange(p,7);
        m1_barrier(mask,threads);
        uint64_t old=0;
        if(node==0 && cpu==0) old=m1_ll(p);
        m1_barrier(mask,threads);
        if(node==(NUM_NODES>1 ? 1U:0U) && cpu==0) {
            m1_exchange(p,8); m1_exchange(p,7);
        }
        m1_barrier(mask,threads);
        if(node==0 && cpu==0) {
            unsigned status=m1_sc(p,9);
            errors+=old!=7 || status==0;
            // Untagged CAS permits ABA; tagged CAS rejects the old generation.
            errors+=m1_cas(p,7,9)!=7;
            m1_exchange(p,((uint64_t)(g+1)<<32)|7);
            errors+=m1_cas(p,((uint64_t)g<<32)|7,10)==(((uint64_t)g<<32)|7);
            m1_record("ABA",node,cpu,g,status,old,errors);
            uint64_t control=m1_ll(p);
            unsigned control_status=m1_sc(p,control);
            errors+=control_status!=0;
            m1_record("SC-CONTROL",node,cpu,g,control_status,control,errors);
        }
        m1_barrier(mask,threads);
    }
#elif M1_TC == 245
    for(unsigned g=0;g<rounds;++g) {
        unsigned owner=(g+seed)%NUM_NODES;
        if(node==owner && cpu==0) {
            *p=0x10000+g;
            m1_record("WRITE",node,cpu,g,0,0x10000+g,0);
        }
        m1_barrier(mask,threads);
        if(node==(owner+1)%NUM_NODES && cpu==0) {
            uint64_t old=m1_add(p,1);
            errors+=old!=0x10000+g;
            m1_record("OP",node,cpu,g,old,1,errors);
        }
        m1_barrier(mask,threads);
        /* A real shared fanout followed by an atomic must invalidate sharers;
         * the preceding dirty phase must recall the latest owner bytes. */
        if(!cpu) { volatile uint64_t read=*p; errors+=read!=0x10001+g; }
        m1_barrier(mask,threads);
        if(node==owner && cpu==0) {
            uint64_t old=m1_exchange(p,0x20000+g);
            errors+=old!=0x10001+g;
            m1_record("INVALIDATE",node,cpu,g,old,0x20000+g,errors);
        }
        m1_barrier(mask,threads);
    }
#elif M1_TC == 246
    for(unsigned g=0;g<rounds;++g) {
        /* 96 generations cover four real preparations x all 4/8-byte offsets.
         * Alternate exact/overflow HA addresses; no state is fabricated. */
        unsigned scenario=(g+seed)%96, state=scenario/24, word=scenario%24;
        unsigned size=word<16 ? 4:8, offset=word<16 ? word*4:(word-16)*8;
        {
            unsigned address=(g%2 ? 0x7000000:0x80000)+scenario*64;
            volatile uint64_t *line=(volatile uint64_t*)dsm_addr_plane(home,g%NUM_SOCKETS,address);
            if(node==0 && cpu==0) for(unsigned w=0;w<8;++w) m1_exchange(line+w,0xa5a5a5a5a5a5a5a5ULL);
            m1_barrier(mask,threads);
            if(state==1 && !cpu) { volatile uint64_t read=line[0]; (void)read; }
            if(state==2 && node==0 && cpu==0) {
                /* Adapter's TC246-only directed RU(no write) preparation. */
                volatile uint64_t read=line[0]; (void)read;
            }
            if(state==3 && node==0 && cpu==0) line[0]=0xa5a5a5a5a5a5a5a5ULL;
            m1_barrier(mask,threads);
            if(node==0 && cpu==0) {
                volatile uint8_t *bytes=(volatile uint8_t*)line;
                uint64_t old=size==4 ? m1_exchange32((volatile uint32_t*)(bytes+offset),g+1) :
                                      m1_exchange((volatile uint64_t*)(bytes+offset),g+1);
                errors+=old!=(size==4 ? 0xa5a5a5a5ULL:0xa5a5a5a5a5a5a5a5ULL);
                for(unsigned w=0;w<8;++w) {
                    uint64_t expected=0xa5a5a5a5a5a5a5a5ULL;
                    if(w==offset/8) {
                        unsigned shift=(offset%8)*8;
                        uint64_t bitmask=size==4 ? 0xffffffffULL:~0ULL;
                        expected=(expected & ~(bitmask<<shift)) | (((uint64_t)g+1)<<shift);
                    }
                    errors+=m1_add(line+w,0)!=expected;
                }
                m1_record("STATE",node,cpu,g,size,offset,errors);
            }
            m1_barrier(mask,threads);
        }
    }
#endif
    m1_barrier(mask,threads);
    m1_record("RESULT",node,cpu,rounds,rounds,seed,errors);
    m1_barrier(mask,threads);
    if(!cpu) emit_phase_done(node,"done");
    _exit_program(errors ? 1:0);
    return 0;
}
#endif
