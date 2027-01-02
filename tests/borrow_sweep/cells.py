"""A cell of the product, the rules that skip a cell, and the enumeration."""
from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass

from .axes import (
    AXES,
    ELEMENTS,
    ITERATORS,
    PRODUCERS,
    SEQUENCE,
    STORAGES,
    TABLE,
    TEXT,
    VIEW_CHANGES,
    WALKS,
)

AXIS_NAMES = tuple(AXES)


@dataclass(frozen=True)
class Cell:
    storage: str
    producer: str
    binding: str
    iterator: str
    element: str
    change: str
    position: str

    @property
    def name(self) -> str:
        return ".".join(getattr(self, axis) for axis in AXIS_NAMES)

    @property
    def walks(self) -> bool:
        return self.binding in WALKS


@dataclass(frozen=True)
class Rule:
    """A combination that has no meaning in the language, or that another cell states."""
    reason: str
    axes: tuple[str, ...]
    skips: Callable[..., bool]
    thins: bool = False                        # True: another cell states it, `--full` keeps it


def _shape(storage: str) -> str:
    return STORAGES[storage].shape


def _view_is_fixed(storage: str, producer: str) -> bool:
    return STORAGES[storage].view == "$E[4]" and not PRODUCERS[producer].sliced


# A second one of these changes is a fault with no view.
ONE_TIME = ("move", "destroy")

_ADAPTERS = ("filter", "enumerate")
_MAIN_PRODUCERS = ("place", "slice", "peek_return")
_OTHER_HOMES = ("parameter", "unit_variable")


def _thinned(reason: str, axes: tuple[str, ...], skips: Callable[..., bool]) -> Rule:
    """A cell that another cell states. The product leaves it out, and `--full` keeps it."""
    return Rule(reason, axes, skips, thins=True)


RULES: tuple[Rule, ...] = (
    # -- combinations that the language does not have
    Rule("a let of a whole local moves it and gives no view", ("storage", "producer", "binding"),
         lambda s, p, b: p == "place" and STORAGES[s].place == "$r"
         and b not in ("walked_place", "argument")),
    Rule("a HashMap has no slice", ("storage", "producer"),
         lambda s, p: _shape(s) == TABLE and PRODUCERS[p].sliced),
    Rule("`get` of a map fails through a channel, which a peek return does not have",
         ("storage", "producer"), lambda s, p: s == "map_value" and PRODUCERS[p].call != ""),
    Rule("only a string has chars, and it has no other element", ("storage", "element"),
         lambda s, e: (_shape(s) == TEXT) != (e == "char")),
    Rule("a walk has an iterator, and no other binding has one", ("binding", "iterator"),
         lambda b, i: (b in WALKS) != (i != "none")),
    Rule("the iterator does not exist on this storage", ("storage", "iterator"),
         lambda s, i: i != "none" and ITERATORS[i].shape != _shape(s)),
    Rule("an element, a wrapper and a field of a view are of a sequence", ("storage", "binding"),
         lambda s, b: b in ("element", "wrapper", "view_field") and _shape(s) != SEQUENCE),
    Rule("a get or an index of a plain element is a copy, not a view", ("binding", "element"),
         lambda b, e: b in ("element", "wrapper") and ELEMENTS[e].plain),
    Rule("only a struct has a field to view", ("storage", "binding"),
         lambda s, b: b == "view_field" and STORAGES[s].type != "Holder"),
    Rule("the view of the struct is the one peek return of this binding", ("producer", "binding"),
         lambda p, b: b == "view_field" and PRODUCERS[p].call != ""),
    Rule("a lambda cannot take an owning struct (CE2094)", ("iterator", "element"),
         lambda i, e: i == "filter" and e == "struct"),
    Rule("the storage does not permit the change", ("storage", "change"),
         lambda s, c: c not in ("none", *VIEW_CHANGES) and c not in STORAGES[s].changes),
    Rule("a move of a plain value is a copy", ("storage", "element", "change"),
         lambda s, e, c: s == "fixed" and ELEMENTS[e].plain and c == "move"),
    Rule("there is no view local to rebind", ("binding", "change"),
         lambda b, c: b in ("walked_place", "argument") and c in VIEW_CHANGES),
    Rule("an exit is an exit of a walk", ("binding", "position"),
         lambda b, p: p == "exit" and b not in WALKS),
    Rule("an argument is read one time, by its call", ("binding", "position"),
         lambda b, p: b == "argument" and p not in ("before", "after")),
    Rule("a second move or destroy in a loop is a fault with no view",
         ("binding", "change", "position"),
         lambda b, c, p: c in ONE_TIME and (p == "loop" or (b in WALKS and p == "arm"))),
    Rule("a slice of the view has another type than the view", ("storage", "producer", "change"),
         lambda s, p, c: c == "reslice_view"
         and (_view_is_fixed(s, p) or _shape(s) == TABLE)),
    Rule("a peek return needs a parameter that owns (CE2438)", ("storage", "producer", "element"),
         lambda s, p, e: s == "fixed" and PRODUCERS[p].call != "" and ELEMENTS[e].plain),
    Rule("a let or an argument of a plain fixed array is a copy, not a view",
         ("storage", "producer", "binding", "element"),
         lambda s, p, b, e: _view_is_fixed(s, p) and ELEMENTS[e].plain
         and b not in ("walked_place", "view_field")),
    Rule("a rebind takes a slice or the answer of a call, not a place (S9)",
         ("producer", "binding"), lambda p, b: p == "place" and b == "rebind"),
    Rule("an element, a wrapper and a view of a struct are not rebindable (S9)",
         ("binding", "change"),
         lambda b, c: b in ("element", "wrapper", "view_field") and c in VIEW_CHANGES),
    Rule("the owner has no second view of this type", ("storage", "producer", "binding", "change"),
         lambda s, p, b, c: (b == "rebind" or c == "rebind_view")
         and _view_is_fixed(s, p) and not STORAGES[s].second_place),
    # -- cells that another cell states
    Rule("no change has no position", ("change", "position"),
         lambda c, p: c == "none" and p != "before"),
    Rule("an iterator in a let and a peek item: the plain iterator states them",
         ("binding", "iterator"),
         lambda b, i: (b == "peek_item" and i not in ("iter", "values"))
         or (b == "iterator_let" and i != "iter")),
    _thinned("three producers state the forms that read an element or an item",
             ("producer", "binding"),
             lambda p, b: p not in _MAIN_PRODUCERS
             and b in ("element", "wrapper", "peek_item", "iterator_let")),
    _thinned("a parameter and a unit variable are arrays: three producers", ("storage", "producer"),
             lambda s, p: s in _OTHER_HOMES and p not in _MAIN_PRODUCERS),
    _thinned("a parameter and a unit variable are arrays: four bindings", ("storage", "binding"),
             lambda s, b: s in _OTHER_HOMES
             and b not in ("let", "argument", "walked_view", "walked_place")),
    _thinned("an adapter reads its source as the plain iterator does", ("producer", "iterator"),
             lambda p, i: i in _ADAPTERS and p not in ("slice", "peek_return")),
    _thinned("an adapter: a storage of each kind", ("storage", "iterator"),
             lambda s, i: i in _ADAPTERS and s not in ("array", "inline_field", "own_inline")),
    _thinned("an adapter: fewer changes", ("iterator", "change"),
             lambda i, c: i in _ADAPTERS and c not in ("none", *VIEW_CHANGES, "write")),
    _thinned("an adapter: fewer positions", ("iterator", "position"),
             lambda i, at: i in _ADAPTERS and at not in ("before", "loop")),
    _thinned("a struct is an owning element, as a string is: three bindings",
             ("binding", "element"),
             lambda b, e: e == "struct" and b not in ("let", "walked_view", "walked_place")),
    _thinned("a struct is an owning element, as a string is: two producers", ("producer", "element"),
             lambda p, e: e == "struct" and p not in ("slice", "peek_return")),
    _thinned("a struct is an owning element, as a string is: fewer changes", ("element", "change"),
             lambda e, c: e == "struct" and c not in ("none", "rebind_view", "write")),
    _thinned("a struct is an owning element, as a string is: two positions",
             ("element", "position"), lambda e, at: e == "struct" and at not in ("before", "loop")),
    _thinned("a slice of the view itself: two producers", ("producer", "change"),
             lambda p, c: c == "reslice_view" and p not in ("slice", "peek_return_of_slice")),
    _thinned("a slice of the view itself: two positions", ("change", "position"),
             lambda c, at: c == "reslice_view" and at not in ("before", "loop")),
    _thinned("a freed buffer of plain elements is a freed buffer of strings",
             ("storage", "element", "change"),
             lambda s, e, c: ELEMENTS[e].plain and c in ("push", "move", "destroy")
             and STORAGES[s].view != "$E[4]"),
    _thinned("the read after a join is the same for each binding and each producer",
             ("producer", "binding", "position"),
             lambda p, b, at: at == "arm"
             and (p not in ("slice", "peek_return") or b not in ("let", "walked_view"))),
    _thinned("these bindings are read in a loop as a let is", ("binding", "position"),
             lambda b, at: b in ("rebind", "element", "wrapper") and at == "loop"),
    _thinned("the change after the last read is the same for each producer",
             ("producer", "position"),
             lambda p, at: at in ("after", "exit") and p not in ("slice", "peek_return")),
    _thinned("a change after the loop: the change at an exit of the loop states more",
             ("binding", "position"), lambda b, at: b in WALKS and at == "after"),
)

_RULES_BY_LAST_AXIS: tuple[tuple[Rule, ...], ...] = tuple(
    tuple(rule for rule in RULES if max(map(AXIS_NAMES.index, rule.axes)) == index)
    for index in range(len(AXIS_NAMES)))


def skip_reason(cell: Cell) -> str | None:
    """Why the cell is in no product, or None. A cell that `--full` adds has no reason."""
    for rule in RULES:
        if not rule.thins and rule.skips(*(getattr(cell, axis) for axis in rule.axes)):
            return rule.reason
    return None


def cells(only: dict[str, tuple[str, ...]] | None = None, *, full: bool = False) -> Iterator[Cell]:
    """The cells in the order of the axes. `only` keeps the named values of an axis, and
    `full` keeps the cells that the product leaves to another cell."""
    wanted = only or {}

    def extend(chosen: dict[str, str]) -> Iterator[Cell]:
        index = len(chosen)
        if index == len(AXIS_NAMES):
            yield Cell(**chosen)
            return
        axis = AXIS_NAMES[index]
        for value in AXES[axis]:
            if axis in wanted and value not in wanted[axis]:
                continue
            longer = {**chosen, axis: value}
            if not any(rule.skips(*(longer[name] for name in rule.axes))
                       for rule in _RULES_BY_LAST_AXIS[index] if not (full and rule.thins)):
                yield from extend(longer)

    yield from extend({})


def cell_named(name: str) -> Cell:
    """The cell of a name. A ValueError names the fault of a wrong name."""
    values = name.split(".")
    if len(values) != len(AXIS_NAMES):
        raise ValueError(f"a cell name has {len(AXIS_NAMES)} parts ({'.'.join(AXIS_NAMES)})")
    for axis, value in zip(AXIS_NAMES, values, strict=True):
        if value not in AXES[axis]:
            raise ValueError(f"the axis '{axis}' has no value '{value}'; "
                             f"it has {', '.join(AXES[axis])}")
    cell = Cell(*values)
    reason = skip_reason(cell)
    if reason is not None:
        raise ValueError(f"the product skips this cell: {reason}")
    return cell


# The storages that a write reaches through a `poke` name. Such a name is a second reference, and
# a reference is refused in the whole scope of the first one (CE2407).
_BY_POKE = ("own", "own_inline", "map_value")


def _reads_a_copied_item(cell: Cell) -> bool:
    """The walk reads its view at the start of the round, leaves after the change, and shows an
    item that is a copy: no read of the view follows the change."""
    return (cell.walks and cell.change in ONE_TIME and cell.binding != "peek_item"
            and (ELEMENTS[cell.element].plain or cell.iterator == "keys"))


def _writes_a_copied_part(cell: Cell) -> bool:
    """The write changes an element that is inline in the struct that the view copied: the view
    does not see it, so it is refused for a plain element too."""
    return cell.binding == "view_field" and cell.storage == "inline_field"


def must_be_legal(cell: Cell) -> bool:
    """Is a borrow error on this cell a false refusal?"""
    if cell.binding == "peek_item" and cell.position == "exit" and cell.storage in _BY_POKE \
            and cell.change in ("write", "push"):
        return False
    if cell.change == "none" or cell.position in ("after", "exit") or _reads_a_copied_item(cell):
        return True
    plain = ELEMENTS[cell.element].plain
    if cell.change in VIEW_CHANGES:
        return True
    if cell.change == "write":
        # A map has no plain write: `insert` can move the entries.
        direct = cell.storage not in (*_BY_POKE, "map")
        return (plain and direct and cell.binding != "argument"
                and not _writes_a_copied_part(cell))
    return False


def must_be_refused(cell: Cell) -> bool:
    """Does the change free, move or replace storage that the view reads after it?

    The run can be clean for such a program, for example when the view reads a hidden copy, so
    the output alone does not find it.
    """
    if cell.change in ("none", *VIEW_CHANGES):
        return False
    if cell.position in ("after", "exit") or _reads_a_copied_item(cell):
        return False
    if cell.change == "write":
        # A direct walk reads the length of its container only. The item of the round is dead at
        # the write, and the next round reads the new element.
        next_round = cell.binding == "walked_place" and cell.position == "loop"
        owns = not ELEMENTS[cell.element].plain
        return (owns or _writes_a_copied_part(cell)) and not next_round
    return True


def shows_the_write(cell: Cell) -> bool:
    """Does a read of the view follow the write of an element, so that it shows the value?

    The walk of a map has no such read: its twin walks copies that no `insert` writes.
    """
    return (cell.change == "write" and cell.position not in ("after", "exit")
            and not (cell.walks and STORAGES[cell.storage].shape == TABLE))
