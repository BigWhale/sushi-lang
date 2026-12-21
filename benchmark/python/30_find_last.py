import sys


def build(head, unit, count):
    return ["ab" * i + head + unit * count for i in range(4)]


def run(texts, needle, calls):
    total = 0
    for i in range(calls):
        total += texts[i % 4].rfind(needle)
    return total


def main():
    ascii = build("a lazy Fox ", "lazy dog ", 7110)
    other = build("ä lažy Föx ", "lažy dóg ", 5818)
    short_ascii = build("a lazy Fox ", "lazy dog ", 3)
    short_other = build("ä lažy Föx ", "lažy dóg ", 3)
    rows = [
        ("scan_ascii", ascii, "Fox", 50000),
        ("scan_other", other, "Föx", 50000),
        ("many_ascii", ascii, "lazy Fox", 5000),
        ("many_other", other, "lažy Föx", 5000),
        ("short_ascii", short_ascii, "Fox", 5000000),
        ("short_other", short_other, "Föx", 5000000),
    ]
    for name, texts, needle, calls in rows:
        if len(sys.argv) > 1 and sys.argv[1] != name:
            continue
        print(name, run(texts, needle, calls))


main()
