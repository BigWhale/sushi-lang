package main

import (
	"fmt"
	"strconv"
)

func main() {
	total := 0
	for round := 0; round < 500; round++ {
		s := ""
		for i := 0; i < 5000; i++ {
			s = s + strconv.Itoa(i) + ","
		}
		total += len(s)
	}
	fmt.Println(total)
}
