import sys

CALLS = 2000000
SPACE = b" \t\n\v\f\r"


def build(unit, word):
    text = unit * 20 + " Fox "
    parts = [text[:40], text[-40:], word, text[:7]]
    return {"text": text, "bytes": text.encode(), "padded": ("  \t" + text + " \n").encode(),
            "word": word, "wbytes": word.encode(), "parts": parts}


def pad(text, left):
    missing = 200 - len(text)
    if missing <= 0:
        return text
    return "*" * missing + text if left else text + "*" * missing


def run(name, x, n):
    text, b, padded, word, wb = x["text"], x["bytes"], x["padded"], x["word"], x["wbytes"]
    total = 0
    for _ in range(n):
        if name == "upper":
            total += len(b.upper())
        elif name == "lower":
            total += len(b.lower())
        elif name == "cap":
            total += len((text[:1].upper() + text[1:]).encode())
        elif name == "to_bytes":
            total += len(bytes(b))
        elif name == "reverse":
            total += len(text[::-1].encode())
        elif name == "starts_with":
            total += b.startswith(wb)
        elif name == "ends_with":
            total += b.endswith(b" Fox ")
        elif name == "to_i32" or name == "to_i64":
            total += int("-12345.5"[:6])
        elif name == "to_f64":
            total += int(float("-12345.5"))
        elif name == "repeat":
            total += len((word * 30).encode())
        elif name == "pad_left":
            total += len(pad(text, True).encode())
        elif name == "pad_right":
            total += len(pad(text, False).encode())
        elif name == "sleft":
            total += len(text[:100].encode())
        elif name == "sright":
            total += len(text[-100:].encode())
        elif name == "join":
            total += len(", ".join(x["parts"]).encode())
        elif name == "trim":
            total += len(padded.strip(SPACE))
        elif name == "tleft":
            total += len(padded.lstrip(SPACE))
        elif name == "tright":
            total += len(padded.rstrip(SPACE))
        elif name == "contains":
            total += b" Fox " in b
        elif name == "find":
            total += text.find(" Fox ")
        elif name == "find_last":
            total += text.rfind(word)
        elif name == "count":
            total += b.count(wb)
        elif name == "replace":
            total += len(b.replace(wb, b"cat"))
    return total


def main():
    names = ["upper", "lower", "cap", "to_bytes", "reverse", "starts_with", "ends_with", "to_i32", "to_i64", "to_f64", "repeat", "pad_left", "pad_right", "sleft", "sright", "join", "trim", "tleft", "tright", "contains", "find", "find_last", "count", "replace"]
    ascii = build("lazy dog", "lazy")
    other = build("lažy dóg", "lažy")
    for name in names:
        if len(sys.argv) > 1 and sys.argv[1] != name:
            continue
        only = sys.argv[2] if len(sys.argv) > 2 else ""
        if only == "ascii":
            print(name, run(name, ascii, CALLS))
        elif only == "other":
            print(name, run(name, other, CALLS))
        else:
            print(name, run(name, ascii, CALLS), run(name, other, CALLS))


main()
