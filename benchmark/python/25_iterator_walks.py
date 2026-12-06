def walk_direct(xs):
    total = 0
    for i in range(len(xs)):
        y = xs[i] * 3 + 1
        if y % 5 != 0:
            total += y
    return total

def walk_value(xs):
    total = 0
    it = iter(xs)
    for x in it:
        y = x * 3 + 1
        if y % 5 != 0:
            total += y
    return total

def walk_adapters(xs):
    total = 0
    for y in filter(lambda y: y % 5 != 0, map(lambda x: x * 3 + 1, xs)):
        total += y
    return total

def main():
    xs = []
    for i in range(10000000):
        xs.append((i * 7919) % 1000003)
    direct = walk_direct(xs)
    value = walk_value(xs)
    adapters = walk_adapters(xs)
    if direct != value or direct != adapters:
        print("mismatch", direct, value, adapters)
        raise SystemExit(1)
    print(direct)
main()
