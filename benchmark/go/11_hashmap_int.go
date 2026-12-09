package main

import "fmt"

func main() {
	n := int32(500000)
	var size, total int64
	for round := 0; round < 30; round++ {
		m := make(map[int32]int32)
		for i := int32(0); i < n; i++ {
			m[i*7] = i
		}
		for i := int32(0); i < n*2; i++ {
			if v, ok := m[i*7]; ok {
				total += int64(v)
			}
		}
		size += int64(len(m))
	}
	fmt.Println(size, total)
}
