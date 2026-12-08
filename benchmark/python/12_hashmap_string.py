def main():
    n = 200000
    size = 0
    total = 0
    for _ in range(3):
        m = {}
        for i in range(n):
            m[f"key{i}"] = i
        for i in range(n):
            if f"key{i * 3}" in m:
                total += 1
        size += len(m)
    print(f"{size} {total}")
main()
