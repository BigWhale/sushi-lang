package main

import (
	"encoding/json"
	"fmt"
	"os"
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

func checksum(doc map[string]any) int64 {
	s := int64(doc["version"].(float64))
	for _, it := range doc["items"].([]any) {
		t := it.(map[string]any)
		s += int64(t["id"].(float64)) + int64(len(t["name"].(string))) + int64(t["price"].(float64)*4.0)
		if t["active"].(bool) {
			s++
		}
		s += int64(len(t["tags"].([]any)))
		d := t["dims"].(map[string]any)
		s += int64(d["w"].(float64)) + int64(d["h"].(float64))
	}
	return s
}

func main() {
	doc := makeDoc(2000)
	var total int64
	for round := 0; round < 20; round++ {
		text, err := json.Marshal(doc)
		if err != nil {
			fmt.Println("encode error:", err)
			os.Exit(1)
		}
		var back any
		if err := json.Unmarshal(text, &back); err != nil {
			fmt.Println("decode error:", err)
			os.Exit(1)
		}
		total += checksum(back.(map[string]any))
	}
	fmt.Println(total)
}
