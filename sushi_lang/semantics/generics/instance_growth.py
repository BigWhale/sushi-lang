"""A chain of copies whose type arguments grow without end (CE0151).

ONE rule for a generic function copy, a call-site extension copy (an `extend T[]`
method, a method with a method-level type parameter, a late static) and the copy of one
method of a perk template (#1524). Each copy has a key,
and the key of the copy whose body named it is its parent (`Monomorphizer.parents`). A
chain that has no end makes a new copy at each step. The templates are finite, so one
template comes back in the chain again and again, and its type arguments get larger
each time, because a type of one size has finitely many forms. The rule counts the
earlier copies of the same template in the chain that are smaller than the new one. At
`MAX_GROWTH` of them, the chain grows without end.

A finite chain makes no such count: a chain of different templates names each template
one time, a copy that calls itself with the same type arguments is the same key, and a
written type argument (`wrap(nom Box(5))`) grows one time and stops.

The copies are cut and checked in the grow-first order (`GrowFirst`, #1527): a copy whose
chain already grew is followed first, to its end, so the first refusal comes after about
`MAX_GROWTH` copies and not after every copy of `MAX_GROWTH - 1` levels.
"""
from __future__ import annotations

from collections import Counter, deque
from typing import Any, Callable, Generic, Iterable, Iterator, List, Optional, Protocol, TypeVar

from sushi_lang.semantics.type_walk import walk_named_types
from sushi_lang.semantics.typesys import Type

class Lookup(Protocol):
    """What the rule reads of a parent map, a site map and a record map: `get` and an
    index. A dict is one."""

    def get(self, key: Any, default: Any = None) -> Any: ...

    def __getitem__(self, key: Any) -> Any: ...


# How many earlier and smaller copies of one template a chain may hold before it is
# judged to grow without end.
MAX_GROWTH = 8


def type_arguments_size(type_args: Iterable[Type]) -> int:
    """How many types the type arguments hold, each one included.

    A type that holds another type is larger than it: `Box@(Box@(i32))` holds three
    types and `Box@(i32)` holds two. A container keeps its element in its type
    arguments, so the walk reads them too.
    """
    size = 0
    for arg in type_args:
        size += len(list(walk_named_types(arg, struct_type_args=True)))
    return size


def chain_records(key: object, parents: Lookup,
                  records: Lookup) -> Iterator[tuple[object, tuple]]:
    """Each copy of the chain that ends at `key` that the rule judged, `key` first, as
    (key, record). A parent with no record (an extension copy of a written type) is
    passed over."""
    seen: set = set()
    current: object = key
    while current is not None and current not in seen:
        seen.add(current)
        record = records.get(current)
        if record is not None:
            yield current, record
        current = parents.get(current)


def cycle_copies(key: object, parents: Lookup,
                 records: Lookup) -> list:
    """The copies of one turn of the cycle of the chain that ends at `key`: from `key` up
    to the nearest earlier copy of its template, that copy not included.

    Each copy of the turn has the site of one growing call of the cycle. A turn of one copy
    is a template that calls itself: a second call of that template that grows is another
    fault, also when a chain mixes the two calls (#1518). When no earlier copy of the
    template of `key` is in the chain (a forced refusal counts none), the cycle is each copy
    whose template comes back in the chain, and `key`. A template that the chain names one
    time only (the generic function that started the chain, say) is not in the cycle: a
    later chain that grows through it is another fault.
    """
    chain = list(chain_records(key, parents, records))
    if not chain:
        return []
    first = chain[0][1][0]
    for position, (_copy, record) in enumerate(chain[1:], start=1):
        if record[0] == first:
            return [copy for copy, _record in chain[:position]]
    counts = Counter(record[0] for _copy, record in chain)
    return [copy for copy, record in chain if counts[record[0]] > 1 or record[0] == first]


def growth_depth(key: object, template: object, size: int, parents: Lookup,
                 records: Lookup, limit: Optional[int] = None) -> int:
    """How many earlier copies of `template` that are smaller than `size` the chain that
    ends at `key` holds, up to `limit`.

    `records` holds the template and the size of each key that was judged.
    """
    smaller = 0
    for copy, record in chain_records(key, parents, records):
        if copy != key and record[0] == template and record[1] < size:
            smaller += 1
            if limit is not None and smaller >= limit:
                break
    return smaller


def grows_without_end(key: object, template: object, size: int,
                      parents: Lookup, records: Lookup) -> bool:
    """Does the chain that ends at `key` hold `MAX_GROWTH` smaller copies of `template`?"""
    return growth_depth(key, template, size, parents, records, MAX_GROWTH) >= MAX_GROWTH


Item = TypeVar("Item")


class GrowFirst(Generic[Item]):
    """The order in which the copies are cut and checked: a copy whose chain grew is
    followed first (#1527).

    A copy with a growth depth of 0 (`growth_depth`) waits in a round, in the order of its
    request, as before. A copy whose chain already holds a smaller copy of its template
    goes on a stack: the last one added is taken first, and the copies that one body
    asks for are taken in the order of the calls. So a chain that grows reaches the
    refusal of the rule after about `MAX_GROWTH` copies, and each copy that does not grow
    keeps its order. `depth` gives the growth depth of an item when it is added.
    """

    def __init__(self, depth: Callable[[Item], int]) -> None:
        self._depth = depth
        self._round: deque = deque()
        self._growing: List[Item] = []

    def add(self, items: Iterable[Item]) -> None:
        """Add the copies that one step asked for, in the order of the requests."""
        growing = []
        for item in items:
            (growing if self._depth(item) else self._round).append(item)
        self._growing.extend(reversed(growing))

    def has_growing(self) -> bool:
        return bool(self._growing)

    def __bool__(self) -> bool:
        return bool(self._growing or self._round)

    def pop(self) -> Item:
        """The next copy: the top of the stack, else the first copy of the round."""
        return self._growing.pop() if self._growing else self._round.popleft()

    def take_round(self) -> List[Item]:
        """Every copy of the round, when no growing copy waits."""
        items, self._round = list(self._round), deque()
        return items
