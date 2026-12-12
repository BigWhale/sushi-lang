"""A chain of copies whose type arguments grow without end (CE0151).

ONE rule for a generic function copy and for a call-site extension copy (an `extend T[]`
method, a method with a method-level type parameter, a late static). Each copy has a key,
and the key of the copy whose body named it is its parent (`Monomorphizer.parents`). A
chain that has no end makes a new copy at each step. The templates are finite, so one
template comes back in the chain again and again, and its type arguments get larger
each time, because a type of one size has finitely many forms. The rule counts the
earlier copies of the same template in the chain that are smaller than the new one. At
`MAX_GROWTH` of them, the chain grows without end.

A finite chain makes no such count: a chain of different templates names each template
one time, a copy that calls itself with the same type arguments is the same key, and a
written type argument (`wrap(nom Box(5))`) grows one time and stops.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Any, Iterable, Iterator, Protocol

from sushi_lang.semantics.type_walk import spelled_parts, walk_named_types
from sushi_lang.semantics.typesys import Type

class Lookup(Protocol):
    """What the rule reads of a parent map, a site map and a record map: `get` and an
    index. A dict is one; a `GrowthView` gives lookups that answer with a function."""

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


# How many types the type arguments of a perk copy may spell, each repeat counted. A copy
# holds every method of its template, so the chain of one method cannot see each growth
# (#1518), and a type argument that doubles makes each copy twice as long as the one
# before it. A copy above this bound is refused (`PerkCopies`). So the copies of a
# program are finite, and each copy is short. The largest perk copy of a valid program in
# the test corpus spells 9 types; a perk chain that `MAX_GROWTH` refuses there spells at
# most 19.
MAX_SPELLED_TYPES = 32


def spelled_size(type_args: Iterable[Type], limit: int = MAX_SPELLED_TYPES) -> int:
    """How many types the type arguments spell, each repeat counted: the length of the
    type arguments as they are written. `(Box@(i32), Box@(i32))` spells four types. The
    count stops above `limit`, so a type that doubles at each level costs no more than
    its distinct parts."""
    counts: dict[int, int] = {}

    def count(ty: Type) -> int:
        known = counts.get(id(ty))
        if known is None:
            known = 1
            for part in spelled_parts(ty):
                known += count(part)
                if known > limit:
                    break
            known = min(known, limit + 1)
            counts[id(ty)] = known
        return known

    total = 0
    for arg in type_args:
        total += count(arg)
        if total > limit:
            return limit + 1
    return total


def spells_too_much(type_args: Iterable[Type]) -> bool:
    """Do the type arguments of a perk copy spell more than `MAX_SPELLED_TYPES` types?"""
    return spelled_size(type_args) > MAX_SPELLED_TYPES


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


def grows_without_end(key: object, template: object, size: int,
                      parents: Lookup,
                      records: Lookup, limit: int = MAX_GROWTH) -> bool:
    """Does the chain that ends at `key` hold `limit` smaller copies of `template`?

    `records` holds the template and the size of each key that was judged.
    """
    smaller = 0
    for copy, record in chain_records(key, parents, records):
        if copy != key and record[0] == template and record[1] < size:
            smaller += 1
            if smaller >= limit:
                return True
    return False


@dataclass(frozen=True)
class GrowthView:
    """The chain that the rule judges in place of the chain of a copy key: `node` is the
    link that ends it, and `parent_of`, `site_of` and `record_of` answer for each link as
    `Monomorphizer.parents`, `sites` and `instance_records` answer for a key. A perk copy
    holds every method, so its chain is read for each method (`PerkCopies`). `limit` is
    the count of smaller links that makes the chain grow without end. `note_key` is a key
    whose chain gives the note of CE0151 when the chain of `node` starts at no written
    call."""
    node: object
    parent_of: Lookup
    site_of: Lookup
    record_of: Lookup
    limit: int = MAX_GROWTH
    note_key: object = None
