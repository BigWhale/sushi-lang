package main

import (
	"fmt"
	"strconv"
)

func main() {
	n := 200000
	var size, total int64
	for round := 0; round < 3; round++ {
		m := make(map[string]int32)
		for i := 0; i < n; i++ {
			m["key"+strconv.Itoa(i)] = int32(i)
		}
		for i := 0; i < n; i++ {
			if _, ok := m["key"+strconv.Itoa(i*3)]; ok {
				total++
			}
		}
		size += int64(len(m))
	}
	fmt.Println(size, total)
}
