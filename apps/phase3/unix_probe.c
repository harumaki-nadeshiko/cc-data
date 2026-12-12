#define _GNU_SOURCE
#include <errno.h>
#include <pthread.h>
#include <fcntl.h>
#include <poll.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <sys/un.h>
#include <unistd.h>
static int server;
static void *serve(void *unused) {
    (void)unused;
    struct sockaddr_un peer;
    socklen_t len = sizeof(peer);
    int fd = accept(server, (struct sockaddr*)&peer, &len);
    if (fd < 0) return (void*)1;
    char data[4];
    if (read(fd, data, 4) != 4 || memcmp(data, "ping", 4)) return (void*)2;
    if (write(fd, "pong", 4) != 4 || close(fd)) return (void*)3;
    return 0;
}
int main(int argc, char **argv) {
    if (argc != 2 || strlen(argv[1]) >= sizeof(((struct sockaddr_un*)0)->sun_path)) return 1;
    errno = 0;
    if (socket(AF_INET, SOCK_STREAM, 0) != -1 || errno != EAFNOSUPPORT) return 2;
    errno = 0;
    if (socket(AF_INET6, SOCK_STREAM, 0) != -1 || errno != EAFNOSUPPORT) return 3;
    errno = 0;
    if (socket(AF_UNIX, SOCK_DGRAM, 0) != -1 || errno != EPROTONOSUPPORT) return 4;
    server = socket(AF_UNIX, SOCK_STREAM, 0);
    if (server < 0) return 5;
    int one = 1;
    if (setsockopt(server, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one))) return 6;
    struct sockaddr_un addr = {.sun_family = AF_UNIX}, actual;
    strcpy(addr.sun_path, argv[1]);
    if (bind(server, (struct sockaddr*)&addr, sizeof(addr)) || listen(server, 4)) return 7;
    socklen_t len = sizeof(actual);
    if (getsockname(server, (struct sockaddr*)&actual, &len) || strcmp(actual.sun_path, argv[1])) return 8;
    pthread_t thread;
    if (pthread_create(&thread, 0, serve, 0)) return 9;
    int client = socket(AF_UNIX, SOCK_STREAM, 0);
    if (client < 0 || connect(client, (struct sockaddr*)&addr, sizeof(addr))) return 10;
    int alias = dup(client);
    if (alias < 0 || fcntl(alias, F_SETFL, O_NONBLOCK) || !(fcntl(client,F_GETFL)&O_NONBLOCK)) return 20;
    if (fcntl(client,F_SETFL,0) || (fcntl(alias,F_GETFL)&O_NONBLOCK)) return 21;
    if (close(alias)) return 22;
    struct pollfd writable = {.fd=client,.events=POLLOUT};
    if (poll(&writable,1,0)!=1 || !(writable.revents&POLLOUT)) return 23;
    if (send(client, "ping", 4, MSG_NOSIGNAL) != 4) return 11;
    char data[4];
    if (recv(client, data, 4, 0) != 4 || memcmp(data, "pong", 4)) return 12;
    errno = 0;
    if (sendmsg(client, 0, 0) != -1 || errno != ENOSYS) return 13;
    errno = 0;
    if (recvmsg(client, 0, 0) != -1 || errno != ENOSYS) return 14;
    if (shutdown(client,SHUT_RDWR) || close(client)) return 15;
    void *result;
    if (pthread_join(thread, &result) || result) return 16;
    struct timeval timeout = {.tv_sec = 0, .tv_usec = 5};
    if (setsockopt(server, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout))) return 17;
    errno = 0;
    if (accept(server, 0, 0) != -1 || errno != EAGAIN) return 18;
    if (close(server) || unlinkat(-100, argv[1], 0)) return 19;
    puts("P3-UNIX-PROBE PASS stream bind listen accept connect names rw send recv timeout denied");
    return 0;
}
