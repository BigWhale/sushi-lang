"""The plain inline parts that a view holds a copy of. A view local of a struct, an enum or a
fixed array is a shallow copy of its place, with a name or not, so a later write of a plain part of
the place is not seen through it. A view local by address (`SlirLocal.by_address`) is no copy. A view that is a descriptor (a slice, a `T[]`, a string) reads the storage of its
owner. The rules are in docs/design/ir.md 8.6."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable, Iterator, Optional

from sushi_lang.semantics.borrowed_return import (
    answered_item, ok_payload, points_into, viewed_item)
from sushi_lang.semantics.slir import places as p
from sushi_lang.semantics.slir import rvalues as r
from sushi_lang.semantics.slir import statements as st
from sushi_lang.semantics.slir.function import SlirFunction
from sushi_lang.semantics.slir.ids import LocalId
from sushi_lang.semantics.slir.liveness import places_read
from sushi_lang.semantics.type_walk import walk_named_types
from sushi_lang.semantics.typesys import (
    ArrayType, EnumType, IteratorType, ReferenceType, StructType, Type, deref_type)

TypeOf = Callable[[p.Place], Optional[Type]]


@dataclass(frozen=True, slots=True)
class Copies:
    """The views of one function that hold a copy (`holders`). `parts` holds the places that the
    function reads in each holder with no name: a name is a view of its whole place, and a
    temporary is a view of what the function reads in it. `read_from` holds the places that
    each write of a view local, of an address local or of an iterator reads, and None for a value
    that is no read of a place (an answer of a call). An answer can also point into each argument
    that the call takes by address. `complete` holds the temporaries that are a complete copy: a
    value that owns nothing and holds no reference. The read of the place was over when the
    temporary was written, so a function that writes the place by its name later does not make
    the value old (#1725)."""
    holders: frozenset[LocalId]
    complete: frozenset[LocalId]
    addresses: frozenset[LocalId]
    read_from: dict[LocalId, tuple[Optional[p.Place], ...]]
    type_of: TypeOf
    by_address: frozenset[LocalId]
    parts: dict[LocalId, dict[p.Place, None]]

    @staticmethod
    def of(function: SlirFunction, addresses: frozenset[LocalId],
           owns: Optional[Callable[[p.Place], bool]], type_of: TypeOf) -> Copies:
        by_address = frozenset(local.id for local in function.locals if local.by_address)
        views = frozenset(local.id for local in function.locals
                          if local.view and local.id not in addresses)
        holders = frozenset(
            view for view in views - by_address
            if isinstance(_held(type_of(p.Local(view))), (StructType, EnumType, ArrayType)))
        complete = frozenset(
            view for view in views - by_address
            if function.locals[view.index].name is None
            and owns is not None and not owns(p.Local(view))
            and not any(isinstance(held, ReferenceType) for held in walk_named_types(
                type_of(p.Local(view)), inline_only=True)))
        read_from: dict[LocalId, tuple[Optional[p.Place], ...]] = {
            local: () for local in (*views, *addresses, *(
                each.id for each in function.locals if isinstance(each.ty, IteratorType)))}
        parts: dict[LocalId, dict[p.Place, None]] = {
            view: {} for view in holders if function.locals[view.index].name is None}
        for block in function.blocks:
            for place in (each for node in (*block.statements, block.terminator)
                          for each in places_read(node)):
                root = p.root_of(place)
                if isinstance(root, p.Local) and root.id in parts:
                    parts[root.id][place] = None
            for stmt in block.statements:
                written = (stmt.place if isinstance(stmt, st.Assign)
                           else stmt.dest if isinstance(stmt, st.Call) else None)
                if (isinstance(stmt, (st.Assign, st.Call)) and isinstance(written, p.Local)
                        and written.id in read_from):
                    read_from[written.id] = (*read_from[written.id], *_sources(stmt))
        return Copies(holders, complete, addresses, read_from, type_of, by_address, parts)

    def read_by(self, view: LocalId, reached: Iterable[p.Place]) -> list[p.Place]:
        """The places in a holder that `view` reads: itself, and each place in a holder that it
        can point into (a slice, a walk, a reference, the answer of a call). The `Result` of an
        answer with an error channel is on the way to what its payload points into. `reached` are
        the places behind its loans: they answer for a value that is no read of a place."""
        found: list[p.Place] = []
        seen: set[LocalId] = set()
        work = [view]
        while work:
            local = work.pop()
            if local in seen:
                continue
            seen.add(local)
            if local in self.holders:
                found += self.parts.get(local, (p.Local(local),))
            for source in self.read_from.get(local, ()):
                root = None if source is None else p.root_of(source)
                if source is None:
                    found += [place for place in reached if self._may_point_into(view, place)]
                elif not isinstance(root, p.Local) or root.id not in self.read_from:
                    continue
                elif root.id not in self.holders or viewed_item(self.type_of(root)) is not None:
                    work.append(root.id)
                elif self._may_point_into(local, source):
                    found.append(source)
        return list(dict.fromkeys(found))

    def same_type(self, one: p.Place, other: p.Place) -> bool:
        return _held(self.type_of(one)) == _held(self.type_of(other))

    def _may_point_into(self, view: LocalId, place: p.Place) -> bool:
        """Whether the value of `view` can hold an address in a fixed array of `place`, a place in
        a holder. A string holds an address in the heap."""
        root = p.root_of(place)
        if not (isinstance(root, p.Local) and root.id in self.holders
                and self._is_inline(place, root)):
            return False
        item = answered_item(self.type_of(p.Local(view)), view in self.by_address)
        return view in self.addresses or points_into(item, self.type_of(place))

    def holds(self, read: p.Place, changed: p.Place,
              same_storage: Callable[[p.Place, p.Place], bool]) -> bool:
        """Whether `read`, a place in a holder, is a copy that a write of `changed` makes old."""
        return any(self._is_inline(changed, whole) and same_storage(part, changed)
                   for whole, part in self._copied_from(
                       p.root_of(read), read, changed, same_storage))

    def _copied_from(self, copy: p.Place, read: p.Place, changed: p.Place,
                     same_storage: Callable[[p.Place, p.Place], bool],
                     walked: frozenset[p.Place] = frozenset()
                     ) -> Iterator[tuple[p.Place, p.Place]]:
        """Each place around `changed` that the value of `copy` can be a copy of, with the place
        in it that `read`, a part of `copy`, is a copy of. They follow from the places that the
        holder of `copy` was read from, through each view on the way (`walked`), or, when one of
        them is not known, from the types."""
        holder = p.root_of(copy)
        assert isinstance(holder, p.Local)
        sources = self.read_from[holder.id]
        walked |= {holder}
        known = [place for place in sources
                 if place is not None and p.root_of(place) not in walked]
        if not sources or len(known) != len(sources):
            yield from self._copied_by_type(holder, copy, read, changed)
            return
        for place in known:
            if self._is_an_owner(p.root_of(place)):
                yield from ((p.rebased(copy, holder, base), p.rebased(read, holder, base))
                            for base in p.with_bases(changed)[1:]
                            if len(p.with_bases(base)) == len(p.with_bases(place))
                            and same_storage(base, place))
            else:
                yield from self._copied_from(
                    p.rebased(copy, holder, place), p.rebased(read, holder, place),
                    changed, same_storage, walked)

    def _copied_by_type(self, holder: p.Place, copy: p.Place, read: p.Place,
                        changed: p.Place) -> Iterator[tuple[p.Place, p.Place]]:
        """`_copied_from` for a holder with a source that is not known. What an answer views is
        the holder itself or its payload (`ok_payload`), and a place around `changed` stands for
        the one that has its type, or for a part that it holds inline."""
        whole = self.type_of(holder)
        viewed = (_held(whole), _held(ok_payload(_held(whole))))
        answers = [(step, _held(self.type_of(step))) for step in p.with_bases(read)
                   if self._is_inline(step, holder)
                   and _held(self.type_of(step)) in viewed]
        held = list(_inline_types(self.type_of(read))) if (
            read in (step for step, _ in answers)) else []
        for base in p.with_bases(changed)[1:]:
            ty = _held(self.type_of(base))
            if ty in held or ty is None and not isinstance(base, p.Downcast):
                yield base, base
                continue
            for step, step_type in answers:
                if ty is not None and step_type == ty:
                    yield (p.rebased(copy, step, base) if p.within(step, copy) else base,
                           p.rebased(read, step, base))

    def _is_an_owner(self, root: p.Place) -> bool:
        return not isinstance(root, p.Local) or root.id not in self.read_from

    def _is_inline(self, place: p.Place, whole: p.Place) -> bool:
        """Whether `place` is in the storage of `whole` itself, and behind no descriptor."""
        steps = p.with_bases(place)[:-len(p.with_bases(whole))]
        return all(
            isinstance(_held(self.type_of(step.base)), (ArrayType, type(None)))
            if isinstance(step, p.Index)
            else isinstance(step, (p.Field, p.Downcast)) and not isinstance(step, p.Capture)
            for step in steps)


def _sources(stmt: st.Assign | st.Call) -> tuple[Optional[p.Place], ...]:
    """The places that the value of `stmt` reads. A lent iterator reads each of its parts."""
    if isinstance(stmt, st.Call):
        return (None, *(operand.place for operand, convention in stmt.args
                        if convention.by_address and isinstance(operand, p.Copy)))
    value = stmt.rvalue
    if isinstance(value, (r.Ref, r.Slice)):
        return (value.place,)
    operands = ((value.operand,) if isinstance(value, r.Use)
                else value.parts if isinstance(value, r.Aggregate)
                and isinstance(value.kind, r.AggIterator) else ())
    return tuple(each.place for each in operands
                 if isinstance(each, (p.Copy, p.Move))) or (None,)


def _held(ty: Optional[Type]) -> Optional[Type]:
    return None if ty is None else deref_type(ty)


def _inline_types(ty: Optional[Type]) -> Iterator[Type]:
    """The struct, enum and fixed array types that a value of `ty` holds inline, with `ty`."""
    held = _held(ty)
    parts: Iterable[Optional[Type]] = ()
    if isinstance(held, StructType):
        parts = [part for _, part in held.fields]
    elif isinstance(held, EnumType):
        parts = [part for variant in held.variants for part in variant.associated_types]
    elif isinstance(held, ArrayType):
        parts = (held.base_type,)
    else:
        return
    yield held
    for part in parts:
        yield from _inline_types(part)
