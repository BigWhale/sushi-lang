package main

import (
	"bytes"
	"fmt"
	"os"

	"github.com/vmihailenco/msgpack/v5"
)

func makeDoc(n int) map[string]any {
	items := make([]any, 0, n)
	for i := 0; i < n; i++ {
		items = append(items, map[string]any{
			"id":     int64(i),
			"name":   fmt.Sprintf("item-%d", i),
			"price":  float64(i) * 0.25,
			"active": i%3 == 0,
			"tags":   []any{fmt.Sprintf("t%d", i%7), fmt.Sprintf("t%d", i%11)},
			"dims":   map[string]any{"w": int64(i % 100), "h": int64(i % 37)},
		})
	}
	return map[string]any{"title": "Mostly Harmless", "version": int64(42), "items": items}
}

func toInt(v any) int64 {
	switch n := v.(type) {
	case int64:
		return n
	case uint64:
		return int64(n)
	}
	return 0
}

func checksum(doc map[string]any) int64 {
	s := toInt(doc["version"])
	for _, it := range doc["items"].([]any) {
		t := it.(map[string]any)
		s += toInt(t["id"]) + int64(len(t["name"].(string))) + int64(t["price"].(float64)*4.0)
		if t["active"].(bool) {
			s++
		}
		s += int64(len(t["tags"].([]any)))
		d := t["dims"].(map[string]any)
		s += toInt(d["w"]) + toInt(d["h"])
	}
	return s
}

func main() {
	doc := makeDoc(2000)
	var total int64
	var buf bytes.Buffer
	for round := 0; round < 100; round++ {
		buf.Reset()
		enc := msgpack.NewEncoder(&buf)
		enc.UseCompactInts(true)
		if err := enc.Encode(doc); err != nil {
			fmt.Println("encode error:", err)
			os.Exit(1)
		}
		total += int64(buf.Len())
		dec := msgpack.NewDecoder(bytes.NewReader(buf.Bytes()))
		dec.UseLooseInterfaceDecoding(true)
		var back map[string]any
		if err := dec.Decode(&back); err != nil {
			fmt.Println("decode error:", err)
			os.Exit(1)
		}
		total += checksum(back)
	}
	fmt.Println(total)
}
