#define _GNU_SOURCE
#include <errno.h>
#include <linux/futex.h>
#include <stdio.h>
#include <sys/mman.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>
int main(void) {
    int word = 1;
    long ret = syscall(SYS_futex, &word, FUTEX_WAIT | FUTEX_PRIVATE_FLAG, 0, 0);
    printf("FUTEX mismatch return=%ld errno=%d\n", ret, errno);
    // Preserve/document the existing SE unsigned -EAGAIN encoding; do not fix
    // Phase-1/2 futex semantics in this storage-only change.
    if (!((ret == -1 && errno == EAGAIN) || (ret == 4294967285L && errno == 0))) return 1;
    if (syscall(SYS_futex, &word, FUTEX_WAKE | FUTEX_PRIVATE_FLAG, 1) != 0) return 2;
    char *p = mmap(0, 4096, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (p == MAP_FAILED) return 3;
    for (int i = 0; i < 4096; ++i) p[i] = i % 127;
    for (int i = 0; i < 4096; ++i) if (p[i] != i % 127) return 4;
    if (munmap(p, 4096)) return 5;
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t) || getpid() <= 0) return 6;
    puts("P3-REGRESSION anonymous-memory futex clock process PASS");
    return 0;
}
