import msgpack


def make_doc(n):
    items = []
    for i in range(n):
        items.append({
            "id": i,
            "name": f"item-{i}",
            "price": i * 0.25,
            "active": i % 3 == 0,
            "tags": [f"t{i % 7}", f"t{i % 11}"],
            "dims": {"w": i % 100, "h": i % 37},
        })
    return {"title": "Mostly Harmless", "version": 42, "items": items}


def checksum(doc):
    s = doc["version"]
    for t in doc["items"]:
        s += t["id"] + len(t["name"]) + int(t["price"] * 4.0)
        if t["active"]:
            s += 1
        s += len(t["tags"])
        d = t["dims"]
        s += d["w"] + d["h"]
    return s


def main():
    doc = make_doc(2000)
    total = 0
    for _ in range(100):
        data = msgpack.packb(doc, use_bin_type=True)
        total += len(data)
        total += checksum(msgpack.unpackb(data, raw=False))
    print(total)


main()
