// Go comparison (roadmap 5 gate): pair of chan_buf1024.nova.
package main

import (
	"fmt"
	"time"
)

func producer(ch chan int, n int) {
	for i := 0; i < n; i++ {
		ch <- i
	}
}

func main() {
	n := 10000000
	t0 := time.Now()
	ch := make(chan int, 1024)
	go producer(ch, n)
	total := 0
	for got := 0; got < n; got++ {
		total += <-ch
	}
	fmt.Printf("BENCH chan_buf1024 elapsed_ms=%d check=%d\n", time.Since(t0).Milliseconds(), total)
}
