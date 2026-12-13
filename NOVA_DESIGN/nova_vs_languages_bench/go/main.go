package main
import ("fmt";"os";"strings")
func fib(n int64) int64 { if n<2 {return n}; return fib(n-1)+fib(n-2) }
type P struct{x,y float64}
func padd(a,b P) P { return P{a.x+b.x,a.y+b.y} }
func add[T int64|float64](a,b T) T { return a+b }
func main(){ switch os.Args[1]{
case "fib": fmt.Println(fib(35))
case "floatsum": n:=1000000; xs:=make([]float64,n); for i:=range xs {xs[i]=float64(i)*0.5}; s:=0.0; for r:=0;r<50;r++ {for _,x:=range xs {s+=x*x*0.000001}}; fmt.Printf("%.2f\n",s)
case "dict": n:=500000; d:=map[string]int64{}; for i:=0;i<n;i++ {d[fmt.Sprintf("k%d",i)]=int64(i)}; var s int64; for i:=0;i<n;i++ {s+=d[fmt.Sprintf("k%d",i)]}; fmt.Println(s)
case "strcat": n:=200000; if len(os.Args)>2 { fmt.Sscan(os.Args[2],&n) }; var b strings.Builder; for i:=0;i<n;i++ {b.WriteString("x")}; fmt.Println(len(b.String()))
case "structs": p:=P{}; d:=P{1,2}; for i:=0;i<20000000;i++ {p=padd(p,d)}; fmt.Printf("%.1f\n",p.x+p.y)
case "generic": fmt.Println(add(1.5,2.5)); var s int64; for i:=int64(0);i<20000000;i++ {s=add(s,i)}; fmt.Println(s)
case "chan": ch:=make(chan int64,1024); out:=make(chan int64); go func(){for i:=int64(0);i<1000000;i++{ch<-i}; ch<- -1}(); go func(){var s int64; for{v:=<-ch; if v== -1{break}; s+=v}; out<-s}(); fmt.Println(<-out)
}}
