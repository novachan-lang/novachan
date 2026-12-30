// Go comparison (roadmap 5 gate): pair of spawn_100k.nova.
package main

import (
	"fmt"
	"time"
)

func main() {
	n := 100000
	t0 := time.Now()
	hub := make(chan int)
	for i := 0; i < n; i++ {
		go func(v int) { hub <- v }(i)
	}
	total := 0
	for got := 0; got < n; got++ {
		total += <-hub
	}
	fmt.Printf("BENCH spawn_100k elapsed_ms=%d check=%d\n", time.Since(t0).Milliseconds(), total)
}
