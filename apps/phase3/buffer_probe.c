#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <malloc.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
int main(int argc,char **argv) {
 if(argc!=4)return 2;
 const size_t n=1048576; const char *kind=argv[1];
 int target=open(argv[2],O_CREAT|O_TRUNC|O_RDWR,0600),source=-1;
 if(target<0)return 3;
 unsigned char *buffer;
 if(!strcmp(kind,"invalid")){buffer=mmap(0,n,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);if(buffer==MAP_FAILED)return 5;munmap(buffer,n);}
 else if(!strcmp(kind,"heap")){mallopt(M_MMAP_THRESHOLD,2*n);buffer=malloc(n);}
 else if(!strcmp(kind,"file")){
   source=open(argv[3],O_RDONLY);if(source<0)return 4;
   buffer=mmap(0,n,PROT_READ,MAP_PRIVATE,source,0);
 }else buffer=mmap(0,n,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
 if(buffer==MAP_FAILED||!buffer)return 5;
 if(!strcmp(kind,"all"))for(size_t i=0;i<n;++i)buffer[i]=(unsigned char)(i*13+7);
 else if(strcmp(kind,"file")&&strcmp(kind,"invalid"))buffer[0]=0x41;
 errno=0;ssize_t written=pwrite(target,buffer,n,0);int error=errno;
 printf("P3-BUFFER kind=%s va=%p size=%zu result=%zd errno=%d\n",kind,buffer,n,written,error);
 if(written==n){
   unsigned char check[4096];
   for(size_t base=0;base<n;base+=sizeof(check)){
    if(pread(target,check,sizeof(check),base)!=sizeof(check))return 6;
    for(size_t i=0;i<sizeof(check);++i){size_t p=base+i;unsigned char expected;
     if(!strcmp(kind,"file"))expected=(unsigned char)(p*17+11);
     else if(!strcmp(kind,"all"))expected=(unsigned char)(p*13+7);
     else expected=p==0?0x41:0;
     if(check[i]!=expected)return 7;
    }
   }
   puts("P3-BUFFER checksum=PASS");
 }else if(error!=EFAULT)return 8;
 close(target);if(source>=0)close(source);
 return 0;
}
