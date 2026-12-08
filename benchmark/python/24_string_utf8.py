def main():
    unit = "jméno=Příliš žluťoučký kůň,město=東京都 渋谷区,jídlo=🍣🍱🍙 sushi,nápoj=čaj 緑茶 🍵,"
    text = unit * 560 + "konec=🏁 ďábelské ódy"
    padded = "  \t" + text + " \n"
    n = len(text)
    total = 0

    for _ in range(5000):
        total += len(text)

    for _ in range(2):
        r = text[::-1]
        total += len(r.encode())

    for i in range(3000):
        a = n // 2 - 100 + i % 50
        mid = text[a:a + 200]
        total += len(mid.encode())

    for i in range(n):
        o = ord(text[i])
        total += 1 if o < 0x80 else 2 if o < 0x800 else 3 if o < 0x10000 else 4

    for _ in range(3000):
        total += text.find("konec=")

    for _ in range(1000):
        parts = text.split(",")
        total += len(parts)

    for _ in range(10000):
        t = padded.strip()
        total += len(t.encode())

    for _ in range(2000):
        up = text.upper()
        total += len(up.encode())

    for _ in range(2):
        rest = text
        while len(rest) > 0:
            eq = rest.find("=")
            if eq < 0:
                break
            total += eq
            rest = rest[eq + 1:]
            comma = rest.find(",")
            if comma < 0:
                comma = len(rest)
            total += comma
            if comma == len(rest):
                break
            rest = rest[comma + 1:]

    print(f"{n} {total}")
main()
