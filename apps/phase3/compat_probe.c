#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdio.h>
#include <sys/ioctl.h>
#include <sys/prctl.h>
#include <sys/resource.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>
int main(int argc,char **argv){
 if(argc!=2)return 1;
 int fd=open(argv[1],O_CREAT|O_TRUNC|O_RDWR,0600),d=dup(fd);
 if(fd<0||d<0||write(d,"abc",3)!=3||lseek(fd,0,SEEK_CUR)!=3)return 2;
 if(dup3(fd,23,O_CLOEXEC)!=23||fcntl(23,F_GETFD)!=FD_CLOEXEC)return 3;
 int alias=fcntl(fd,F_DUPFD,30);if(alias<30)return 4;
 if(fcntl(alias,F_SETFD,FD_CLOEXEC)||fcntl(alias,F_GETFD)!=FD_CLOEXEC)return 5;
 if(fcntl(alias,F_SETFL,O_DIRECT)||!(fcntl(fd,F_GETFL)&O_DIRECT)||fcntl(fd,F_SETFL,0))return 6;
 struct flock lock={.l_type=F_WRLCK,.l_whence=SEEK_SET};if(fcntl(fd,F_SETLK,&lock))return 7;
 if(close(alias)||close(23)||close(d)||close(fd))return 8;
 int sock=socket(AF_INET,SOCK_DGRAM,0);if(sock<0)return 9;
 errno=0;if(ioctl(sock,0x8912,0)!=-1||errno!=ENOTTY)return 10;
 if(close(sock))return 11;
 struct timespec pause={.tv_nsec=5000};if(clock_nanosleep(CLOCK_MONOTONIC,0,&pause,0))return 12;
 struct pollfd ignored={.fd=-1,.events=POLLIN};if(ppoll(&ignored,1,&pause,0))return 13;
 if(prctl(PR_SET_NAME,"p3-test")||setpriority(PRIO_PROCESS,0,3)||getpriority(PRIO_PROCESS,0)!=3)return 14;
 puts("P3-COMPAT PASS dup dup3 fcntl direct lock inet-probe sleep ppoll priority prctl");return 0;
}
