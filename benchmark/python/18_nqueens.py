def solve(cols, row, n):
    if row == n:
        return 1
    count = 0
    for c in range(n):
        ok = True
        r = 0
        while ok and r < row:
            d = cols[r] - c
            if d == 0 or d == row - r or d == r - row:
                ok = False
            r += 1
        if ok:
            cols[row] = c
            count += solve(cols, row + 1, n)
    return count

def main():
    n = 12
    cols = [0] * n
    total = 0
    for _ in range(2):
        total += solve(cols, 0, n)
    print(total)
main()
