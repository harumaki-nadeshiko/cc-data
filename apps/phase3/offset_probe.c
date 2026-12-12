#define _GNU_SOURCE
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
int main(int argc, char **argv) {
    if (argc != 2) return 1;
    mode_t old = umask(0027);
    if (umask(old) != 0027) return 2;
    int fd = open(argv[1], O_CREAT | O_TRUNC | O_RDWR, 0600);
    if (fd < 0 || write(fd, "abcdefgh", 8) != 8 || lseek(fd, 2, SEEK_SET) != 2) return 3;
    char data[16] = {0};
    if (pread(fd, data, 2, 6) != 2 || memcmp(data, "gh", 2) || lseek(fd, 0, SEEK_CUR) != 2) return 4;
    if (pwrite(fd, "XY", 2, 4) != 2 || lseek(fd, 0, SEEK_CUR) != 2) return 5;
    if (read(fd, data, 4) != 4 || memcmp(data, "cdXY", 4) || lseek(fd, 0, SEEK_CUR) != 6) return 6;
    if (write(fd, "Z", 1) != 1 || lseek(fd, 0, SEEK_CUR) != 7) return 7;
    if (pread(fd, data, 8, 0) != 8 || memcmp(data, "abcdXYZh", 8)) return 8;
    if (fsync(fd) || close(fd) || faccessat(AT_FDCWD, argv[1], R_OK, 0) || unlinkat(AT_FDCWD, argv[1], 0)) return 9;
    puts("P3-OFFSET PASS explicit-offset-preserved sequential-offset-shared umask");
    return 0;
}
