"""The one seam that cuts the copy of a perk implementation on a miss (#699).

`extend T[] with P` covers every dynamic array. An array type has no instantiation set:
`i32[]` is written, inferred and nested anywhere. `extend Box@(T) with P` covers every
instance of `Box`, and a late instance (a generic call that only its arguments solve, which
the `typecheck` pass types on SHIR) comes after the cut per instantiation
(`for_each_instantiation`). So the copy for one type is cut when a lookup of the
perk-implementation table misses for it (`PerkImplementationTable.on_perk_miss`), and every
reader of the table -- a method call, a constraint, a contract walk, the hash override --
agrees with no edit.

A cut copy is registered at once, so the lookup that asked answers. Its BODY waits on
`pending` until the analyzer places it in the home unit of its template and checks it,
after the per-unit loop, so no body is checked twice.

The copy of a default body that an implementation omits is cut here too, on the first
question for the method (#1516), for a written implementation and for the copy of a
template alike. A default that no question reaches has no copy.

A copy whose target grows without end (`extend@(T) Wrap@(T) with P` whose method calls a
method of `Wrap@(Wrap@(T))`) is CE0151 at the call that asked for it (#1505): the growth
rule of a generic function judges it (`generics/instance_growth.py`). The call is the
`asker` (`asked_at`): its site, and the key of the copy whose body makes the call. A call
that a copy already answers records the same two (`record_perk_call`), so the chain of
copies goes up to the first call.
"""
from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional, Set, Tuple

from sushi_lang.semantics.typesys import Type


def template_base(target: Type) -> Tuple[Optional[str], tuple]:
    """The key of the perk templates that can cover `target`, and its type arguments: the
    element base key of a `T[]` (`extend@(T) T[] with P`) with the element, else the
    generic base of an instance with its arguments. Each reader of the templates of a
    type asks this one helper (#1500)."""
    from sushi_lang.semantics.generics.extension_targets import (
        element_base_key, target_element)
    element_key = element_base_key(target)
    if element_key is not None:
        return element_key, (target_element(target),)
    return (getattr(target, "generic_base", None),
            tuple(getattr(target, "generic_args", None) or ()))


def answering_templates(perk_impls: Any, templates: Any, base: str, *,
                        perk: Optional[str] = None,
                        method: Optional[str] = None) -> List[Any]:
    """The templates of `base` that give `perk`, or that give `method` (a method they
    write, or a default of their perk that they omit)."""
    return [template for template in templates.templates(base)
            if (perk is None or template.impl.perk_name == perk)
            and (method is None or perk_impls.template_gives(template, method))]


def _program_hook(table: Any) -> Optional["PerkCopies"]:
    """The `PerkCopies` of a perk-implementation table, or None (no hook is armed)."""
    from sushi_lang.semantics.passes.collect.perks import PerkImplementationTable
    if not isinstance(table, PerkImplementationTable):
        return None
    hook = table.on_perk_miss
    return hook if isinstance(hook, PerkCopies) else None


@contextmanager
def asked_at(validator: Any, span: Any) -> Iterator[None]:
    """A miss of the perk table of `validator` in this block is asked at `span`, in the
    body that the validator checks: the copy `body_instance_key`, or a written body."""
    hook = _program_hook(validator.perk_impl_table)
    if hook is None:
        yield
        return
    saved = hook.asker, hook.caller
    hook.asker = ((span, validator.reporter.filename), validator.body_instance_key)
    hook.caller = validator.body_method_name
    try:
        yield
    finally:
        hook.asker, hook.caller = saved


def record_perk_call(validator: Any, receiver: Type, method: str, span: Any) -> None:
    """A call at `span` that a perk implementation answers: the copy of that perk for the
    receiver gets the call as its site and the asking copy as its parent
    (`Monomorphizer.record_call_site`). So the note of CE0151 is at the first call of the
    chain (#1505)."""
    table = validator.perk_impl_table
    hook = _program_hook(table)
    if hook is None or not hook.judges_growth:
        return
    from sushi_lang.semantics.generics.extension_targets import perk_copy_key
    perk = table.providing_perk(receiver, method)
    if perk is None:
        return
    hook.record_call(perk_copy_key(receiver, perk), method,
                     ((span, validator.reporter.filename), validator.body_instance_key),
                     validator.body_method_name)


def _on_one_cycle(calls: Set[Tuple[str, str]], first: Tuple[Optional[str], Optional[str]],
                  second: Tuple[Optional[str], Optional[str]]) -> bool:
    """Are the calls `first` and `second`, each (calling method, called method), on one
    cycle of the `calls` between the methods of one template: the method that `first`
    calls reaches the method that makes `second`, and the other way? Two calls from one
    method to the same method are on one cycle when that method calls itself, as two calls
    of one generic function in its own body are one chain."""
    if None in first or None in second:
        return False

    def reaches(start: Optional[str], goal: Optional[str]) -> bool:
        seen, todo = {start}, [start]
        while todo:
            current = todo.pop()
            if current == goal:
                return True
            for caller, called in calls:
                if caller == current and called not in seen:
                    seen.add(called)
                    todo.append(called)
        return False

    return reaches(first[1], second[0]) and reaches(second[1], first[0])


def _is_perk_copy_key(key: object) -> bool:
    """Is `key` the key of a perk copy (`perk_copy_key`)?"""
    return isinstance(key, tuple) and len(key) == 3 and key[0] == "perk"


def judge_perk_copy(monomorphizer: Any, template: object, target: Type, perk: str,
                    method: Optional[str], *, force: bool = False,
                    call: Optional[Tuple[tuple, object]] = None) -> bool:
    """The growth rule (CE0151) for the copy of a perk template for `target`: `template`
    is its identity (`perk_template_id`), and `method` the method that the call asks for,
    or None. `call` is another call that names the refused copy
    (`Monomorphizer.refuses_growth`). True when refused."""
    from sushi_lang.semantics.generics.extension_targets import perk_copy_key
    from sushi_lang.semantics.generics.type_display import display_type
    kind, name = (("method", method) if method is not None
                  else ("implementation of the perk", perk))
    instance = display_type(target) + (f".{method}" if method is not None else "")
    return monomorphizer.refuses_growth(perk_copy_key(target, perk), template,
                                        template_base(target)[1], kind, name, instance,
                                        force=force, call=call)


class PerkCopies:
    """The `on_perk_miss` hook: cut the templates that answer one question.

    `judges_growth` is False for the hook of an overlay (`template_scope`): a copy that
    it cuts is never placed, so it makes no chain.
    """

    def __init__(self, tables: Any, monomorphizer: Any, *,
                 judges_growth: bool = True) -> None:
        self.tables = tables
        self.monomorphizer = monomorphizer
        self.substitutor = monomorphizer.substitutor
        self.judges_growth = judges_growth
        # The call that asks now, as ((span, file), key of the asking copy), or None.
        self.asker: Optional[Tuple[tuple, object]] = None
        # The method whose body makes the call that asks now, or None.
        self.caller: Optional[str] = None
        # (template, copy) pairs whose body is not placed and checked yet.
        self.pending: List[Tuple[Any, Any]] = []
        # The blocks of default copies, cut on a miss, whose bodies are not placed and
        # checked yet (#1476, #1516).
        self.pending_defaults: List[Any] = []
        # The (type, perk) pairs already asked about: a second miss is a real miss.
        self._asked: Set[Tuple[str, str]] = set()
        # The method of the first call of each copy, by key: the text of its CE0151.
        self._methods: Dict[object, str] = {}
        # The calls that name each copy and that its record does not hold, by key, as
        # (asker, method, caller): the growth rule judges each one when the copy is
        # refused (#1518).
        self._other_calls: Dict[object, List[Tuple[Tuple[tuple, object], Optional[str],
                                                   Optional[str]]]] = {}
        # The method and the calling method of the call that the record of each copy
        # holds, by key.
        self._held_calls: Dict[object, Tuple[Optional[str], Optional[str]]] = {}
        # Each call between two perk copies, as (called copy, calling copy, calling method,
        # called method). The template of each copy is the one in its growth record
        # (`Monomorphizer.instance_records`), read when the calls are judged.
        self._method_calls: Set[Tuple[object, object, str, str]] = set()
        # The template identity, the target and the perk of each copy that the growth rule
        # judged, by key: a later call of a refused copy is judged with them.
        self._judged: Dict[object, Tuple[object, Type, str]] = {}
        # The copies that the analyzer cut for each instance before the per-unit loop, as
        # (template identity, target, perk). `judge_cut_copies` takes them.
        self.cut_copies: List[Tuple[object, Type, str]] = []
        # The cut copies that no call of a chain reached yet, by key. Each is judged one
        # time, after the per-unit loop, when a call of a chain reaches it.
        self._unjudged: Dict[object, Tuple[object, Type, str]] = {}
        self._loop_done = False

    def __call__(self, target: Type, *, perk: Optional[str] = None,
                 method: Optional[str] = None) -> bool:
        """Cut the copy of each template of `perk`, or of each that gives `method`.

        Only a template that answers the question is cut: a method call on a `u8[]` in
        a stdlib body asks about `len`, and no template's body is checked for a type no
        question needed.
        """
        from sushi_lang.semantics.generics.extensions import (
            bounds_hold_for, monomorphize_perk_impl)
        from sushi_lang.semantics.passes.collect.perks import perk_type_name

        type_name = perk_type_name(target)
        if type_name is None:
            return False
        cut = False
        base, type_args = template_base(target)

        perk_impls = self.tables.perk_impls
        templates = ([] if base is None else answering_templates(
            perk_impls, self.tables.generic_perk_impls, base, perk=perk, method=method))
        for template in templates:
            perk_name = template.impl.perk_name
            if (type_name, perk_name) in self._asked:
                continue
            self._asked.add((type_name, perk_name))
            if (perk_impls.implements(type_name, perk_name)
                    or not bounds_hold_for(template, type_args, self.tables)):
                continue
            self._record_asker(target, perk_name, method)
            copy = monomorphize_perk_impl(template, target, type_args,
                                          substitutor=self.substitutor)
            if perk_impls.register(copy, type_name, unit_name=template.unit_name):
                # The copy answers the call at once. The growth rule judges it when it is
                # placed (`take_judged_pending`).
                self.pending.append((template, copy))
                cut = True
        # A default that the implementation omits, the copy of a template just cut
        # included.
        if method is not None and self._cut_defaults(target, type_name, method):
            cut = True
        return cut

    def _record_asker(self, target: Type, perk: str, method: Optional[str]) -> None:
        """The call that asks now names the copy of `perk` for `target`."""
        if self.asker is not None:
            from sushi_lang.semantics.generics.extension_targets import perk_copy_key
            self.record_call(perk_copy_key(target, perk), method, self.asker, self.caller)

    def record_call(self, key: object, method: Optional[str], asker: Tuple[tuple, object],
                    caller: Optional[str] = None) -> None:
        """A call `asker` ((site, key of the asking copy)) of `method`, in the body of the
        method `caller`, names the copy `key`."""
        if not self.judges_growth:
            return
        site, parent = asker
        if (_is_perk_copy_key(parent) and parent != key
                and method is not None and caller is not None):
            self._method_calls.add((key, parent, caller, method))
        if self.monomorphizer.record_call_site(key, site, parent):
            if parent is not None and parent != key:
                self._held_calls.setdefault(key, (method, caller))
        else:
            self._other_calls.setdefault(key, []).append((asker, method, caller))
            if self.monomorphizer.was_refused(key):
                self._judge_other_calls(key)
        if method is not None:
            self._methods.setdefault(key, method)
        if self._loop_done and key in self._unjudged:
            self._judge_when_reached(key)

    def _judge(self, template_id: object, target: Type, perk: str, *,
               force: bool = False) -> bool:
        """CE0151 when the copy of the template `template_id` for `target` makes its chain
        grow without end (#1505), or with `force` (the copy fixpoint stopped at its
        bound). True when refused."""
        if not self.judges_growth:
            return False
        from sushi_lang.semantics.generics.extension_targets import perk_copy_key
        key = perk_copy_key(target, perk)
        self._judged[key] = (template_id, target, perk)
        refused = judge_perk_copy(self.monomorphizer, template_id, target, perk,
                                  self._methods.get(key), force=force)
        if refused:
            self._judge_other_calls(key)
        return refused

    def _judge_other_calls(self, key: object) -> None:
        """The growth rule for each call that names the refused copy `key` and that its
        record does not hold, one time each: another growing call is CE0151 at its own
        site (#1518). Two calls are one fault, as for a generic function, when they call the
        same method in the copy that the record holds as the parent (`w.deep() +
        w.deep()`), or when they are on one cycle of calls between the methods of the
        template (`a` calls `w.b()` and `b` calls `w.a()`)."""
        judged = self._judged.get(key)
        if judged is None:
            return
        template_id, target, perk = judged
        held = self.monomorphizer.parents.get(key)
        held_method, held_caller = self._held_calls.get(key, (None, None))
        calls = self._calls_between_methods(template_id)
        for asker, method, caller in self._other_calls.pop(key, ()):
            if asker[1] == held and method == held_method:
                continue
            if _on_one_cycle(calls, (held_caller, held_method), (caller, method)):
                continue
            name = method if method is not None else self._methods.get(key)
            if not judge_perk_copy(self.monomorphizer, template_id, target, perk, name,
                                   call=asker) and self._grows_again(asker):
                judge_perk_copy(self.monomorphizer, template_id, target, perk, name,
                                call=asker, force=True)

    def _grows_again(self, asker: Tuple[tuple, object]) -> bool:
        """Did the call at the site of `asker` also name the copy that makes it, from a
        copy of the same template?

        Then one call of the template names a larger copy two times in a row: its type
        argument holds the type parameter, so it grows at each copy and the chain has no
        end. The count of the chain can be short when the copy that the call names was
        refused for another chain first (a default copy that is cut later, #1518): the
        chain of the call stops there, and without this answer its fault is lost."""
        from sushi_lang.semantics.generics.monomorphize import site_id
        site, parent = asker
        monomorphizer = self.monomorphizer
        if not _is_perk_copy_key(parent):
            return False
        here = site_id(site)
        template = monomorphizer.instance_records.get(parent, (None,))[0]
        callers = [(monomorphizer.sites.get(parent), monomorphizer.parents.get(parent))]
        callers += [other for other, _method, _caller in self._other_calls.get(parent, ())]
        return any(caller is not None and site_id(caller) == here
                   and grandparent is not None
                   and monomorphizer.instance_records.get(grandparent, (None,))[0] == template
                   for caller, grandparent in callers)

    def _calls_between_methods(self, template: object) -> Set[Tuple[str, str]]:
        """The calls between the methods of the perk template `template` (its identity), as
        (calling method, called method): each call in a copy of the template that names a
        copy of the same template. The template of a copy is the one of its growth record,
        so an array template and a generic-struct template of one perk each have their own
        calls."""
        records = self.monomorphizer.instance_records
        return {(caller, method) for called, calling, caller, method in self._method_calls
                if records.get(called, (None,))[0] == template
                and records.get(calling, (None,))[0] == template}

    def judge_cut_copies(self) -> None:
        """Judge the copies that the analyzer cut for each instance, after the per-unit
        loop, when every call in a written body has its record.

        A copy is judged when a call of a chain reaches it: now, or later in the copy
        fixpoint, when the body of a late copy calls it (`record_call`). A copy for an
        instance that only a type argument names, and that no chain calls, starts no chain
        of the program and is not judged. The order is fixed (the size of the type
        arguments, then the name), so the CE0151 does not change from run to run."""
        from sushi_lang.semantics.generics.extension_targets import perk_copy_key
        from sushi_lang.semantics.generics.instance_growth import type_arguments_size
        from sushi_lang.semantics.generics.type_display import display_type
        cut, self.cut_copies = self.cut_copies, []
        cut.sort(key=lambda item: (type_arguments_size(template_base(item[1])[1]),
                                   display_type(item[1]), item[2]))
        self._unjudged = {perk_copy_key(target, perk): (template_id, target, perk)
                          for template_id, target, perk in cut}
        self._loop_done = True
        for key in list(self._unjudged):
            self._judge_when_reached(key)

    def _starts(self, key: object) -> bool:
        """Does a call start the chain of `key` as its record holds it: a call in a written
        body names its first copy, or its first copy is a function copy (made for a
        call)?"""
        monomorphizer = self.monomorphizer
        start = monomorphizer.chain_start(key)
        return monomorphizer.starts_a_chain(start) or not _is_perk_copy_key(start)

    def _is_reached(self, key: object) -> bool:
        """Does a call start the chain of the copy `key` (`_starts`)?

        A copy for an instance that only a type argument names is cut all the same, and
        the first call that names a copy can be in such a copy. So when no call starts the
        chain of `key`, each copy of the chain takes the first other call that names it
        and whose chain a call starts, if there is one: the chain and the note of CE0151
        then go to that call, as for a function chain (#1518). Each call of the per-unit
        loop is recorded before a copy is judged, so the order of the bodies in the loop
        does not change the answer."""
        if self._starts(key):
            return True
        monomorphizer = self.monomorphizer
        seen: Set[object] = set()
        current: object = key
        while _is_perk_copy_key(current) and current not in seen:
            seen.add(current)
            calls = self._other_calls.get(current, [])
            for position, (asker, method, caller) in enumerate(calls):
                site, parent = asker
                if parent is not None and parent not in seen and self._starts(parent):
                    held = monomorphizer.take_call_site(current, site, parent)
                    calls[position] = (held, *self._held_calls.get(current, (None, None)))
                    self._held_calls[current] = (method, caller)
                    return True
            current = monomorphizer.parents.get(current)
        return False

    def _judge_when_reached(self, key: object) -> None:
        """Judge the cut copy `key` when its chain starts at a call (`_is_reached`)."""
        if self._is_reached(key):
            template_id, target, perk = self._unjudged.pop(key)
            self._judge(template_id, target, perk)

    def take_judged_pending(self, *, release: bool = False) -> List[Tuple[Any, Any]]:
        """Hand over the copies cut since the last call that the growth rule does not
        refuse. A refused copy answers its call, and no body of its chain is placed.

        A copy whose chain no call starts yet waits, unless `release`: a copy that the
        same round checks (a late function copy) can start it, and the note of CE0151 is
        then at the call that starts it. The analyzer releases the copies that wait when
        the fixpoint has nothing more to check."""
        from sushi_lang.semantics.generics.extension_targets import (
            perk_copy_key, perk_template_id)
        handed: List[Tuple[Any, Any]] = []
        waiting: List[Tuple[Any, Any]] = []
        for template, copy in self.take_pending():
            target, perk = copy.target_type, template.impl.perk_name
            if not release and not self._is_reached(perk_copy_key(target, perk)):
                waiting.append((template, copy))
            elif not self._judge(perk_template_id(template), target, perk):
                handed.append((template, copy))
        self.pending = waiting + self.pending
        return handed

    def refuse_pending(self) -> None:
        """CE0151 with no count for each copy that waits when the copy fixpoint stops at
        its bound: no body of the chain is placed."""
        from sushi_lang.semantics.generics.extension_targets import perk_template_id
        for template, copy in self.take_pending():
            self._judge(perk_template_id(template), copy.target_type,
                        template.impl.perk_name, force=True)

    def _cut_defaults(self, target: Type, type_name: str, method: str) -> bool:
        """The copy of the default `method` for each held implementation of `type_name`
        that omits it (#1476, #1516): a written implementation, or the copy of a template.
        A default that no question reaches has no copy."""
        from sushi_lang.semantics.generics.default_methods import materialize_default_methods

        perk_impls = self.tables.perk_impls
        cut = False
        for held in list(perk_impls.held(type_name=type_name)):
            if held.is_default or perk_impls.has_default(type_name, held.perk_name, method):
                continue
            block = materialize_default_methods(held.impl, target, self.tables,
                                                self.substitutor, method)
            if block is not None and perk_impls.register_defaults(
                    block, type_name, unit_name=self.tables.perks.units.get(held.perk_name)):
                self.pending_defaults.append(block)
                cut = True
        return cut

    def take_pending(self) -> List[Tuple[Any, Any]]:
        """Hand over the copies cut since the last call."""
        pending, self.pending = self.pending, []
        return pending

    def take_pending_defaults(self) -> List[Any]:
        """Hand over the blocks of default copies cut since the last call. A block of the
        copy of a template that waits (`take_judged_pending`) waits with it, and a block of
        a copy that the growth rule refused is dropped: no body of its chain is placed."""
        from sushi_lang.semantics.generics.extension_targets import perk_copy_key
        waiting = {perk_copy_key(copy.target_type, template.impl.perk_name)
                   for template, copy in self.pending}
        handed: List[Any] = []
        kept: List[Any] = []
        for block in self.pending_defaults:
            key = perk_copy_key(block.target_type, block.perk_name)
            if key in waiting:
                kept.append(block)
            elif not self.monomorphizer.was_refused(key):
                handed.append(block)
        self.pending_defaults = kept
        return handed
