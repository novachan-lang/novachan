#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
static int64_t fib(int64_t n){return n<2?n:fib(n-1)+fib(n-2);}
typedef struct{double x,y;}P; static P padd(P a,P b){P r={a.x+b.x,a.y+b.y};return r;}
/* simple open-addressing string dict */
typedef struct{char*k;int64_t v;}E;
static uint64_t h(const char*s){uint64_t x=1469598103934665603ULL;while(*s){x^=(unsigned char)*s++;x*=1099511628211ULL;}return x;}
int main(int argc,char**argv){
 const char*w=argv[1];
 if(!strcmp(w,"fib")) printf("%lld\n",(long long)fib(35));
 else if(!strcmp(w,"floatsum")){int n=1000000;double*xs=malloc(n*sizeof(double));for(int i=0;i<n;i++)xs[i]=i*0.5;double s=0;for(int r=0;r<50;r++)for(int i=0;i<n;i++){double x=xs[i];s+=x*x*0.000001;}printf("%.2f\n",s);}
 else if(!strcmp(w,"dict")){int n=500000;size_t cap=1<<21;E*t=calloc(cap,sizeof(E));char b[32];for(int i=0;i<n;i++){snprintf(b,32,"k%d",i);size_t j=h(b)&(cap-1);while(t[j].k&&strcmp(t[j].k,b))j=(j+1)&(cap-1);if(!t[j].k)t[j].k=strdup(b);t[j].v=i;}int64_t s=0;for(int i=0;i<n;i++){snprintf(b,32,"k%d",i);size_t j=h(b)&(cap-1);while(strcmp(t[j].k,b))j=(j+1)&(cap-1);s+=t[j].v;}printf("%lld\n",(long long)s);}
 else if(!strcmp(w,"strcat")){int n=argc>2?atoi(argv[2]):200000;size_t cap=16,len=0;char*s=malloc(cap);for(int i=0;i<n;i++){if(len+2>cap){cap*=2;s=realloc(s,cap);}s[len++]='x';}s[len]=0;printf("%zu\n",strlen(s));}
 else if(!strcmp(w,"structs")){P p={0,0},d={1,2};for(int i=0;i<20000000;i++)p=padd(p,d);printf("%.1f\n",p.x+p.y);}
 else if(!strcmp(w,"generic")){int64_t s=0;for(int64_t i=0;i<20000000;i++)s+=i;printf("%lld\n",(long long)s);}
 return 0;}
