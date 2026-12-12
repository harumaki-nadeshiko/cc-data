#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>
// Ordinary Linux program: identical binary on ARM Linux and gem5; no m5 ABI.
static unsigned char buffer[1048576], readback[1048576];
static unsigned long long now(void) {
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t)) exit(90);
    return (unsigned long long)t.tv_sec * 1000000000ULL + t.tv_nsec;
}
int main(int argc, char **argv) {
    if (argc != 3) return 2;
    size_t n = strtoull(argv[2], 0, 10);
    if (!n || n > sizeof(buffer)) return 3;
    for (size_t i = 0; i < n; ++i) buffer[i] = (i * 37 + 9) & 255;
    int fd = open(argv[1], O_CREAT | O_TRUNC | O_RDWR, 0600);
    if (fd < 0) { perror("open"); return 4; }
    unsigned long long start = now();
    if (pwrite(fd, buffer, n, 0) != (ssize_t)n || fsync(fd)) { perror("write/fsync"); return 5; }
    unsigned long long elapsed = now() - start;
    if (pread(fd, readback, n, 0) != (ssize_t)n || memcmp(buffer, readback, n)) return 6;
    if (fdatasync(fd)) return 7;
    memset(readback, 0x55, 512);
    if (pread(fd, readback, 512, n) != 0 || readback[0] != 0x55) return 17;
    errno = 0;
    if (fsync(-1) != -1 || errno != EBADF) return 18;
    struct stat st;
    if (fstat(fd, &st) || st.st_size != (off_t)n) return 8;
    if (ftruncate(fd, n + 512) || posix_fallocate(fd, 0, n + 1024)) return 9;
    if (close(fd)) return 10;
    char renamed[1024];
    snprintf(renamed, sizeof(renamed), "%s.renamed", argv[1]);
    if (rename(argv[1], renamed) || stat(renamed, &st) || st.st_size != (off_t)(n + 1024)) return 11;
    fd = open(renamed, O_RDWR);
    if (fd < 0 || read(fd, readback, 512) != 512 || memcmp(buffer, readback, 512)) return 12;
    if (write(fd, buffer, 512) != 512 || fsync(fd)) return 13;
    // Each excluded storage API must fail explicitly, not silently succeed.
    errno = 0;
    if (syscall(SYS_io_setup, 1, &start) != -1 || errno != ENOSYS) return 14;
    errno = 0;
    if (syscall(SYS_sync_file_range, fd, 0, 512, 0) != -1 || errno != ENOSYS) return 15;
    errno = 0;
    if (mmap(0, 4096, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0) != MAP_FAILED || errno != ENOSYS) return 16;
    close(fd);
    fd = open(renamed, O_RDONLY);
    errno = 0;
    if (pwrite(fd, buffer, 512, 0) != -1 || errno != EBADF) return 19;
    close(fd);
    printf("P3-IO bytes=%zu elapsed_ns=%llu checksum=PASS metadata=PASS denied=PASS\n", n, elapsed);
    return 0;
}
