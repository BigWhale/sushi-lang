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
from typing import Any, Callable, Dict, Iterator, List, NamedTuple, Optional, Set, Tuple

from sushi_lang.semantics.generics.instance_growth import MAX_GROWTH, GrowthView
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


def _reaches(calls: Set[Tuple[str, str]], start: str, goal: str) -> bool:
    """Does the method `start` reach the method `goal` through `calls` (each one
    (calling method, called method)), or is it `goal`?"""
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


# A link of the chain of one method of a perk copy: (_METHOD_LINK, copy key, method).
_METHOD_LINK = "perk method"


def _method_link(key: object, method: Optional[str]) -> tuple:
    return (_METHOD_LINK, key, method)


def _is_method_link(link: object) -> bool:
    return isinstance(link, tuple) and len(link) == 3 and link[0] == _METHOD_LINK


class _Call(NamedTuple):
    """A call that names a perk copy: its site, the key of the copy whose body makes it
    (None in a written body), the method that it calls and the method that makes it."""
    site: tuple
    parent: object
    method: Optional[str]
    caller: Optional[str]


def _is_perk_copy_key(key: object) -> bool:
    """Is `key` the key of a perk copy (`perk_copy_key`)?"""
    return isinstance(key, tuple) and len(key) == 3 and key[0] == "perk"


def judge_perk_copy(monomorphizer: Any, template: object, target: Type, perk: str,
                    method: Optional[str], *, force: bool = False,
                    view: Optional[GrowthView] = None) -> bool:
    """The growth rule (CE0151) for the copy of a perk template for `target`: `template`
    is its identity (`perk_template_id`), and `method` the method that the call asks for,
    or None. `view` is the chain of one method of the copy (`PerkCopies`). True when
    refused."""
    from sushi_lang.semantics.generics.extension_targets import perk_copy_key
    from sushi_lang.semantics.generics.type_display import display_type
    kind, name = (("method", method) if method is not None
                  else ("implementation of the perk", perk))
    instance = display_type(target) + (f".{method}" if method is not None else "")
    return monomorphizer.refuses_growth(perk_copy_key(target, perk), template,
                                        template_base(target)[1], kind, name, instance,
                                        force=force, view=view)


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
        # Every call that names each copy, by key, in the order of the calls (#1518).
        self._calls_into: Dict[object, List[_Call]] = {}
        # The call that links each method of a copy into its chain, and whether a call
        # in a written body starts that chain; both are read again after a new call.
        self._links: Dict[object, Optional[_Call]] = {}
        self._started: Dict[object, bool] = {}
        # The methods of a refused copy that the rule judged after the refusal.
        self._after_refusal: Set[object] = set()
        # The templates (their identity) that a CE0151 of a perk copy refused.
        self._reported: Set[object] = set()
        # Each call between two perk copies, as (called copy, calling copy, calling method,
        # called method), until the two copies have a growth record
        # (`Monomorphizer.instance_records`); then the call goes into the calls between the
        # methods of its template (`_calls_between_methods`).
        self._method_calls: List[Tuple[object, object, str, str]] = []
        self._template_calls: Dict[object, Set[Tuple[str, str]]] = {}
        # The calls between the methods of each template that name a larger copy than the
        # copy that makes them (a larger growth record).
        self._growing_calls: Dict[object, Set[Tuple[str, str]]] = {}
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
        from sushi_lang.semantics.generics.monomorphize import site_id
        site, parent = asker
        if (_is_perk_copy_key(parent) and method is not None and caller is not None
                and (parent, caller) != (key, method)):
            self._method_calls.append((key, parent, caller, method))
        self.monomorphizer.record_call_site(key, site, parent)
        calls = self._calls_into.setdefault(key, [])
        if not any(site_id(other.site) == site_id(site) and other.parent == parent
                   and other.method == method for other in calls):
            calls.append(_Call(site, parent, method, caller))
            self._links.clear()
            self._started.clear()
        if method is not None:
            self._methods.setdefault(key, method)
        if self.monomorphizer.was_refused(key) and key in self._judged:
            self._judge_after_refusal(key)
        if self._loop_done and key in self._unjudged:
            self._judge_when_reached(key)

    # The chain of each method of a copy (#1518). A copy holds every method, and the
    # chain of the copy mixes the calls of all its methods; the growth rule reads the
    # chain of one method, link by link, as it reads the chain of a generic function.

    def _link(self, link: tuple) -> Optional[_Call]:
        """The call that names the method of `link` in its copy: a call in a written body
        first, then the first call whose chain a call starts, then the first call. A call
        of the method in its own body names no link."""
        if link in self._links:
            return self._links[link]
        self._links[link] = None
        calls = self._calls_of(link)
        chosen = next((call for call in calls if call.parent is None), None)
        if chosen is None:
            chosen = next((call for call in calls
                           if self._is_started(self._parent_link(call))), None)
        if chosen is None and calls:
            chosen = calls[0]
        self._links[link] = chosen
        return chosen

    def _calls_of(self, link: tuple) -> List[_Call]:
        """The calls that name the method of `link` in its copy, in their order, with no
        call of the method in its own body."""
        _kind, key, method = link
        return [call for call in self._calls_into.get(key, ())
                if call.method == method and (call.parent, call.caller) != (key, method)]

    @staticmethod
    def _parent_link(call: _Call) -> object:
        """The link that makes `call`: a method of a perk copy, or another key."""
        if _is_perk_copy_key(call.parent) and call.caller is not None:
            return _method_link(call.parent, call.caller)
        return call.parent

    def _is_started(self, link: object) -> bool:
        """Does a call in a written body start the chain of `link`, or does it go up to a
        function copy (made for a call)?"""
        if link is None:
            return False
        if link in self._started:
            return self._started[link]
        self._started[link] = False
        if _is_method_link(link):
            assert isinstance(link, tuple)
            call = self._link(link)
            started = call is not None and (call.parent is None
                                            or self._is_started(self._parent_link(call)))
        elif _is_perk_copy_key(link):
            started = self._starts(link)
        else:
            started = True
        self._started[link] = started
        return started

    def _method_links(self, key: object) -> List[tuple]:
        """The link of each method that a call names in the copy `key`, in the order of
        the calls."""
        methods: List[Optional[str]] = []
        for call in self._calls_into.get(key, ()):
            if call.method not in methods:
                methods.append(call.method)
        return [_method_link(key, method) for method in methods]

    def _view(self, link: tuple, limit: Optional[int] = None,
              cycle: Optional[Set[Tuple[str, str]]] = None) -> GrowthView:
        """The chain of `link` for the growth rule (`GrowthView`). With `cycle` (the calls
        between the methods of the template), a link takes a call of its method that is on
        a cycle of those calls, if a call starts its chain: the chain of a method that
        grows on its own, as `_judge_after_refusal` reads it."""
        monomorphizer = self.monomorphizer

        def link_of(item: tuple) -> Optional[_Call]:
            method = item[2]
            if cycle is not None and method is not None:
                for call in self._calls_of(item):
                    if (call.caller is not None and _is_perk_copy_key(call.parent)
                            and _reaches(cycle, method, call.caller)
                            and self._is_started(self._parent_link(call))):
                        return call
            return self._link(item)

        def parent(item: object) -> object:
            if not _is_method_link(item):
                above = monomorphizer.parents.get(item)
                links = self._method_links(above) if _is_perk_copy_key(above) else []
                if not links:
                    return above
                # A call in the body of a perk copy names a function copy; the chain goes
                # on at a method of that copy, the first one that a call starts.
                return next((link for link in links if self._is_started(link)), links[0])
            assert isinstance(item, tuple)
            call = link_of(item)
            return None if call is None else self._parent_link(call)

        def site(item: object) -> object:
            if not _is_method_link(item):
                return monomorphizer.sites.get(item)
            assert isinstance(item, tuple)
            call = link_of(item)
            return None if call is None else call.site

        def record(item: object) -> object:
            if not _is_method_link(item):
                return monomorphizer.instance_records.get(item)
            assert isinstance(item, tuple)
            held = monomorphizer.instance_records.get(item[1])
            return None if held is None else ((held[0], item[2]), held[1])

        # The first link of the chain. When no call names its method, the copy of the link
        # is cut for an instance that a type argument or another method names, and the
        # note of CE0151 comes from the chain of that copy.
        top: object = link
        seen = {top}
        above = parent(top)
        while above is not None and above not in seen:
            seen.add(above)
            top, above = above, parent(above)
        note_key = top[1] if isinstance(top, tuple) and _is_method_link(top) else None
        return GrowthView(link, _Answers(parent), _Answers(site), _Answers(record),
                          limit if limit is not None else MAX_GROWTH, note_key)

    def _judge(self, template_id: object, target: Type, perk: str, *,
               force: bool = False) -> bool:
        """CE0151 when the copy of the template `template_id` for `target` makes its chain
        grow without end (#1505), or with `force` (the copy fixpoint stopped at its
        bound). True when refused.

        The chain of each method that a call names in the copy is judged on its own
        (#1518), so two growing methods give two CE0151, and a method that only a growing
        method reaches gives none, as for generic functions. A copy that no call names yet,
        and a forced refusal, judge the chain of the copy (its growth record).

        When no method chain can grow (no cycle of the calls between the methods holds a
        call that names a larger copy), the chain of the copy is the last guard
        (`_needs_the_copy_guard`): a call that only reaches another method on a larger copy
        names a larger copy in each copy, because a copy holds every method, so the chain
        of the copies has no end although no method grows on its own (a known gap to the
        function twin, which compiles). Without the guard the fixpoint runs to its bound,
        and a type argument that doubles at each step makes that too slow."""
        if not self.judges_growth:
            return False
        from sushi_lang.semantics.generics.extension_targets import perk_copy_key
        key = perk_copy_key(target, perk)
        self._judged[key] = (template_id, target, perk)
        links = self._method_links(key)
        if force:
            return self._refuse_at_the_bound(key, links)
        if not links:
            return judge_perk_copy(self.monomorphizer, template_id, target, perk,
                                   self._methods.get(key))
        refused = False
        for link in links:
            if judge_perk_copy(self.monomorphizer, template_id, target, perk, link[2],
                               view=self._view(link)):
                self._after_refusal.add(link)
                refused = True
        if refused:
            self._reported.add(template_id)
            self._judge_after_refusal(key)
        elif self._needs_the_copy_guard(key, template_id) and judge_perk_copy(
                self.monomorphizer, template_id, target, perk, self._methods.get(key)):
            self._reported.add(template_id)
            refused = True
        return refused

    def _needs_the_copy_guard(self, key: object, template_id: object) -> bool:
        """Is the chain of the copy the last guard for `key` (`_judge`)? Only when no
        method of the template can grow on its own: no call between its methods that names
        a larger copy is on a cycle of those calls. A cycle of calls that keep the size (a
        method that rotates its type arguments, `Two@(R, L)`) makes finitely many copies,
        so it does not switch the guard off. And only for a chain of copies of this
        template alone: a chain through a function copy is judged by the function and the
        method chains. A template with a CE0151 already needs no guard."""
        if template_id in self._reported:
            return False
        calls = self._calls_between_methods(template_id)
        growing = self._growing_calls.get(template_id, set())
        if any(_reaches(calls, called, caller) for caller, called in growing):
            return False
        monomorphizer = self.monomorphizer
        seen: Set[object] = set()
        current: object = key
        while current is not None and current not in seen:
            seen.add(current)
            record = monomorphizer.instance_records.get(current)
            if not _is_perk_copy_key(current) or record is None or record[0] != template_id:
                return False
            current = monomorphizer.parents.get(current)
        return True

    def _refuse_at_the_bound(self, key: object, links: List[tuple]) -> bool:
        """The copy fixpoint stopped at its bound with the copy `key` still waiting: the
        chain has no end. A method chain that a call starts is refused at its call, as a
        function chain is. When no call starts a chain of the copy, it waits only because
        a copy holds every method: the copy of an instance that a type argument or another
        method names. If the program has a CE0151 already, those copies grow from its
        chains, and the refusal adds no diagnostic; else the chain of the copy is refused
        at its first call (a call that only reaches another method on a larger copy)."""
        template_id, target, perk = self._judged[key]
        started = [link for link in links if self._is_started(link)]
        if started:
            return judge_perk_copy(self.monomorphizer, template_id, target, perk,
                                   started[0][2], force=True, view=self._view(started[0]))
        if self._refuses_quietly(key, template_id):
            return True
        return judge_perk_copy(self.monomorphizer, template_id, target, perk,
                               self._methods.get(key), force=True)

    def _refuses_quietly(self, key: object, template_id: object) -> bool:
        """Refuse the copy `key`, which no call of a started chain reaches, with no
        diagnostic of its own when its template has a CE0151 already: a copy holds every
        method, so the chains of the template that the program reported make such copies,
        and none of them has a function twin. A CE0151 of another template or of a function
        does not hide it."""
        if template_id not in self._reported:
            return False
        self.monomorphizer.refuse_silently(key)
        return True

    def _judge_after_refusal(self, key: object) -> None:
        """The chain of each other method of the refused copy `key`, one time each.

        The copy is not placed, so the chain of a method that grows on its own stops here,
        maybe before it has `MAX_GROWTH` smaller copies: a default copy is cut later than
        a written method, so the written method can refuse the copy first (#1518). Such a
        method is judged with a count of two: its own calls made the copy larger two times
        before, so the type argument holds the type parameter, and it grows at each copy.
        Only a call between two methods of one cycle of the template is judged: a call
        that only reaches a growing method (`w.b()` in `a`, when `b` grows and does not
        call `a`) grows with that method, and gets no CE0151 of its own. And only a chain
        that a call starts is judged here: the chain of a method in a copy that only a type
        argument or another method names has no function twin."""
        judged = self._judged.get(key)
        if judged is None:
            return
        template_id, target, perk = judged
        calls = self._calls_between_methods(template_id)
        for link in self._method_links(key):
            if link in self._after_refusal:
                continue
            view = self._view(link, limit=2, cycle=calls)
            call = view.parent_of.get(link)
            if (not isinstance(call, tuple) or not _is_method_link(call) or link[2] is None
                    or not _reaches(calls, link[2], call[2])
                    or not self._is_started(link)):
                # A later call of the method into the copy can still be on a cycle.
                continue
            self._after_refusal.add(link)
            judge_perk_copy(self.monomorphizer, template_id, target, perk, link[2],
                            view=view)

    def _calls_between_methods(self, template: object) -> Set[Tuple[str, str]]:
        """The calls between the methods of the perk template `template` (its identity), as
        (calling method, called method): each call in a copy of the template that names a
        copy of the same template. The template of a copy is the one of its growth record,
        so an array template and a generic-struct template of one perk each have their own
        calls. A call whose copies have no record yet waits for the next question."""
        records = self.monomorphizer.instance_records
        waiting = []
        for called, calling, caller, method in self._method_calls:
            called_record, calling_record = records.get(called), records.get(calling)
            if called_record is None or calling_record is None:
                waiting.append((called, calling, caller, method))
            elif called_record[0] == calling_record[0]:
                self._template_calls.setdefault(called_record[0], set()).add((caller, method))
                if called_record[1] > calling_record[1]:
                    self._growing_calls.setdefault(called_record[0], set()).add(
                        (caller, method))
        self._method_calls = waiting
        return self._template_calls.get(template, set())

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
        """Does a call start the chain of a method of the copy `key`, or the chain of the
        copy when no call names a method of it (`_starts`)? A copy for an instance that
        only a type argument names is cut all the same, and the calls of its bodies start
        no chain; the chain of each method takes the call whose chain a call starts
        (`_link`). Each call of the per-unit loop is recorded before a copy is judged, so
        the order of the bodies in the loop does not change the answer."""
        links = self._method_links(key)
        if not links:
            return self._starts(key)
        return any(self._is_started(link) for link in links)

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
        the fixpoint has nothing more to check.

        A released copy that no call reaches, in a program with a CE0151 already, is
        refused with no diagnostic of its own (`refuse_silently`): a copy holds every
        method, so the chains that the program reported make such copies with no end (a
        method that rotates its type arguments beside a growing one), and none of them has
        a function twin."""
        from sushi_lang.semantics.generics.extension_targets import (
            perk_copy_key, perk_template_id)
        handed: List[Tuple[Any, Any]] = []
        waiting: List[Tuple[Any, Any]] = []
        for template, copy in self.take_pending():
            target, perk = copy.target_type, template.impl.perk_name
            key = perk_copy_key(target, perk)
            if not self._is_reached(key):
                if not release:
                    waiting.append((template, copy))
                    continue
                if self.judges_growth and self._refuses_quietly(
                        key, perk_template_id(template)):
                    continue
            if not self._judge(perk_template_id(template), target, perk):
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


class _Answers:
    """A lookup (`instance_growth.Lookup`) that answers each key with a function (None for
    no answer): the links of one method chain (`PerkCopies._view`). It has no keys to
    list, so it is no `Mapping`."""

    def __init__(self, answer: Callable[[object], object]) -> None:
        self._answer = answer

    def get(self, item: object, default: Any = None) -> Any:
        answer = self._answer(item)
        return default if answer is None else answer

    def __getitem__(self, item: object) -> Any:
        answer = self._answer(item)
        if answer is None:
            raise KeyError(item)
        return answer
