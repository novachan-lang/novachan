package main
import "fmt"
func main(){ out:=make(chan int64,1024); n:=100000; for i:=0;i<n;i++ { go func(i int64){out<-i}(int64(i)) }; var s int64; for j:=0;j<n;j++ { s+=<-out }; fmt.Println(s) }
