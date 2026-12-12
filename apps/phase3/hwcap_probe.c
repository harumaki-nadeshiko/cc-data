#define _GNU_SOURCE
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/auxv.h>
int main(int argc, char **argv) {
    if (argc != 2) return 2;
    const int expected_pmull = atoi(argv[1]);
    const unsigned long cap = getauxval(AT_HWCAP);
    printf("P3-HWCAP hwcap=0x%lx pmull=%u aes=%u sha1=%u sha2=%u crc32=%u\n", cap,
           !!(cap & (1UL << 4)), !!(cap & (1UL << 3)),
           !!(cap & (1UL << 5)), !!(cap & (1UL << 6)),
           !!(cap & (1UL << 7)));
    if (!!(cap & (1UL << 4)) != expected_pmull) return 3;
    if ((cap & 0xe8UL) != 0xe8UL) return 4;
    puts("P3-HWCAP PASS");
    return 0;
}
