#define _GNU_SOURCE
#include <fcntl.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
static atomic_int ready, go;
static int fd;
static void *worker(void *arg) {
    long id = (long)arg;
    char data[4096], value[4096];
    memset(data, 'A' + id, sizeof(data));
    atomic_fetch_add(&ready, 1);
    while (!atomic_load(&go)) {}
    if (pwrite(fd, data, sizeof(data), id * 4096) != 4096 || fsync(fd) ||
        pread(fd, value, sizeof(value), id * 4096) != 4096 || memcmp(data, value, sizeof(data))) return (void*)1;
    return 0;
}
int main(int argc, char **argv) {
    if (argc != 2) return 2;
    fd = open(argv[1], O_CREAT | O_TRUNC | O_RDWR, 0600);
    if (fd < 0) return 3;
    pthread_t threads[7];
    for (long i = 0; i < 7; ++i) if (pthread_create(&threads[i], 0, worker, (void*)i)) return 4;
    while (atomic_load(&ready) != 7) {}
    atomic_store(&go, 1);
    for (int i = 0; i < 7; ++i) { void *result; if (pthread_join(threads[i], &result) || result) return 5; }
    if (close(fd)) return 6;
    puts("P3-CONCURRENT threads=7 write=7 fsync=7 read=7 checksum=PASS");
    return 0;
}
