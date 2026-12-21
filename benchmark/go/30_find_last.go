package main

import (
	"fmt"
	"os"
	"strings"
	"unicode/utf8"
)

func build(head, unit string, count int) []string {
	var texts []string
	for i := 0; i < 4; i++ {
		texts = append(texts, strings.Repeat("ab", i)+head+strings.Repeat(unit, count))
	}
	return texts
}

func run(texts []string, needle string, calls int) int64 {
	var sum int64
	for i := 0; i < calls; i++ {
		text := texts[i%4]
		at := strings.LastIndex(text, needle)
		if at >= 0 {
			at = utf8.RuneCountInString(text[:at])
		}
		sum += int64(at)
	}
	return sum
}

func main() {
	ascii := build("a lazy Fox ", "lazy dog ", 7110)
	other := build("ä lažy Föx ", "lažy dóg ", 5818)
	shortASCII := build("a lazy Fox ", "lazy dog ", 3)
	shortOther := build("ä lažy Föx ", "lažy dóg ", 3)
	rows := []struct {
		name   string
		texts  []string
		needle string
		calls  int
	}{
		{"scan_ascii", ascii, "Fox", 50000},
		{"scan_other", other, "Föx", 50000},
		{"many_ascii", ascii, "lazy Fox", 5000},
		{"many_other", other, "lažy Föx", 5000},
		{"short_ascii", shortASCII, "Fox", 5000000},
		{"short_other", shortOther, "Föx", 5000000},
	}
	for _, r := range rows {
		if len(os.Args) > 1 && os.Args[1] != r.name {
			continue
		}
		fmt.Println(r.name, run(r.texts, r.needle, r.calls))
	}
}
