"""The monomorphize pass: every generic definition becomes concrete instances."""
from __future__ import annotations
from collections import Counter
from contextlib import contextmanager, nullcontext
from typing import Callable, Dict, Iterator, Optional, Tuple, Set, TYPE_CHECKING
from dataclasses import dataclass, field

from sushi_lang.semantics.generics.types import GenericEnumType, GenericStructType
from sushi_lang.semantics.typesys import Type, EnumType, StructType
from sushi_lang.semantics.ast import BoundedTypeParam
from sushi_lang.internals.report import Reporter, Span

if TYPE_CHECKING:
    from sushi_lang.semantics.ast import FuncDef
    from sushi_lang.semantics.passes.collect.functions import GenericFuncDef, FunctionTable
    from sushi_lang.semantics.passes.collect.enums import EnumTable
    from sushi_lang.semantics.passes.collect.structs import StructTable
    from sushi_lang.semantics.generics.constraints import ConstraintValidator
from sushi_lang.internals import errors as er

from .transformer import TypeSubstitutor
from .types import TypeMonomorphizer, MonomorphizationDepthExceeded
from .functions import FunctionMonomorphizer

__all__ = ["Monomorphizer", "MonomorphizationDepthExceeded", "site_id"]


def _muted_reporter() -> Reporter:
    """A reporter that records nothing: a diagnostic of it counts as offered, as in a
    copy of a refused template."""
    reporter = Reporter()
    reporter.muted = True
    return reporter


@dataclass
class Monomorphizer:
    """Generates concrete enum types, struct types, and function definitions from generic
    definitions.
    """

    reporter: Reporter
    constraint_validator: 'ConstraintValidator | None' = None
    cache: Dict[Tuple[str, Tuple[Type, ...]], EnumType] = field(default_factory=dict)
    struct_cache: Dict[Tuple[str, Tuple[Type, ...]], StructType] = field(default_factory=dict)
    # Keyed (declaring_unit, name, type_args) -- D2 of #495.
    func_cache: Dict[Tuple[str | None, str, Tuple[Type, ...]], 'FuncDef'] = field(default_factory=dict)
    generic_enums: Dict[str, GenericEnumType] = field(default_factory=dict)
    generic_structs: Dict[str, GenericStructType] = field(default_factory=dict)
    # The collect pass's GenericFunctionTable on the compiler path (both views);
    # a plain name-keyed dict on unit-test paths.
    generic_funcs: object = field(default_factory=dict)
    func_table: 'FunctionTable | None' = None
    monomorphized_functions: Dict[str, Tuple[str | None, str, Tuple[Type, ...]]] = field(default_factory=dict)
    enum_table: 'EnumTable | None' = None
    struct_table: 'StructTable | None' = None
    # Whole-program SymbolTables: the copy walks resolve names in them, and the refused
    # templates are read from them. None on unit-test paths built from loose tables.
    tables: object | None = None
    pending_instantiations: Set[Tuple[str | None, str, Tuple[Type, ...]]] = field(default_factory=set)
    # None while the monomorphize stage runs: a function copy goes into its home unit's
    # AST at once, and the per-unit passes check it. The analyzer sets a list before the
    # per-unit loop: a copy cut after that (a late request of the typecheck pass, or a
    # call in an extension copy) waits here as (AST, body), and the analyzer puts it into
    # its AST and checks it after the loop (#1155).
    late_bodies: Optional[list] = None
    # The instantiate pass's site table (#579): the first span that named each
    # instantiation, keyed by interned name, so a constraint violation has a caret.
    sites: dict = field(default_factory=dict)
    # The instantiation whose copy first named each nested instantiation, by key. The
    # chain goes up to a key that a written site named, so a refusal of a nested
    # instance has a note at the call that the user wrote.
    parents: dict = field(default_factory=dict)
    # The template of each function copy, by the key of the copy. A refusal that a copy
    # of a refused template names is muted (`in_refused_copy`).
    copy_templates: dict = field(default_factory=dict)
    # The template and the size of the type arguments of each copy that the growth rule
    # judged, by key (`generics/instance_growth.py`).
    instance_records: dict = field(default_factory=dict)
    # The sites of the copies of each cycle that CE0151 reported
    # (`instance_growth.cycle_copies`). A later refusal at one of those sites is the same
    # growing call reached through another chain, and is silent (#1505). A refusal at
    # another site is a fault of its own.
    growing_sites: Set[object] = field(default_factory=set)
    # Each (site, template) pair of the copies of each cycle that CE0151 reported, and
    # the sites of every call that asks for each copy, by key (#1527). A growing copy
    # that only reported calls ask for is not checked (`only_reported_calls_ask`).
    reported_calls: Set[tuple] = field(default_factory=set)
    askers: Dict[object, Set[tuple]] = field(default_factory=dict)
    # How many instantiations a constraint refused. The analyzer STOPS the whole-program
    # analysis after the monomorphize step when this is non-zero (Ruling 4, #579): no copy
    # was cut for a refused instantiation, and the per-unit passes would only read the
    # same fault back as a second diagnostic from inside a body.
    constraint_violations: int = field(default=0, init=False)
    # Each refused key, with the error codes its refusal offered (#579, #1070). ONE
    # record for every writer: a later site of the key is refused silently, and a call
    # site offers the codes to its own unit's reporter again.
    _refused: Dict[object, Counter] = field(default_factory=dict, init=False, repr=False)

    _monomorphize_depth: int = field(default=0, init=False, repr=False)

    # The copy that is cut now, as (template file, instantiation key), and the site that
    # a type instance built by the substitution takes, as (span, file, parent key). Both
    # are None outside a written position (`cutting`, `written_at`, `held_by`).
    _cut_origin: Optional[Tuple[str | None, object]] = field(default=None, init=False,
                                                             repr=False)
    _type_site: Optional[Tuple[Span, str, object]] = field(default=None, init=False,
                                                           repr=False)

    _substitutor: TypeSubstitutor | None = field(default=None, init=False, repr=False)
    _type_monomorphizer: TypeMonomorphizer | None = field(default=None, init=False, repr=False)
    _function_monomorphizer: FunctionMonomorphizer | None = field(default=None, init=False, repr=False)

    @property
    def substitutor(self) -> TypeSubstitutor:
        """Lazy-initialize and return the type substitutor."""
        if self._substitutor is None:
            self._substitutor = TypeSubstitutor(self)
        return self._substitutor

    @property
    def type_monomorphizer(self) -> TypeMonomorphizer:
        """Lazy-initialize and return the type monomorphizer."""
        if self._type_monomorphizer is None:
            self._type_monomorphizer = TypeMonomorphizer(self)
        return self._type_monomorphizer

    @property
    def function_monomorphizer(self) -> FunctionMonomorphizer:
        """Lazy-initialize and return the function monomorphizer."""
        if self._function_monomorphizer is None:
            self._function_monomorphizer = FunctionMonomorphizer(self)
        return self._function_monomorphizer

    def _validate_type_constraints(
        self,
        type_params: Tuple,
        type_args: Tuple[Type, ...],
        key: object = None,
        template_file: str | None = None,
        error_params: Dict[str, object] | None = None,
        site: Tuple[Optional[Span], str | None] | None = None,
        report: bool = True,
        answer_params: Dict[str, Optional[Span]] | None = None,
    ) -> bool:
        """Validate perk constraints on type arguments. False when one refused (#579).

        ONE check for every kind of type parameter (#797). A trailing PACK parameter
        binds every argument from its position on, and each element is judged against
        the pack's constraints with the pack wording (CE2090); a leading parameter
        binds one argument (CE4006). A refusal of either kind cuts no copy.

        `key` names the instantiation in `sites` and in the refusal record: a refused
        instantiation is reported ONCE, at the first site that named it and is not
        muted, and every later reach -- a field of another instance, a copy's body --
        answers False silently.
        `template_file` is where the constraint is declared, for the note.

        `error_params` maps each type parameter that stands in an `E` position of the
        template to that position's span (`error_types.error_parameters`). Its argument
        must be an error type (E3), and a refusal is CE2084 at the instance, with a note
        at the template.

        `answer_params` maps the type parameter that a `peek` return names bare to the
        span of that return (`borrowed_return.answer_parameters`). Its argument owns no
        iterator state, and a refusal is CE2447 in the same form.

        An argument that names no type is refused with no diagnostic, and it does not stop
        the analysis: the typecheck pass gives CE2001 where the name is written (#1582).
        """
        if key is not None and key in self._refused:
            return False
        if any(self._names_no_type(arg) for arg in type_args):
            if report and key is not None:
                self.refuse(key, Counter())
            return False
        validator = self.constraint_validator
        if (report and validator is not None and not validator.reporter.muted
                and self.in_refused_copy(key)):
            with validator.reporting_to(_muted_reporter()):
                return self._validate_type_constraints(
                    type_params, type_args, key=key, template_file=template_file,
                    error_params=error_params, site=site, report=report,
                    answer_params=answer_params)

        reporters = self._emitting_reporters()
        before = [Counter(r.errors_offered) for r in reporters]
        if site is not None:
            span, filename = site
        else:
            span, filename = (self.sites.get(key, (None, None)) if key is not None
                              else (None, None))
        required_by = self.required_by(key) if site is None else None
        # A check at a site of a body goes to the reporter of that site.
        reporter = (self.reporter if site is None or validator is None
                    else validator.reporter)
        valid = (self._error_arguments_hold(type_params, type_args, error_params or {},
                                            span, filename, template_file, required_by,
                                            reporter=reporter)
                 if report else True)
        if report and not self._answer_arguments_hold(
                type_params, type_args, answer_params or {}, span, filename,
                template_file, required_by):
            valid = False
        for position, param in enumerate(type_params):
            if self.constraint_validator is None:
                break
            if not (isinstance(param, BoundedTypeParam) and param.constraints):
                continue
            note = (getattr(param, "loc", None), template_file)
            bound: list[tuple[Optional[int], Type]]
            if param.is_pack:
                bound = list(enumerate(type_args[position:]))
            else:
                bound = [(None, type_args[position])] if position < len(type_args) else []
            for pack_index, arg in bound:
                refusal = self._refusal_in(arg)
                if refusal is not None:
                    if report:
                        self.constraint_validator.reporter.offer_again(refusal)
                    held = False
                elif report:
                    held = self.constraint_validator.validate_all_constraints(
                        param, arg, span, filename, note=note, pack_index=pack_index,
                        required_by=required_by)
                else:
                    held = all(self.constraint_validator.satisfies(arg, name)
                               for name in param.constraints)
                if not held:
                    valid = False
        if not report:
            return valid
        if not valid:
            self.constraint_violations += 1
            # A muted site printed nothing, so it cannot stand in for a later site: the
            # key stays open, and the next site that is not muted reports the fault.
            if key is not None and not any(r.muted for r in reporters):
                offered: Counter = Counter()
                for reporter, counted in zip(reporters, before, strict=True):
                    offered += reporter.errors_offered - counted
                self.refuse(key, offered)
        return valid

    def _names_no_type(self, arg: Type) -> bool:
        """Does `arg` hold a name that no table of the program holds?"""
        if self.struct_table is None or self.enum_table is None:
            return False
        from sushi_lang.semantics.type_resolution import names_undeclared_type
        return names_undeclared_type(arg, self.struct_table.by_name, self.enum_table.by_name,
                                     self.generic_structs or {}, self.generic_enums or {})

    def _refusal_in(self, arg: Type) -> Optional[Counter]:
        """The error codes of a refused instance that `arg` names, or None. That refusal is
        the one diagnostic of the fault: an instance with no type meets no constraint."""
        from sushi_lang.semantics.generics.extension_targets import instantiation_key
        from sushi_lang.semantics.generics.types import GenericTypeRef
        from sushi_lang.semantics.type_walk import walk_named_types
        if not self._refused:
            return None
        for inner in walk_named_types(arg, through_declarations=False):
            if isinstance(inner, GenericTypeRef):
                refusal = self._refused.get(instantiation_key(inner.base_name, inner.type_args))
                if refusal is not None:
                    return refusal
        return None

    def in_refused_copy(self, key: object) -> bool:
        """The copy that names `key` is a copy of a template whose check refused it.

        Such a copy reports nothing (rule R7 of #1070): the template check gave the
        refusal at the same site, so the copy does not give it again (ruling R-BC).
        """
        template = self.copy_templates.get(self.parents.get(key))
        refused = getattr(self.tables, "refused_templates", None)
        return template is not None and refused is not None and template in refused

    def _emitting_reporters(self) -> list:
        """The reporters a constraint check emits to, each one time: the constraint
        validator's (a call site's own, during `reporting_to`) and this one's (E3)."""
        found = [self.reporter]
        if (self.constraint_validator is not None
                and self.constraint_validator.reporter is not self.reporter):
            found.append(self.constraint_validator.reporter)
        return found

    def refuse(self, key: object, offered: Counter) -> None:
        """Record a refused key with the error codes its refusal offered."""
        self._refused[key] = offered

    def check_call_constraints(self, params, args, key, span, filename, template_file,
                               report: bool, *, reporter, over=None,
                               error_params: Dict[str, object] | None = None,
                               answer_params: Dict[str, Optional[Span]] | None = None
                               ) -> bool:
        """The constraints of the type arguments of one site, from the typecheck pass.

        Four sites: a method-level type argument (#1191), and in a template check a
        generic call or function value, a written generic instance and an inferred
        constructor (#1070). The check a free function takes. `filename` is the file of
        the site and `template_file` the file of the constraint. Without `report` the
        answer is the same and nothing is emitted or recorded: the inferring half of the
        typecheck pass asks it too.

        A refusal goes to `reporter`, the reporter of the unit that holds the site: that
        unit then knows a diagnostic was given (a `match` over the refused call reads
        it, and the template check refuses its template), and the diagnostic takes its
        place in the unit's source order. A key is reported ONCE, at its first site that
        is not muted. A later site, in any unit, offers the same errors to its own
        reporter again and records nothing, so it knows the call is refused and says
        nothing twice.

        `over` is the tables of an overlay (a template check, #1474): the validator then
        reads its perk implementations and its types, so a copy that a question cuts
        stays in the overlay. The refusal record stays this one.
        """
        if report and key is not None and self.was_refused(key):
            reporter.offer_again(self._refused[key])
            return False
        validator = self.constraint_validator
        with (validator.reporting_to(reporter) if validator is not None
              else nullcontext()), \
                (validator.reading(over) if validator is not None and over is not None
                 else nullcontext()):
            return self._validate_type_constraints(
                params, args, key=key, template_file=template_file,
                error_params=error_params, site=(span, filename), report=report,
                answer_params=answer_params)

    def check_solved_instance(self, generic, type_args: Tuple[Type, ...], span, filename,
                              *, reporter, over=None) -> bool:
        """May the instance that a construction or a static call solved be built (#1587)?

        The typecheck pass asks before it interns the instance, because no written type
        named it: the check that the interner makes has no site. A refusal is reported at
        `span`, by the rules of `check_call_constraints`. The instance takes `span` as its
        site, so a refused instance that a field of it names has a location too.
        """
        from sushi_lang.semantics.generics.extension_targets import instantiation_key
        kind = "struct" if isinstance(generic, GenericStructType) else "enum"
        key = instantiation_key(generic.name, type_args)
        if over is None and not reporter.muted:
            self.sites.setdefault(key, (span, filename))
        return self.check_call_constraints(
            generic.type_params, type_args, key, span, filename,
            self.template_file(kind, generic.name), True, reporter=reporter, over=over,
            error_params=self.type_monomorphizer.error_parameters_of(generic))

    def required_by(self, key: object) -> Optional[tuple]:
        """The note at the written site that started the chain of `key`, or None.

        A nested instantiation was named in the body of a copy, and that copy was named
        by another site. The chain goes up through `parents` to the last key that has a
        site. When that key is not `key`, its site is the code that the user wrote, and
        the note stands there. A function key names a call. A type key names a written
        type, because the copy of an extension or a perk method is cut for each instance
        of its target type.
        """
        parents, sites = self.parents, self.sites
        root = None
        seen = {key}
        current = parents.get(key)
        while current is not None and current not in seen:
            seen.add(current)
            if sites.get(current, (None, None))[0] is not None:
                root = current
            current = parents.get(current)
        if root is None:
            return None
        span, filename = sites[root]
        # A copy of a function or a call-site method copy is named by a call. A copy for
        # each instance of a target type is named by the written type, keyed by its name.
        site = "call" if isinstance(root, tuple) else "type written"
        return (f"this instance is required by the {site} here", span, filename)

    def asked_by(self, key: tuple) -> list[tuple[str, Optional[Span], Optional[str]]]:
        """The notes of a fault that only the copy `key` of a template has: the call that
        asked for the copy, then the call that started its chain."""
        from sushi_lang.semantics.generics.extension_targets import copy_name
        span, filename = self.sites.get(key, (None, None))
        name = copy_name(key)
        asked = (f"the fault is in the copy '{name}'" if span is None
                 else f"the copy '{name}' is required by the call here")
        notes = [(asked, span, filename)]
        root = self.required_by(key)
        if root is not None and root[1:] != (span, filename):
            notes.append(root)
        return notes

    def _error_arguments_hold(self, type_params, type_args, error_params, span,
                              filename, template_file, required_by=None,
                              reporter: Optional[Reporter] = None) -> bool:
        """E3 at one instance: every argument in an `E` position is an error type."""
        if not error_params or self.enum_table is None or self.struct_table is None:
            return True
        from sushi_lang.semantics.error_types import reject_non_error_type
        valid = True
        for name, arg in _arguments_of(type_params, type_args, error_params):
            note = (f"the template uses the type parameter '{name}' as an error type here",
                    error_params[name], template_file)
            if reject_non_error_type(reporter or self.reporter, arg, span,
                                     self.struct_table.by_name, self.enum_table.by_name,
                                     filename=filename, note=note,
                                     required_by=required_by):
                valid = False
        return valid

    def _answer_arguments_hold(self, type_params, type_args, answer_params, span,
                               filename, template_file, required_by) -> bool:
        """CE2447 at one instance: the argument that a `peek T` return answers owns no
        iterator state. The refusal goes to the reporter of the unit that holds the call,
        so a statement around the call knows of it."""
        from sushi_lang.semantics.borrowed_return import reject_iterator_answer
        reporter = (self.reporter if self.constraint_validator is None
                    else self.constraint_validator.reporter)
        refused = [reject_iterator_answer(reporter, name, arg, span,
                                          (answer_params[name], template_file),
                                          filename=filename, required_by=required_by)
                   for name, arg in _arguments_of(type_params, type_args, answer_params)]
        return not any(refused)

    def error_arguments_hold(self, type_params, type_args, error_params, site_key,
                             template_file) -> bool:
        """E3 at a copy that no constraint check reads: a generic-target extension's.

        The type instance that cuts the copy is the instance: the diagnostic is at the
        site that named it. A refusal stops the analysis, as a refused constraint does.
        """
        span, filename = self.sites.get(site_key, (None, None))
        if self._error_arguments_hold(type_params, type_args, error_params, span,
                                      filename, template_file, self.required_by(site_key)):
            return True
        self.constraint_violations += 1
        return False

    def record_copy_site(self, key: object, site: Optional[tuple],
                         parent: object) -> None:
        """Give the copy `key` its site, (span, file), and the copy whose body named it,
        the first ones only. The growth rule reads both (CE0151)."""
        if site is not None:
            self.sites.setdefault(key, site)
            self.record_asker(key, site)
        if parent is not None and parent != key:
            self.parents.setdefault(key, parent)

    def record_asker(self, key: object, site: Optional[tuple]) -> None:
        """A call at `site`, (span, file), asks for the copy `key`: each call is kept."""
        found = site_id(site)
        if found is not None:
            self.askers.setdefault(key, set()).add(found)

    def growth_depth(self, key: object, template: object = None,
                     type_args: Optional[Tuple[Type, ...]] = None) -> int:
        """How many smaller copies of its template the chain of `key` holds. A key that the
        rule judged has its record; a key that waits for its cut gives its template and
        type arguments."""
        from sushi_lang.semantics.generics.instance_growth import (
            growth_depth, type_arguments_size)
        if template is None:
            record = self.instance_records.get(key)
            if record is None:
                return 0
            template, size = record
        else:
            size = type_arguments_size(type_args or ())
        return growth_depth(key, template, size, self.parents, self.instance_records)

    def only_reported_calls_ask(self, key: object, template: object = None,
                                type_args: Optional[Tuple[Type, ...]] = None) -> bool:
        """Is `key` a growing copy that only calls with a CE0151 of its template ask for?

        Its chains end in a refusal that each of those calls has, so the copy is refused
        in silence, with no check of its body (#1527). A call that no CE0151 reported
        keeps the copy, so the chains through that call are still followed.
        """
        if not self.reported_calls:
            return False
        depth = self.growth_depth(key, template, type_args)
        if template is None:
            template = self.instance_records[key][0] if depth else None
        askers = self.askers.get(key)
        return bool(depth and askers and all(
            (site, template) in self.reported_calls for site in askers))

    def refuse_in_silence(self, key: object) -> None:
        """Refuse `key` as a later reach of a reported chain: CE0151, said one time."""
        self.constraint_violations += 1
        self.refuse(key, Counter({er.ERR.CE0151.code: 1}))

    def refuses_growth(self, key: object, template: object, type_args: Tuple[Type, ...],
                       kind: str, name: str, instance: Callable[[], str],
                       force: bool = False) -> bool:
        """CE0151 when the copy `key` makes its chain grow without end. True when refused.

        The one emitter of the rule in `generics/instance_growth.py`, for a function copy,
        a call-site extension copy and the copy of a perk method alike. The diagnostic is
        at the site that named the copy (the call in the template body), with a note at
        the call that started the chain. A refusal is recorded like a refused constraint:
        no copy is cut, a later reach of the key is refused in silence, and the analysis
        stops. `instance` gives the copy as the user spells it; it runs only when the rule
        emits. `force` refuses the copy with
        no count: the call-site fixpoint stopped at its bound.
        """
        from sushi_lang.semantics.generics.instance_growth import (
            cycle_copies, grows_without_end, type_arguments_size)

        if key in self._refused:
            return True
        size = type_arguments_size(type_args)
        self.instance_records[key] = (template, size)
        parents, sites, records = self.parents, self.sites, self.instance_records
        if not force and not grows_without_end(key, template, size, parents, records):
            return False
        site = site_id(sites.get(key))
        if site is None or site not in self.growing_sites:
            cycle = cycle_copies(key, parents, records)
            self.growing_sites.update(site_id(sites.get(copy)) for copy in cycle)
            self.growing_sites.discard(None)
            self.reported_calls.update(
                (site_id(sites.get(copy)), records[copy][0]) for copy in cycle
                if site_id(sites.get(copy)) is not None)
            span, filename = sites.get(key, (None, None))
            builder = er.emit_with(self.reporter, er.ERR.CE0151, span, filename=filename,
                                   kind=kind, name=name, instance=instance())
            note = self.required_by(key)
            # A chain that no earlier call started has no note at its own site again.
            if note is not None and (note[1], note[2]) != (span, filename):
                builder.note_at(note[0], note[1], note[2])
            builder.emit()
        self.constraint_violations += 1
        self.refuse(key, Counter({er.ERR.CE0151.code: 1}))
        return True

    @contextmanager
    def cutting(self, filename: str | None, key: object) -> Iterator[None]:
        """The copy of the template in `filename` for the instantiation `key` is cut."""
        saved = self._cut_origin
        self._cut_origin = (filename, key)
        try:
            yield
        finally:
            self._cut_origin = saved

    @contextmanager
    def written_at(self, span: Optional[Span]) -> Iterator[None]:
        """A type written at `span` in the copy that is cut is substituted.

        A generic type instance that the substitution builds takes `span` in the
        template as its site, and the instance of the copy as its parent. So a refusal
        of it has a location, and a note at the site that started the chain.
        """
        origin = self._cut_origin
        if span is None or origin is None or origin[0] is None:
            site = None
        else:
            site = (span, origin[0], origin[1])
        with self._building_at(site):
            yield

    @contextmanager
    def held_by(self, key: object) -> Iterator[None]:
        """A field or a payload of the type instance `key` is substituted.

        The type argument of a nested instance is written at the site of `key`, not in
        the template. So the nested instance takes the site and the parent of `key`.
        """
        span, filename = self.sites.get(key, (None, None))
        site = None if span is None else (span, filename, self.parents.get(key))
        with self._building_at(site):
            yield

    @contextmanager
    def _building_at(self, site) -> Iterator[None]:
        saved = self._type_site
        self._type_site = site
        try:
            yield
        finally:
            self._type_site = saved

    def record_type_site(self, key: object) -> None:
        """Give the type instance `key` the site of the current position, if it has none.

        A site that the user wrote, from the instantiate pass, stays first.
        """
        if self._type_site is None or key in self.sites:
            return
        span, filename, parent = self._type_site
        self.sites[key] = (span, filename)
        if parent is not None and parent != key:
            self.parents.setdefault(key, parent)

    def was_refused(self, key: object) -> bool:
        """A constraint refused this instantiation, and it was reported one time."""
        return key in self._refused

    def template_file(self, kind: str, name: str) -> str | None:
        """The file that declares the generic template `name`, when the tables know it."""
        table = getattr(self.tables, f"generic_{kind}s", None)
        files = getattr(table, "files", None) or {}
        return files.get(name)

    def template_span(self, kind: str, name: str):
        """Where the generic template `name` is declared, when the tables know it."""
        table = getattr(self.tables, f"generic_{kind}s", None)
        spans = getattr(table, "spans", None) or {}
        return spans.get(name)

    # Ceiling on nested type monomorphization. Real programs stay well under this
    # (a deeply nested Result<Maybe<HashMap<...>>> is only a handful of levels);
    # exceeding it means the instantiation is growing without bound.
    MONOMORPHIZE_MAX_DEPTH = 128

    @contextmanager
    def _monomorphize_depth_guard(self, type_name: str) -> Iterator[None]:
        """Bound recursive type monomorphization."""
        self._monomorphize_depth += 1
        try:
            if self._monomorphize_depth > self.MONOMORPHIZE_MAX_DEPTH:
                from sushi_lang.semantics.generics.type_display import display_type_name
                er.emit(self.reporter, er.ERR.CE0122, None,
                        name=display_type_name(type_name))
                raise MonomorphizationDepthExceeded(type_name)
            yield
        finally:
            self._monomorphize_depth -= 1

    def monomorphize_all(
        self,
        generic_enums: Dict[str, GenericEnumType],
        instantiations: Set[Tuple[str, Tuple[Type, ...]]]
    ) -> Dict[str, EnumType]:
        """Monomorphize all collected generic enum instantiations."""
        return self.type_monomorphizer.monomorphize_all_enums(generic_enums, instantiations)

    def monomorphize_enum(
        self,
        generic: GenericEnumType,
        type_args: Tuple[Type, ...]
    ) -> EnumType:
        """Create concrete enum by substituting type parameters."""
        return self.type_monomorphizer.monomorphize_enum(generic, type_args)

    def monomorphize_all_structs(
        self,
        generic_structs: Dict[str, GenericStructType],
        instantiations: Set[Tuple[str, Tuple[Type, ...]]]
    ) -> Dict[str, StructType]:
        """Monomorphize all collected generic struct instantiations."""
        return self.type_monomorphizer.monomorphize_all_structs(generic_structs, instantiations)

    def monomorphize_struct(
        self,
        generic: GenericStructType,
        type_args: Tuple[Type, ...]
    ) -> StructType:
        """Create concrete struct by substituting type parameters."""
        return self.type_monomorphizer.monomorphize_struct(generic, type_args)

    def reached_instances(self):
        """Every published instance a substitution reached, keyed (base, args) per kind (#577)."""
        return self.type_monomorphizer.reached_instances()

    def monomorphize_function(
        self,
        generic: 'GenericFuncDef',
        type_args: Tuple[Type, ...]
    ) -> Optional['FuncDef']:
        """Create concrete function from generic definition. None when a constraint refused."""
        return self.function_monomorphizer.monomorphize_function(generic, type_args)

    def monomorphize_all_functions(
        self,
        function_instantiations: Set[Tuple[str, Tuple[Type, ...]]],
        program_or_units
    ) -> None:
        """Monomorphize all detected function instantiations."""
        self.function_monomorphizer.monomorphize_all_functions(
            function_instantiations, program_or_units
        )

    def collect_from_extension_body(self, extend_def) -> Set[Tuple[str, Tuple[Type, ...]]]:
        """Function instantiations in one monomorphized extension body (#392)."""
        return self.function_monomorphizer.collect_from_extension_body(extend_def)

    def collect_from_perk_method_body(self, target_type, method, filename: Optional[str]
                                      ) -> Set[Tuple[str, Tuple[Type, ...]]]:
        """The same, for one method of a monomorphized perk implementation.

        `filename` is the file of the template, where a nested instantiation's site is.
        """
        return self.function_monomorphizer.collect_from_perk_method_body(
            target_type, method, filename)


def _arguments_of(type_params, type_args: Tuple[Type, ...], names) -> Iterator[Tuple[str, Type]]:
    """Each type parameter of `names` that is no pack and has an argument, with it."""
    for param, arg in zip(type_params, type_args, strict=False):
        name = getattr(param, "name", param)
        if name in names and not getattr(param, "is_pack", False):
            yield name, arg


def site_id(site: Optional[tuple]) -> Optional[tuple]:
    """A site, (span, file), as a value a set can hold: the span is not hashable."""
    if site is None or site[0] is None:
        return None
    span = site[0]
    return (span.line, span.col, span.end_line, span.end_col, site[1])
