def main():
    l = []
    total = 0
    for _ in range(30):
        for i in range(3000000):
            l.append(i % 1000)
        while l:
            total += l.pop()
    print(total)
main()
