def main():
    n = 5000000
    count = 0
    for _ in range(12):
        comp = [False] * n
        i = 2
        while i < n:
            if not comp[i]:
                count += 1
                if i <= n // i:
                    j = i * i
                    while j < n:
                        comp[j] = True
                        j += i
            i += 1
    print(count)
main()
