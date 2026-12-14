import java.util.*;import java.util.concurrent.*;
public class Main{static long fib(long n){return n<2?n:fib(n-1)+fib(n-2);}
record P(double x,double y){} static P padd(P a,P b){return new P(a.x()+b.x(),a.y()+b.y());}
public static void main(String[] a)throws Exception{switch(a[0]){
case "fib"->System.out.println(fib(35));
case "floatsum"->{int n=1000000;double[]xs=new double[n];for(int i=0;i<n;i++)xs[i]=i*0.5;double s=0;for(int r=0;r<50;r++)for(double x:xs)s+=x*x*0.000001;System.out.printf("%.2f%n",s);}
case "dict"->{int n=500000;HashMap<String,Long>d=new HashMap<>();for(int i=0;i<n;i++)d.put("k"+i,(long)i);long s=0;for(int i=0;i<n;i++)s+=d.get("k"+i);System.out.println(s);}
case "strcat"->{StringBuilder b=new StringBuilder();for(int i=0;i<200000;i++)b.append("x");System.out.println(b.length());}
case "structs"->{P p=new P(0,0),d=new P(1,2);for(int i=0;i<20000000;i++)p=padd(p,d);System.out.println(p.x()+p.y());}
case "generic"->{long s=0;for(long i=0;i<20000000;i++)s+=i;System.out.println(s);}
case "chan"->{var ch=new LinkedBlockingQueue<Long>();var out=new LinkedBlockingQueue<Long>();
 Thread.ofVirtual().start(()->{try{for(long i=0;i<1000000;i++)ch.put(i);ch.put(-1L);}catch(Exception e){}});
 Thread.ofVirtual().start(()->{try{long s=0;while(true){long v=ch.take();if(v==-1)break;s+=v;}out.put(s);}catch(Exception e){}});
 System.out.println(out.take());}
}}}
