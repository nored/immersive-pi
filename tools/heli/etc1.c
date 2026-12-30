/* etc1 <w> <h> <in.rgb> <out.bin>: ETC1 with all mip levels, box filtered. Individual and differential mode, both splits. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
static const int T[8][2]={{2,8},{5,17},{9,29},{13,42},{18,60},{24,80},{33,106},{47,183}};
static inline int cl(int v){return v<0?0:v>255?255:v;}
static long half(uint8_t p[16][3],int flip,int s,const int c[3],int*tab,uint32_t*bits){
  long best=1L<<60;for(int t=0;t<8;t++){long e=0;uint32_t b=0;int m[4]={T[t][0],T[t][1],-T[t][0],-T[t][1]};
    for(int i=0;i<16;i++){int x=i/4,y=i%4;if((flip?y>1:x>1)!=s)continue;long q=1L<<60;int w=0;
      for(int k=0;k<4;k++){int a=cl(c[0]+m[k])-p[i][0],d=cl(c[1]+m[k])-p[i][1],f=cl(c[2]+m[k])-p[i][2];long r=3*a*a+6*d*d+f*f;if(r<q){q=r;w=k;}}
      e+=q;b|=(uint32_t)(w&1)<<i|(uint32_t)(w>>1)<<(i+16);if(e>=best)break;}
    if(e<best){best=e;*tab=t;*bits=b;}}return best;}
static void block(uint8_t p[16][3],uint8_t*o){long best=1L<<60;uint32_t H=0,L=0;
  for(int flip=0;flip<2;flip++){int a[2][3]={{0}};for(int i=0;i<16;i++){int x=i/4,y=i%4,s=flip?y>1:x>1;for(int k=0;k<3;k++)a[s][k]+=p[i][k];}
    int q5[2][3],q4[2][3],ok=1;for(int s=0;s<2;s++)for(int k=0;k<3;k++){q5[s][k]=(a[s][k]*31+1020)/2040;q4[s][k]=(a[s][k]*15+1020)/2040;}
    for(int k=0;k<3;k++){int d=q5[1][k]-q5[0][k];if(d<-4||d>3)ok=0;}
    int c[2][3];for(int s=0;s<2;s++)for(int k=0;k<3;k++)c[s][k]=ok?(q5[s][k]<<3|q5[s][k]>>2):q4[s][k]*17;
    int t[2];uint32_t b[2];long e=half(p,flip,0,c[0],&t[0],&b[0])+half(p,flip,1,c[1],&t[1],&b[1]);if(e>=best)continue;best=e;L=b[0]|b[1];H=0;
    for(int k=0;k<3;k++){int sh=24-8*k;H|=(uint32_t)(ok?(q5[0][k]<<3|((q5[1][k]-q5[0][k])&7)):(q4[0][k]<<4|q4[1][k]))<<sh;}
    H|=t[0]<<5|t[1]<<2|ok<<1|flip;}
  for(int i=0;i<4;i++){o[i]=H>>(24-8*i);o[4+i]=L>>(24-8*i);}}
int main(int n,char**v){int w=atoi(v[1]),h=atoi(v[2]);uint8_t*a=malloc((size_t)w*h*3);FILE*f=fopen(v[3],"rb");if(!f||fread(a,3,(size_t)w*h,f)!=(size_t)w*h)return 1;fclose(f);f=fopen(v[4],"wb");
  for(;;){int bw=(w+3)/4,bh=(h+3)/4;uint8_t*o=malloc((size_t)bw*bh*8);
    for(int y=0;y<bh;y++)for(int x=0;x<bw;x++){uint8_t p[16][3];for(int i=0;i<16;i++){int X=x*4+i/4,Y=y*4+i%4;if(X>=w)X=w-1;if(Y>=h)Y=h-1;memcpy(p[i],a+((size_t)Y*w+X)*3,3);}block(p,o+((size_t)y*bw+x)*8);}
    fwrite(o,8,(size_t)bw*bh,f);free(o);if(w==1&&h==1)break;int W=w>1?w/2:1,E=h>1?h/2:1;
    for(int y=0;y<E;y++)for(int x=0;x<W;x++)for(int k=0;k<3;k++){int X=x*2,Y=y*2,X1=X+1<w?X+1:X,Y1=Y+1<h?Y+1:Y;a[((size_t)y*W+x)*3+k]=(a[((size_t)Y*w+X)*3+k]+a[((size_t)Y*w+X1)*3+k]+a[((size_t)Y1*w+X)*3+k]+a[((size_t)Y1*w+X1)*3+k]+2)/4;}
    w=W;h=E;}
  fclose(f);return 0;}
