// Two processes use the SAME VA with DISTINCT PAs. Unmapping process 1 must
// neither overwrite process 0 nor return stale bytes to the next allocation.
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <unistd.h>
static void mark(const char *name) {
    int fd = open(name, O_CREAT | O_WRONLY, 0600);
    if (fd < 0) exit(2);
    close(fd);
}
static void wait_for(const char *name) {
    for (int i = 0; i < 10000; ++i) {
        int fd = open(name, O_RDONLY);
        if (fd >= 0) { close(fd); return; }
        usleep(100);
    }
    exit(3);
}
int main(int argc, char **argv) {
    if (argc != 2) return 4;
    int role = atoi(argv[1]);
    volatile unsigned char *p = mmap((void *)0x1000000000ULL, 4096, PROT_READ | PROT_WRITE,
                                    MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED, -1, 0);
    if ((void *)p == MAP_FAILED) return 5;
    for (int i = 0; i < 4096; ++i) p[i] = role ? 0xa5 : 0x5a;
    if (role == 0) {
        mark("/p5/owner-ready"); wait_for("/p5/owner-unmapped");
        for (int i = 0; i < 4096; ++i) if (p[i] != 0x5a) {
            printf("FAIL other process zeroed my page byte=%d got=%u\n", i, p[i]);
            return 6;
        }
        mark("/p5/owner-checked");
    } else {
        wait_for("/p5/owner-ready");
        if (munmap((void *)p, 4096)) return 7;
        mark("/p5/owner-unmapped"); wait_for("/p5/owner-checked");
        p = mmap((void *)0x1000000000ULL, 4096, PROT_READ | PROT_WRITE,
                 MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED, -1, 0);
        if ((void *)p == MAP_FAILED) return 8;
        for (int i = 0; i < 4096; ++i) if (p[i]) {
            printf("FAIL recycled page not zero byte=%d got=%u\n", i, p[i]);
            return 9;
        }
    }
    printf("PAGE OWNER PASS role=%d\n", role);
}
