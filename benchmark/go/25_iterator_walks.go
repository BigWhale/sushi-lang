package main

import (
	"fmt"
	"iter"
	"os"
	"slices"
)

func walkDirect(xs []int64) int64 {
	var sum int64
	for i := 0; i < len(xs); i++ {
		y := xs[i]*3 + 1
		if y%5 != 0 {
			sum += y
		}
	}
	return sum
}

func walkValue(xs []int64) int64 {
	var sum int64
	for x := range slices.Values(xs) {
		y := x*3 + 1
		if y%5 != 0 {
			sum += y
		}
	}
	return sum
}

func mapSeq(s iter.Seq[int64], f func(int64) int64) iter.Seq[int64] {
	return func(yield func(int64) bool) {
		for x := range s {
			if !yield(f(x)) {
				return
			}
		}
	}
}

func filterSeq(s iter.Seq[int64], p func(int64) bool) iter.Seq[int64] {
	return func(yield func(int64) bool) {
		for x := range s {
			if p(x) && !yield(x) {
				return
			}
		}
	}
}

func walkAdapters(xs []int64) int64 {
	var sum int64
	mapped := mapSeq(slices.Values(xs), func(x int64) int64 { return x*3 + 1 })
	for y := range filterSeq(mapped, func(y int64) bool { return y%5 != 0 }) {
		sum += y
	}
	return sum
}

func main() {
	var xs []int64
	for i := int64(0); i < 10000000; i++ {
		xs = append(xs, (i*7919)%1000003)
	}
	direct := walkDirect(xs)
	value := walkValue(xs)
	adapters := walkAdapters(xs)
	if direct != value || direct != adapters {
		fmt.Println("mismatch", direct, value, adapters)
		os.Exit(1)
	}
	fmt.Println(direct)
}
