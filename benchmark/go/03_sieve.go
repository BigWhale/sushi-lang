package main

import "fmt"

func main() {
	n := int32(5000000)
	count := int32(0)
	for round := 0; round < 12; round++ {
		comp := make([]bool, n)
		for i := int32(2); i < n; i++ {
			if !comp[i] {
				count++
				if i <= n/i {
					for j := i * i; j < n; j += i {
						comp[j] = true
					}
				}
			}
		}
	}
	fmt.Println(count)
}
