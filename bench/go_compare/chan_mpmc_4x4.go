// Go comparison (roadmap 5 gate): pair of chan_mpmc_4x4.nova.
package main

import (
	"fmt"
	"time"
)

func producer(ch chan int, lo, n int) {
	for i := lo; i < lo+n; i++ {
		ch <- i
	}
}

func consumer(ch chan int, n int, done chan int) {
	s := 0
	for k := 0; k < n; k++ {
		s += <-ch
	}
	done <- s
}

func main() {
	n := 10000000
	per := n / 4
	t0 := time.Now()
	ch := make(chan int, 1024)
	done := make(chan int)
	for p := 0; p < 4; p++ {
		go producer(ch, p*per, per)
		go consumer(ch, per, done)
	}
	total := 0
	for c := 0; c < 4; c++ {
		total += <-done
	}
	fmt.Printf("BENCH chan_mpmc_4x4 elapsed_ms=%d check=%d\n", time.Since(t0).Milliseconds(), total)
}
