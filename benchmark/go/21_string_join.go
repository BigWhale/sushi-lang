package main

import (
	"fmt"
	"strconv"
	"strings"
)

func main() {
	var parts []string
	for i := 0; i < 50000; i++ {
		parts = append(parts, strconv.Itoa(i)+",")
	}
	total := 0
	for round := 0; round < 1000; round++ {
		s := strings.Join(parts, "")
		total += len(s)
	}
	fmt.Println(total)
}
