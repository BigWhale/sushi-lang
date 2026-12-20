package main

import (
	"fmt"
	"os"
	"strconv"
	"strings"
	"unicode/utf8"
)

const calls = 2000000

type input struct {
	text, padded, word, num string
	parts                   []string
}

func sleft(s string, n int) string {
	for i := range s {
		if n == 0 {
			return s[:i]
		}
		n--
	}
	return s
}

func sright(s string, n int) string {
	total := utf8.RuneCountInString(s)
	if n >= total {
		return s
	}
	skip := total - n
	for i := range s {
		if skip == 0 {
			return s[i:]
		}
		skip--
	}
	return ""
}

func reverse(s string) string {
	r := []rune(s)
	for i, j := 0, len(r)-1; i < j; i, j = i+1, j-1 {
		r[i], r[j] = r[j], r[i]
	}
	return string(r)
}

func pad(s string, width int, left bool) string {
	missing := width - utf8.RuneCountInString(s)
	if missing <= 0 {
		return s
	}
	fill := strings.Repeat("*", missing)
	if left {
		return fill + s
	}
	return s + fill
}

func build(unit, word string) input {
	text := strings.Repeat(unit, 20) + " Fox "
	return input{text, "  \t" + text + " \n", word, "-12345.5",
		[]string{sleft(text, 40), sright(text, 40), word, sleft(text, 7)}}
}

func b2i(b bool) int64 {
	if b {
		return 1
	}
	return 0
}

func chars(s string, at int) int64 {
	if at < 0 {
		return -1
	}
	return int64(utf8.RuneCountInString(s[:at]))
}

const space = " \t\n\v\f\r"

func run(name string, x input, n int) int64 {
	var sum int64
	for i := 0; i < n; i++ {
		switch name {
		case "upper":
			sum += int64(len(strings.ToUpper(x.text)))
		case "lower":
			sum += int64(len(strings.ToLower(x.text)))
		case "cap":
			sum += int64(len(strings.ToUpper(x.text[:1]) + x.text[1:]))
		case "to_bytes":
			sum += int64(len([]byte(x.text)))
		case "reverse":
			sum += int64(len(reverse(x.text)))
		case "starts_with":
			sum += b2i(strings.HasPrefix(x.text, x.word))
		case "ends_with":
			sum += b2i(strings.HasSuffix(x.text, " Fox "))
		case "to_i32":
			v, _ := strconv.ParseInt(sleft(x.num, 6), 10, 32)
			sum += v
		case "to_i64":
			v, _ := strconv.ParseInt(sleft(x.num, 6), 10, 64)
			sum += v
		case "to_f64":
			v, _ := strconv.ParseFloat(x.num, 64)
			sum += int64(v)
		case "repeat":
			sum += int64(len(strings.Repeat(x.word, 30)))
		case "pad_left":
			sum += int64(len(pad(x.text, 200, true)))
		case "pad_right":
			sum += int64(len(pad(x.text, 200, false)))
		case "sleft":
			sum += int64(len(sleft(x.text, 100)))
		case "sright":
			sum += int64(len(sright(x.text, 100)))
		case "join":
			sum += int64(len(strings.Join(x.parts, ", ")))
		case "trim":
			sum += int64(len(strings.Trim(x.padded, space)))
		case "tleft":
			sum += int64(len(strings.TrimLeft(x.padded, space)))
		case "tright":
			sum += int64(len(strings.TrimRight(x.padded, space)))
		case "contains":
			sum += b2i(strings.Contains(x.text, " Fox "))
		case "find":
			sum += chars(x.text, strings.Index(x.text, " Fox "))
		case "find_last":
			sum += chars(x.text, strings.LastIndex(x.text, x.word))
		case "count":
			sum += int64(strings.Count(x.text, x.word))
		case "replace":
			sum += int64(len(strings.ReplaceAll(x.text, x.word, "cat")))
		}
	}
	return sum
}

func main() {
	names := []string{"upper", "lower", "cap", "to_bytes", "reverse", "starts_with", "ends_with", "to_i32", "to_i64", "to_f64", "repeat", "pad_left", "pad_right", "sleft", "sright", "join", "trim", "tleft", "tright", "contains", "find", "find_last", "count", "replace"}
	ascii := build("lazy dog", "lazy")
	other := build("lažy dóg", "lažy")
	for _, name := range names {
		if len(os.Args) > 1 && os.Args[1] != name {
			continue
		}
		switch {
		case len(os.Args) > 2 && os.Args[2] == "ascii":
			fmt.Println(name, run(name, ascii, calls))
		case len(os.Args) > 2 && os.Args[2] == "other":
			fmt.Println(name, run(name, other, calls))
		default:
			fmt.Println(name, run(name, ascii, calls), run(name, other, calls))
		}
	}
}
