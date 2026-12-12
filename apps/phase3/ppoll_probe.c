#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/syscall.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>

static int listener;
static void *peer(void *unused) {
    (void)unused;
    int fd=accept(listener,0,0);
    if(fd<0)return (void*)1;
    char byte;
    while(read(fd,&byte,1)==1) {
        struct timespec delay={.tv_nsec=5000};
        if(clock_nanosleep(CLOCK_MONOTONIC,0,&delay,0)||write(fd,&byte,1)!=1)return (void*)2;
    }
    close(fd);return 0;
}
int main(int argc,char **argv) {
    if(argc!=2)return 1;
    struct sockaddr_un addr={.sun_family=AF_UNIX};
    if(strlen(argv[1])>=sizeof(addr.sun_path))return 2;
    strcpy(addr.sun_path,argv[1]);
    listener=socket(AF_UNIX,SOCK_STREAM,0);
    if(listener<0||bind(listener,(struct sockaddr*)&addr,sizeof(addr))||listen(listener,1))return 3;
    pthread_t thread;if(pthread_create(&thread,0,peer,0))return 4;
    int fd=socket(AF_UNIX,SOCK_STREAM,0);
    if(fd<0||connect(fd,(struct sockaddr*)&addr,sizeof(addr)))return 5;
    uint64_t mask=0;struct timespec timeout={.tv_nsec=1000000},zero={0};
    short flags=POLLIN|POLLERR|POLLHUP|POLLRDHUP;
    for(int timed=0;timed<2;++timed)for(int masked=0;masked<2;++masked) {
        char byte='a'+timed*2+masked;
        if(write(fd,&byte,1)!=1)return 6;
        struct pollfd p={.fd=fd,.events=flags};
        int r=syscall(SYS_ppoll,&p,1,timed?&timeout:0,masked?&mask:0,8);
        printf("P3-PPOLL case=ready timed=%d masked=%d events=0x%x result=%d revents=0x%x errno=%d\n",timed,masked,flags,r,p.revents,errno);
        if(r!=1||!(p.revents&POLLIN)||(p.revents&POLLNVAL))return 7;
        char value;if(read(fd,&value,1)!=1||value!=byte)return 8;
    }
    struct pollfd p={.fd=fd,.events=flags};
    if(syscall(SYS_ppoll,&p,1,&zero,&mask,8)!=0||p.revents)return 9;
    struct timespec short_timeout={.tv_nsec=5000};
    if(syscall(SYS_ppoll,&p,1,&short_timeout,0,0)!=0||p.revents)return 10;
    p.events=POLLIN|POLLPRI|POLLERR|POLLHUP|POLLNVAL|POLLRDHUP;
    if(poll(&p,1,0)!=0||p.revents)return 11;
    p.fd=999;
    if(syscall(SYS_ppoll,&p,1,&zero,0,0)!=1||p.revents!=POLLNVAL)return 12;
    p.fd=fd;p.events=POLLOUT|POLLERR|POLLHUP|POLLNVAL;
    if(poll(&p,1,0)!=1||!(p.revents&POLLOUT))return 13;
    struct timespec invalid={.tv_nsec=1000000000};errno=0;
    if(syscall(SYS_ppoll,&p,1,&invalid,0,0)!=-1||errno!=EINVAL)return 14;
    shutdown(fd,SHUT_WR);
    void *result;if(pthread_join(thread,&result)||result)return 15;
    p.events=flags;p.revents=0;
    if(syscall(SYS_ppoll,&p,1,&timeout,0,0)!=1||!(p.revents&(POLLIN|POLLHUP)))return 16;
    close(fd);close(listener);unlinkat(AT_FDCWD,argv[1],0);
    puts("P3-PPOLL PASS ready-wakeup timeout null/eight-byte-sigmask output-bits nval hup invalid-timeout");
    return 0;
}
