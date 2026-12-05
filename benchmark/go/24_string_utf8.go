package main

import (
	"fmt"
	"strings"
	"unicode/utf8"
)

func main() {
	unit := "jméno=Příliš žluťoučký kůň,město=東京都 渋谷区,jídlo=🍣🍱🍙 sushi,nápoj=čaj 緑茶 🍵,"
	text := strings.Repeat(unit, 560) + "konec=🏁 ďábelské ódy"
	padded := "  \t" + text + " \n"
	n := utf8.RuneCountInString(text)
	sum := 0

	for k := 0; k < 5000; k++ {
		sum += utf8.RuneCountInString(text)
	}

	for k := 0; k < 2; k++ {
		runes := []rune(text)
		for x, y := 0, len(runes)-1; x < y; x, y = x+1, y-1 {
			runes[x], runes[y] = runes[y], runes[x]
		}
		sum += len(string(runes))
	}

	runes := []rune(text)
	for i := 0; i < 3000; i++ {
		a := n/2 - 100 + i%50
		mid := string(runes[a : a+200])
		sum += len(mid)
	}

	for i := 0; i < n; i++ {
		sum += utf8.RuneLen(runes[i])
	}

	for k := 0; k < 3000; k++ {
		sum += utf8.RuneCountInString(text[:strings.Index(text, "konec=")])
	}

	for k := 0; k < 1000; k++ {
		parts := strings.Split(text, ",")
		sum += len(parts)
	}

	for k := 0; k < 10000; k++ {
		t := strings.TrimSpace(padded)
		sum += len(t)
	}

	for k := 0; k < 2000; k++ {
		up := strings.ToUpper(text)
		sum += len(up)
	}

	for k := 0; k < 2; k++ {
		rest := text
		for len(rest) > 0 {
			eq := strings.Index(rest, "=")
			if eq < 0 {
				break
			}
			sum += utf8.RuneCountInString(rest[:eq])
			rest = rest[eq+1:]
			comma := strings.Index(rest, ",")
			if comma < 0 {
				comma = len(rest)
			}
			sum += utf8.RuneCountInString(rest[:comma])
			if comma == len(rest) {
				break
			}
			rest = rest[comma+1:]
		}
	}

	fmt.Println(n, sum)
}
