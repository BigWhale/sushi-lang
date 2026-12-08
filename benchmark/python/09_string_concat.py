def main():
    total = 0
    for _ in range(500):
        s = ""
        for i in range(5000):
            s = s + f"{i},"
        total += len(s)
    print(total)
main()
