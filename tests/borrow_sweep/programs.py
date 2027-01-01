"""The program of a cell, and its twin.

The twin is the same program in which each view is an owned value: `.clone()` stands at each
producer, and a walk reads a list of copies that is made before the loop. No change of the
owner can reach such a value, so the output of the twin is the truth for the program. A write
of an element is the one change that a view shows; the twin does the same write on its copy.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .axes import (
    ELEMENTS,
    ITERATORS,
    PRODUCERS,
    SEQUENCE,
    STORAGES,
    TABLE,
    TEXT,
    VIEW_CHANGES,
    WRITTEN,
)
from .cells import ONE_TIME, Cell

INDENT = "    "
OWNER = "a"
MARK = "\0"                                    # ends each line of the change, until it is counted

_COMMON_FUNCTIONS = (
    "fn one(i32 n) i32:\n    return n + 1\n",
    # Writes the stack below the caller, so that a view of a dead frame reads 7.
    "fn churn() i32:\n    let i32[64] z = [7; 64]\n    return z[one(2)]\n",
)

_FUNCTION_NAME = re.compile(r"^fn (\w+)\(", re.M)


@dataclass(frozen=True)
class Programs:
    view: str
    twin: str
    changed: frozenset[int] = frozenset()      # the lines of `view` that hold the change


def programs(cell: Cell) -> Programs:
    view = _Writer(cell, twin=False).program()
    changed = frozenset(number for number, line in enumerate(view.split("\n"), 1) if MARK in line)
    twin = _Writer(cell, twin=True).program()
    return Programs(view.replace(MARK, ""), twin.replace(MARK, ""), changed)


def _marked(lines: list[str]) -> list[str]:
    return [line + MARK for line in lines]


def _indented(lines: list[str]) -> list[str]:
    return [INDENT + line for line in lines]


class _Writer:
    """Writes one of the two programs of a cell."""

    def __init__(self, cell: Cell, *, twin: bool) -> None:
        self.cell = cell
        self.twin = twin
        self.storage = STORAGES[cell.storage]
        self.producer = PRODUCERS[cell.producer]
        self.walk = ITERATORS[cell.iterator]
        self.element = ELEMENTS[cell.element]
        self.slice_type = "string" if self.storage.shape == TEXT else "$E[]"
        self.view_type = self.slice_type if self.producer.sliced else self.storage.view

    # -- the pieces ---------------------------------------------------------------

    @property
    def owner(self) -> str:
        return f"unit_{OWNER}" if self.storage.home == "unit" else OWNER

    def first_view(self) -> str:
        """The view of the cell, with no clone."""
        return self.produced(self.producer.call, self.storage.place, 1)

    def second_view(self) -> str:
        """Another view of the same owner: a rebind permits no other owner (S9)."""
        if self.producer.sliced:
            return self.produced(self.producer.call, self.storage.place, 2)
        if self.storage.second_place:
            return f"pick(peek {self.owner}, 1)"
        return self.first_view() + "[2..3]"

    def produced(self, call: str, place: str, first: int) -> str:
        bounds = self.producer.bounds.replace("$n", str(first)).replace("$m", str(first - 1))
        if call == "cut":
            return f"cut(peek {self.owner}, {first - 1}){bounds}"
        if call == "pick":
            return f"pick(peek {self.owner}{', 0' if self.storage.second_place else ''}){bounds}"
        return place.replace("$r", self.owner) + bounds

    @property
    def clone(self) -> str:
        return ".clone()" if self.twin else ""

    @property
    def offset(self) -> int:
        """The index in the owner of the first element of the view."""
        return 1 if self.producer.sliced else 0

    def read(self, name: str) -> list[str]:
        if self.storage.shape == TEXT:
            return [f"println({name})"]
        if self.storage.shape == TABLE:
            return [f"println({name}.len())",
                    "foreach(i in 1..20):",
                    f"    match {name}.get(i):",
                    "        Maybe.Some(x) -> show_at(i, x)",
                    "        Maybe.None -> ~"]
        return [f"foreach(i in 0..{name}.len()):", f"    show({name}[i])"]

    def owner_change(self, root: str) -> list[str]:
        return [line.replace("$r", root) for line in self.storage.changes[self.cell.change]]

    # -- the change of a straight binding -------------------------------------------

    def change(self) -> list[str]:
        change = self.cell.change
        if change == "none":
            return []
        if change in VIEW_CHANGES:
            value = "v[1..]" if change == "reslice_view" else self.second_view()
            return [*_marked([f"v := {value}{self.clone}"]), "println(churn())"]
        lines = _marked(self.owner_change(self.owner))
        if self.twin and change == "write":
            lines += self.mirrored_write()
        return lines

    def bound_value(self) -> str:
        """What the binding form binds, out of the view."""
        at = WRITTEN - self.offset
        if self.cell.binding == "element":
            return f"{self.first_view()}[{at}]{self.clone}"
        if self.cell.binding == "wrapper":
            return f"{self.first_view()}.get({at}){self.clone}"
        if self.cell.binding == "view_field":
            return f"all_of(peek {self.owner}){self.clone}"
        return self.first_view() + self.clone

    def mirrored_write(self) -> list[str]:
        binding = self.cell.binding
        if binding == "element":
            return ["v := mk(9)"]
        if binding == "wrapper":
            return ["v := Maybe.Some(mk(9))"]
        if binding == "view_field":
            return self.write_through("v")
        if self.cell.walks:
            return [f"w[{WRITTEN - self.offset}] := mk(9)"] if self.storage.shape == SEQUENCE else []
        if self.storage.shape == TABLE:
            return [f"v.insert({WRITTEN}, mk(9))"]
        return [f"v[{WRITTEN - self.offset}] := mk(9)"]

    def write_through(self, root: str) -> list[str]:
        lines = [line.replace("$r", root) for line in self.storage.changes["write"]]
        return [re.sub(r"\bq\b", "twin_q", line) for line in lines]

    # -- the bodies -----------------------------------------------------------------

    def body(self) -> list[str]:
        binding = self.cell.binding
        if binding == "argument":
            return self.argument_body()
        if self.cell.walks:
            return self.walk_body()
        declared = {"element": "$E", "wrapper": "Maybe@($E)",
                    "view_field": self.storage.type}.get(binding, self.view_type)
        if binding == "rebind":
            bound = [f"let {declared} v = {self.second_view()}{self.clone}",
                     f"v := {self.bound_value()}"]
        else:
            bound = [f"let {declared} v = {self.bound_value()}"]
        return [*bound, "println(churn())", *self.placed(self.read_binding())]

    def read_binding(self) -> list[str]:
        if self.cell.binding == "element":
            return ["show(v)"]
        if self.cell.binding == "wrapper":
            return ["match v:", "    Maybe.Some(x) -> show(x)", "    Maybe.None -> println(\"none\")"]
        if self.cell.binding == "view_field":
            bounds = self.producer.bounds.replace("$n", "1").replace("$m", "0")
            return self.read(self.storage.place.replace("$r", "v") + bounds)
        return self.read("v")

    def placed(self, read: list[str]) -> list[str]:
        change = self.change()
        return {
            "before": [*change, *read],
            "after": [*read, *change],
            "arm": ["if (one(0) == 1):", *_indented(change), *read],
            "loop": ["foreach(_ in 0..2):", *_indented([*read, *change])],
        }[self.cell.position]

    def argument_body(self) -> list[str]:
        root = self.owner
        change = self.cell.change
        before = change != "none" and self.cell.position == "before"
        if change == "move":
            changed = f"eat(nom {root})"
        else:
            changed = "changed()" if self.storage.home == "unit" else f"changed(poke {root})"
        second = changed if before else "0"
        if not self.twin:
            call = [f"look({self.first_view()}, {second})"]
            lines = _marked(call) if before else call
        else:
            lines = [f"let {self.view_type} v = {self.first_view()}{self.clone}", f"let i32 k = {second}"]
            lines += self.mirrored_write() if before and change == "write" else []
            lines.append("look(v, k)")
        if change != "none" and not before:
            lines += _marked([f"println({changed})"])
        return lines

    def walk_body(self) -> list[str]:
        lines: list[str] = []
        walked = self.first_view()
        # The twin of a sequence walks a clone. The one of a map walks the map: the order of the
        # entries of a clone can be another one.
        if self.cell.binding != "walked_place" or (
                self.twin and self.storage.shape == SEQUENCE):
            lines.append(f"let {self.view_type} v = {self.first_view()}{self.clone}")
            walked = "v" if not self.twin or self.storage.shape == SEQUENCE else walked
        suffix = self.walk.suffix.replace(
            "$keep", "x > 0" if self.element.plain else "x.len() > 0")
        if self.twin:
            lines += self.copies_of_the_walk(walked + suffix)
        elif self.cell.binding == "iterator_let":
            item = "$E" if self.element.plain else "peek $E"
            lines.append(f"let Iterator@({item}) it = {walked}{suffix}")
            header = "foreach(x in it):"
        else:
            header = f"foreach({self.walk_binder()} in {walked}{suffix}):"
        if self.twin:
            header = "foreach(at in 0..w.len()):"
        if self.cell.position == "arm" or self.leaves_at_the_end:
            lines.append("let i32 round = 0")
        lines += [header, *_indented(self.round())]
        if self.cell.position == "after":
            lines += self.change()
        return lines

    def walk_binder(self) -> str:
        if self.cell.binding == "peek_item":
            return "peek $E x"
        return "(at, x)" if self.walk.shows_index else "x"

    def copies_of_the_walk(self, iterable: str) -> list[str]:
        """The twin walks a list of copies, made from the same walk with no change in it."""
        binder = "(_, x)" if self.walk.shows_index else "x"
        if self.cell.iterator == "keys":
            return ["let i32[] w = from([])", f"foreach(x in {iterable}):", "    w.push(x)"]
        if self.cell.iterator == "entries":
            return ["let i32[] ks = from([])", "let $E[] w = from([])",
                    f"foreach(x in {iterable}):", "    ks.push(x.key)",
                    "    w.push(copy(x.value))"]
        return ["let $E[] w = from([])", f"foreach({binder} in {iterable}):",
                "    w.push(copy(x))"]

    @property
    def leaves_at_the_end(self) -> bool:
        """A walk of a map leaves at the last entry: the first one is not known."""
        return self.storage.shape == TABLE and (self.cell.position == "exit" or (
            self.cell.position == "before" and self.cell.change in ONE_TIME))

    def round(self) -> list[str]:
        item = "w[at]" if self.twin else "x"
        lines = ["println(churn())"]
        if self.twin and self.element.plain and self.cell.binding != "peek_item":
            # A plain item is a copy that the round makes at its start.
            kind = "i32" if self.cell.iterator == "keys" else "$E"
            lines.append(f"let {kind} x = w[at]")
            item = "x"
        show = [f"show({item})"]
        if self.cell.iterator == "keys":
            show = [f"println({item})"]
        elif self.cell.iterator == "entries":
            show = [f"show_at(ks[at], {item})" if self.twin else "show_at(x.key, x.value)"]
        elif self.walk.shows_index:
            show = ["println(at)", *show]
        change = self.change() if self.cell.position != "after" else []
        if self.leaves_at_the_end:
            last_round = ["round := round + 1", "if (round == 4):"]
            if self.cell.position == "exit":
                return [*lines, *show, *last_round, *_indented([*change, "break"])]
            return [*lines, *last_round, *_indented([*change, *show, "break"]), *show]
        once = ["break"] if self.cell.change in ONE_TIME else []
        return lines + {
            "before": [*change, *show, *once],
            "after": show,
            "arm": ["round := round + 1", "if (round == 1):", *_indented(change), *show],
            "loop": [*show, *change],
            "exit": [*show, *change, "break"],
        }[self.cell.position]

    # -- the whole program ------------------------------------------------------------

    def setup(self) -> list[str]:
        if self.storage.home == "unit":
            return [f"{self.owner} := {self.storage.make}"]
        return [f"let $T {self.owner} = {self.storage.make}"]

    def functions(self) -> list[str]:
        storage = self.storage

        def function(header: str, body: list[str]) -> str:
            return "\n".join([header, *_indented(body)]) + "\n"

        def returned(place: str, bounds: str) -> list[str]:
            place = place.replace("$r", "r")
            if ".get()." not in place:
                return [f"return {place}{bounds}"]
            # A read through an `Own` needs a name first (CE2443).
            own, _, part = place.partition(".get().")
            return [f"let peek Cells c = {own}.get()", f"return c.{part}{bounds}"]

        found = [*_COMMON_FUNCTIONS, self.element.functions, storage.functions]
        if storage.second_place:
            found.append(function(f"fn pick(peek $T r, i32 n) peek {storage.view}:", [
                "if (n == 0):", *_indented(returned(storage.place, "")),
                *returned(storage.second_place, "")]))
        else:
            found.append(function(f"fn pick(peek $T r) peek {storage.view}:",
                                  returned(storage.place, "")))
        found.append(function(f"fn cut(peek $T r, i32 n) peek {self.slice_type}:",
                              returned(storage.place, "[one(n)..3]")))
        found.append(function("fn all_of(peek $T r) peek $T:", ["return r"]))
        found.append(function("fn eat(nom $T r) i32:", ["return 3"]))
        found.append(function(f"fn look({self.view_type} v, i32 k) ~:",
                              ["println(churn())", *self.read("v"), "println(k)"]))
        if self.cell.change in storage.changes:
            header = "fn changed() i32:" if storage.home == "unit" else "fn changed(poke $T r) i32:"
            root = self.owner if storage.home == "unit" else "r"
            found.append(function(header, [*self.owner_change(root), "return 4"]))
        return [part for text in found for part in text.split("\n\n") if part]

    def program(self) -> str:
        body = self.body()
        channel = any("Gone." in line for line in body)
        setup = self.setup()
        ends, head = ["return 0"], [self.element.decls, self.storage.decls]
        if channel:
            head.insert(0, "error Gone:\n    Nothing\n")
        if self.storage.home == "unit":
            head.append(f"var $T {self.owner} = from([])\n")
            ends.insert(0, f"{self.owner} := from([])")      # a unit variable is not dropped

        written = ""
        if self.storage.home == "parameter":
            written = "\n".join([f"fn work(poke $T {OWNER}) ~:", *_indented(body)]) + "\n\n"
            body = [f"work(poke {OWNER})"]
        elif channel:
            written = "\n".join(["fn work() ~ | Gone:",
                                 *_indented([*setup, *body, "return Result.Ok(~)"])]) + "\n\n"
            setup, body, ends = [], ["match work():", "    Result.Ok(_) -> return 0",
                                     "    Result.Err(_) -> return 1"], []
        written += "\n".join(["fn main() i32:", *_indented([*setup, *body, *ends])]) + "\n"

        text = "\n".join([*filter(None, head), *_reached(self.functions(), written), written])
        uses = [f"use <{module}>\n" for module, name in (
            ("collections/hashmap", "HashMap@"), ("collections/iter", "Iterator@")) if name in text]
        text = "".join(uses) + ("\n" if uses else "") + text
        return text.replace("$T", self.storage.type).replace("$E", self.element.type)


def _reached(functions: list[str], text: str) -> list[str]:
    """The functions that the program calls, in their written order."""
    names = [_FUNCTION_NAME.findall(function)[0] for function in functions]
    reached: set[str] = set()
    pending = [text]
    while pending:
        source = pending.pop()
        for name, function in zip(names, functions, strict=True):
            if name not in reached and re.search(rf"\b{name}\(", source):
                reached.add(name)
                pending.append(function.split("\n", 1)[1])
    return [function if function.endswith("\n") else function + "\n"
            for name, function in zip(names, functions, strict=True) if name in reached]
