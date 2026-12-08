def main():
    n = 500000
    size = 0
    total = 0
    for _ in range(30):
        m = {}
        for i in range(n):
            m[i * 7] = i
        for i in range(n * 2):
            v = m.get(i * 7)
            if v is not None:
                total += v
        size += len(m)
    print(f"{size} {total}")
main()
