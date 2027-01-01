"""The axes of the product, and the pieces of Sushi that each value gives to a program.

In a piece, `$r` is the name of the owner, `$E` is the element type, and `$T` is the type of
the owner. An owner holds the elements 1, 2, 3, 4, and 5, 6, 7, 8 in its second place when it
has one. A write puts 9 in the element at `WRITTEN`, and a rebind puts 11, 12, 13, 14.
"""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Element:
    type: str
    plain: bool
    decls: str
    functions: str


ELEMENTS: dict[str, Element] = {
    "i32": Element("i32", True, "", (
        "fn mk(i32 n) $E:\n    return n\n\n"
        "fn copy($E x) $E:\n    return x\n\n"
        "fn show($E x) ~:\n    println(\"{x}\")\n\n"
        "fn show_at(i32 k, $E x) ~:\n    println(\"{k} {x}\")\n")),
    "string": Element("string", False, "", (
        "fn mk(i32 n) $E:\n    return \"s{n}\"\n\n"
        "fn copy($E x) $E:\n    return x.clone()\n\n"
        "fn show($E x) ~:\n    println(\"{x}\")\n\n"
        "fn show_at(i32 k, $E x) ~:\n    println(\"{k} {x}\")\n")),
    "struct": Element("Row", False, "struct Row:\n    string name\n    i32 n\n", (
        "fn mk(i32 n) $E:\n    return Row(\"r{n}\", n)\n\n"
        "fn copy($E x) $E:\n    return x.clone()\n\n"
        "fn show($E x) ~:\n    println(\"{x.name} {x.n}\")\n\n"
        "fn show_at(i32 k, $E x) ~:\n    println(\"{k} {x.name} {x.n}\")\n")),
    # The element of a string. Only the storages of a string have it.
    "char": Element("string", False, "", ""),
}

# The index of the element that the change `write` writes. Each first view holds it, and no walk
# reads it in its first round: a round before the write cannot show the write.
WRITTEN = 2
WRITTEN_VALUE = "9"        # the end of each line that shows the written element

SEQUENCE = "sequence"      # a view with elements and slices
TEXT = "text"              # a view of a string
TABLE = "table"            # a view of a whole HashMap

_ARRAY = "from([mk($k), mk($k + 1), mk($k + 2), mk($k + 3)])"
_CELLS = "[mk($k), mk($k + 1), mk($k + 2), mk($k + 3)]"


@dataclass(frozen=True)
class Storage:
    """Where the viewed elements live, and each change of the owner that it permits."""
    shape: str
    type: str                                  # `$T`, the type of the owner
    place: str                                 # the viewed place of the owner
    view: str                                  # the type of a view of the whole place
    make: str                                  # the value of the owner
    changes: dict[str, tuple[str, ...]]
    decls: str = ""
    functions: str = ""
    home: str = "local"                        # local | parameter | unit
    second_place: str = ""                     # a place of the same type in the same owner


def _direct(place: str, value: str, *, push: bool, destroy: bool,
            move: bool = True) -> dict[str, tuple[str, ...]]:
    changes: dict[str, tuple[str, ...]] = {
        "write": (f"{place}[{WRITTEN}] := mk(9)",),
        "rebind_owner": (f"{place} := {value}",),
    }
    if push:
        changes["push"] = (f"{place}.push(mk(9))",)
    if move:
        changes["move"] = ("println(eat(nom $r))",)
    if destroy:
        changes["destroy"] = (f"{place}.destroy()",)
    return changes


def with_k(text: str, k: int) -> str:
    """`text` with the elements k, k+1, k+2, k+3 in it."""
    return re.sub(r"\$k(?: \+ (\d))?", lambda found: str(k + int(found.group(1) or 0)), text)


_NEW_ARRAY = with_k(_ARRAY, 11)
_NEW_CELLS = with_k(_CELLS, 11)
_OWN_ARRAY = with_k(_ARRAY, 1)
_OWN_CELLS = with_k(_CELLS, 1)

STORAGES: dict[str, Storage] = {
    "array": Storage(
        SEQUENCE, "$E[]", "$r", "$E[]", _OWN_ARRAY,
        _direct("$r", _NEW_ARRAY, push=True, destroy=True)),
    "fixed": Storage(
        SEQUENCE, "$E[4]", "$r", "$E[4]", _OWN_CELLS,
        _direct("$r", _NEW_CELLS, push=False, destroy=False)),
    "field": Storage(
        SEQUENCE, "Holder", "$r.o", "$E[]", f"Holder({_OWN_ARRAY}, {with_k(_ARRAY, 5)}, \"h{{1}}\")",
        _direct("$r.o", _NEW_ARRAY, push=True, destroy=True),
        decls="struct Holder:\n    $E[] o\n    $E[] p\n    string name\n",
        second_place="$r.p"),
    "inline_field": Storage(
        SEQUENCE, "Holder", "$r.o", "$E[4]", f"Holder({_OWN_CELLS}, {with_k(_CELLS, 5)}, \"h{{1}}\")",
        _direct("$r.o", _NEW_CELLS, push=False, destroy=False),
        decls="struct Holder:\n    $E[4] o\n    $E[4] p\n    string name\n",
        second_place="$r.p"),
    "own": Storage(
        SEQUENCE, "Own@($E[])", "$r.get()", "$E[]", f"Own.alloc({_OWN_ARRAY})",
        {"write": ("let poke $E[] q = $r.get()", f"q[{WRITTEN}] := mk(9)"),
         "push": ("let poke $E[] q = $r.get()", "q.push(mk(9))"),
         "rebind_owner": (f"$r := Own.alloc({_NEW_ARRAY})",),
         "move": ("println(eat(nom $r))",),
         "destroy": ("$r.destroy()",)}),
    "own_inline": Storage(
        SEQUENCE, "Holder", "$r.o.get().cells", "$E[4]",
        f"Holder(Own.alloc(Cells({_OWN_CELLS})), Own.alloc(Cells({with_k(_CELLS, 5)})), \"h{{1}}\")",
        {"write": ("let poke Cells q = $r.o.get()", f"q.cells[{WRITTEN}] := mk(9)"),
         "rebind_owner": (f"$r.o := Own.alloc(Cells({_NEW_CELLS}))",),
         "move": ("println(eat(nom $r))",),
         "destroy": ("$r.o.destroy()",)},
        decls=("struct Cells:\n    $E[4] cells\n\n"
               "struct Holder:\n    Own@(Cells) o\n    Own@(Cells) p\n    string name\n"),
        second_place="$r.p.get().cells"),
    "map_value": Storage(
        SEQUENCE, "HashMap@(i32, $E[])", "$r.get(1).or_err(nom Gone.Nothing)??", "$E[]",
        "filled(1)",
        {"write": ("match $r.get(1):", f"    Maybe.Some(poke q) -> q[{WRITTEN}] := mk(9)",
                   "    Maybe.None -> ~"),
         "push": (f"$r.insert(1, {_NEW_ARRAY})",),
         "rebind_owner": ("$r := filled(11)",),
         "move": ("println(eat(nom $r))",),
         "destroy": ("$r.destroy()",)},
        functions=("fn filled(i32 k) HashMap@(i32, $E[]):\n"
                   "    let HashMap@(i32, $E[]) m = HashMap.new()\n"
                   f"    m.insert(1, {_ARRAY.replace('$k', 'k')})\n"
                   "    return m\n")),
    "parameter": Storage(
        SEQUENCE, "$E[]", "$r", "$E[]", _OWN_ARRAY,
        _direct("$r", _NEW_ARRAY, push=True, destroy=True, move=False),
        home="parameter"),
    "unit_variable": Storage(
        SEQUENCE, "$E[]", "$r", "$E[]", _OWN_ARRAY,
        _direct("$r", _NEW_ARRAY, push=True, destroy=False, move=False),
        home="unit"),
    "string": Storage(
        TEXT, "string", "$r", "string", "text(1)",
        {"rebind_owner": ("$r := text(11)",),
         "move": ("println(eat(nom $r))",)},
        functions="fn text(i32 k) string:\n    return \"t{k}u{k + 1}v{k + 2}\"\n"),
    "string_field": Storage(
        TEXT, "Holder", "$r.o", "string", "Holder(text(1), text(5), 1)",
        {"rebind_owner": ("$r.o := text(11)",),
         "move": ("println(eat(nom $r))",)},
        decls="struct Holder:\n    string o\n    string p\n    i32 n\n",
        second_place="$r.p",
        functions="fn text(i32 k) string:\n    return \"t{k}u{k + 1}v{k + 2}\"\n"),
    "map": Storage(
        TABLE, "Holder", "$r.o", "HashMap@(i32, $E)", "Holder(filled(1), filled(5), \"h{1}\")",
        {"write": (f"$r.o.insert({WRITTEN}, mk(9))",),
         "push": ("$r.o.insert(9, mk(9))",),
         "rebind_owner": ("$r.o := filled(11)",),
         "move": ("println(eat(nom $r))",),
         "destroy": ("$r.o.destroy()",)},
        decls=("struct Holder:\n    HashMap@(i32, $E) o\n    HashMap@(i32, $E) p\n"
               "    string name\n"),
        second_place="$r.p",
        functions=("fn filled(i32 k) HashMap@(i32, $E):\n"
                   "    let HashMap@(i32, $E) m = HashMap.new()\n"
                   "    foreach(i in 0..4):\n"
                   "        m.insert(k + i, mk(k + i))\n"
                   "    return m\n")),
}


@dataclass(frozen=True)
class Producer:
    """The expression that gives the view: a function or none, and bounds or none.

    `$n` in the bounds is the first element of the view. The first view is [1..3], and the
    second one is [2..3].
    """
    call: str                                  # "" | pick | cut
    bounds: str

    @property
    def sliced(self) -> bool:
        return self.bounds != "" or self.call == "cut"


PRODUCERS: dict[str, Producer] = {
    "place": Producer("", ""),
    "slice": Producer("", "[$n..3]"),
    "slice_called_bound": Producer("", "[one($m)..3]"),
    "peek_return": Producer("pick", ""),
    "peek_return_of_slice": Producer("cut", ""),
    "slice_of_peek_return": Producer("pick", "[$n..3]"),
}


STRAIGHT = ("let", "rebind", "argument", "element", "wrapper", "view_field")
WALKS = ("walked_view", "walked_place", "peek_item", "iterator_let")


@dataclass(frozen=True)
class Walk:
    """The part of a `foreach` that follows the walked view."""
    suffix: str
    shape: str
    shows_index: bool = False


ITERATORS: dict[str, Walk] = {
    "none": Walk("", ""),
    "iter": Walk(".iter()", SEQUENCE),
    "filter": Walk(".iter().filter(nom |$E x| $keep)", SEQUENCE),
    "enumerate": Walk(".iter().enumerate()", SEQUENCE, shows_index=True),
    "keys": Walk(".keys()", TABLE),
    "values": Walk(".values()", TABLE),
    "entries": Walk(".entries()", TABLE),
}

# The changes of the view local. `reslice_view` takes its new value out of the view itself.
VIEW_CHANGES = ("rebind_view", "reslice_view")
CHANGES = ("none", *VIEW_CHANGES, "write", "push", "rebind_owner", "move", "destroy")
# A straight binding: before the read, after it, before it in an `if`, and in a loop after the
# read, so that the next round reads the view. In a walk the read is the one of the item:
# `exit` is the change after the last read of a round that leaves the loop. A move or a `destroy`
# before the read of a walk leaves the loop after the read, because a second one is an error.
POSITIONS = ("before", "after", "arm", "loop", "exit")

AXES: dict[str, tuple[str, ...]] = {
    "storage": tuple(STORAGES),
    "producer": tuple(PRODUCERS),
    "binding": STRAIGHT + WALKS,
    "iterator": tuple(ITERATORS),
    "element": tuple(ELEMENTS),
    "change": CHANGES,
    "position": POSITIONS,
}
