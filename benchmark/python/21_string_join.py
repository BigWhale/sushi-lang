def main():
    parts = []
    for i in range(50000):
        parts.append(f"{i},")
    total = 0
    for _ in range(1000):
        s = "".join(parts)
        total += len(s)
    print(total)
main()
