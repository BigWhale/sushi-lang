"""Perk (trait) validation for Sushi compiler."""

from sushi_lang.semantics.ast import ExtendWithDef, PerkDef, FuncDef, PerkMethodSignature
from enum import Enum, auto
from typing import TYPE_CHECKING, Optional

from sushi_lang.semantics.typesys import DynamicArrayType, Type
from sushi_lang.semantics.receiver import contains_receiver, substitute_receiver
from sushi_lang.semantics.stdlib_registry import reject_unknown_perk, source_stdlib_module_of
from sushi_lang.internals.report import Reporter
from sushi_lang.internals import errors as er

if TYPE_CHECKING:
    from sushi_lang.semantics.passes.collect.perks import PerkTable
    from sushi_lang.semantics.tables import SymbolTables


def check_constraint_perks(validator, program) -> None:
    """Every `@(T: P)` this unit writes names a perk that exists and is reachable.

    Reads `signature_constraints()`, the one walk over a unit's constraint names. The
    name was recorded by the collect pass and measured against nothing, so a constraint
    naming no perk at all compiled clean (#505).

    A QUALIFIED constraint reads the same rule one alias out (#733), and it asks the
    namespace seam because a name behind an alias never enters the flat scope the bare
    arm measures against. `check_qualified_constraints` has run already and owns the
    two refusals above this one -- an alias that is bound to nothing, and an alias that
    does not hold the name -- so a site it refused is silent here.
    """
    from sushi_lang.semantics.ast_walk import signature_constraints
    from .visibility import reject_out_of_scope_perk

    # Not a LIBRARY unit, for `check_public_signatures`' reason: its declarations were
    # checked when the library was built.
    if validator.in_library_unit:
        return

    for site in signature_constraints(program):
        if site.namespace is not None:
            _reject_qualified_non_perk(validator, site.namespace, site.perk_name,
                                       site.span)
            continue
        # A perk some unit declares and this one cannot name is CE4003 with the import
        # in the help, as at an implementation (#1124). A name NO unit declares is
        # CE4003 with no help.
        if reject_out_of_scope_perk(validator, site.perk_name, site.span):
            continue
        if validator.perk_table.get(site.perk_name) is None:
            reject_unknown_perk(validator.reporter, site.span, site.perk_name,
                                validator.perk_table)


def reject_unnamable_implemented_perk(validator, impl: ExtendWithDef) -> bool:
    """The perk of a WRITTEN implementation is in this unit's scope (#1124).

    The rule of a constraint, at the other perk position: a bare name must be in the
    unit's own scope, and a qualified one must be a perk behind a bound alias. A perk
    that no unit declares is the collect pass's CE4003, so it is not asked here.
    """
    from .qualified import reject_qualified_name
    from .visibility import reject_out_of_scope_perk

    if impl.perk_namespace is None:
        return reject_out_of_scope_perk(validator, impl.perk_name, impl.perk_name_span)
    if reject_qualified_name(validator, impl.perk_namespace, impl.perk_name,
                             impl.perk_name_span, kind="perk"):
        return True
    return _reject_qualified_non_perk(validator, impl.perk_namespace, impl.perk_name,
                                      impl.perk_name_span)


def _reject_qualified_non_perk(validator, namespace: str, name: str, span) -> bool:
    """CE4003 for `@(T: h.Vec)`: the alias holds the name, and it is not a perk (#733).

    The qualified path asked only whether the namespace holds a MEMBER of that name, so
    a struct, an enum, a constant or a function there was accepted and the constraint
    did nothing. The binding carries its KIND, which is the one fact the bare arm reads
    out of the perk table, so the answer is the same code with the WRITTEN name in it.

    A binding of None is the qualifier's own miss and is already reported.
    """
    from .qualified import written_name

    binding = validator.namespaces.lookup(namespace, name)
    if binding is None or binding.kind == "perk":
        return False
    er.emit(validator.reporter, er.ERR.CE4003, span, perk=written_name(namespace, name))
    return True


def validate_perk_implementation(
    impl: ExtendWithDef,
    perk_def: PerkDef,
    reporter: Reporter,
    tables: Optional['SymbolTables'] = None,
) -> bool:
    """Validate that an implementation satisfies a perk's requirements.

    A copy the compiler cut for one instantiation of a generic target is not judged:
    its header is the template's, and `validate_template_header` judges the template
    once, where the source wrote it (#811). With `tables`, a concrete target must
    satisfy each direct superperk of the perk (CE4022); a template is judged on its
    opaque target, in `check_perk_template`.
    """
    from sushi_lang.semantics.ast_walk import is_written
    if not is_written(impl):
        return True
    if tables is not None and not _is_template_target(impl):
        reject_unmet_superperks(tables, impl, _resolved_target(tables, impl.target_type),
                                reporter)
    if tables is not None:
        # A template target (`extend@(T) Opt@(T) with P`) is judged on its base name: the
        # dot of `Opt` holds its variants and `List.new` for every instance.
        target = (impl.target_type if _is_template_target(impl)
                  else _resolved_target(tables, impl.target_type))
        for method in impl.methods:
            if method.is_static:
                _reject_static_collisions(method, target, tables, reporter)

    implemented_methods = {m.name: m for m in impl.methods}
    required_methods = {m.name: m for m in perk_def.methods}

    # A method with a default body is never missing: the implementation gets a copy of
    # the default (#1476).
    from sushi_lang.semantics.passes.collect.perks import missing_methods_of
    missing = missing_methods_of(perk_def, set(implemented_methods))
    if missing:
        for method_name in missing:
            er.emit(reporter, er.ERR.CE4005, impl.loc,
                   method=method_name, perk=perk_def.name)
        return False

    valid = True
    for method_name, impl_method in implemented_methods.items():
        if method_name not in required_methods:
            continue

        verdict, contract, required_sig = _verdict(
            impl_method, required_methods[method_name], perk_def, tables, impl.target_type)
        if verdict is _Verdict.STATIC:
            _reject_static_mismatch(impl_method, contract, perk_def, reporter, tables)
        elif verdict is _Verdict.CHANNEL:
            # The channel arm answers FIRST and with its own code. CE4004 says "the
            # signature does not match" and points nowhere; a channel mismatch is
            # relational, and CE0133 is the code that carries the note.
            _reject_channel_mismatch(impl_method, required_sig, perk_def, reporter)
        elif verdict is _Verdict.SIGNATURE:
            diag = er.emit_with(reporter, er.ERR.CE4004, impl_method.loc,
                                method=method_name, perk=perk_def.name)
            if _names_receiver(contract) or _modes_differ(impl_method, required_sig):
                diag.help(f"'{perk_def.name}' requires {_contract_spelling(required_sig)}")
            diag.emit()
        valid = valid and verdict is _Verdict.MATCH

    return valid


class _Verdict(Enum):
    """The judgment of one implementation method against its contract."""

    MATCH = auto()
    STATIC = auto()       # CE4014
    CHANNEL = auto()      # CE0133
    SIGNATURE = auto()    # CE4004


# The verdicts whose method is refused at its calls: the diagnostic at the implementation
# is the one diagnostic of the fault (#1511).
_REFUSED_AT_CALLS = frozenset({_Verdict.CHANNEL, _Verdict.SIGNATURE})


def _verdict(impl_method: FuncDef, contract: PerkMethodSignature, perk_def: PerkDef,
             tables: Optional['SymbolTables'], target: Optional[Type]):
    """THE judgment of one implementation method: the verdict, the contract that judged
    it and the contract with the target filled in (None for a static mismatch).
    `validate_perk_implementation` reports it, and `refuse_mismatched_methods` records
    the CE4004 and CE0133 methods, so the two cannot disagree."""
    contract = _contract_of_marker(contract, impl_method, perk_def, tables, target)
    if impl_method.is_static != contract.is_static:
        return _Verdict.STATIC, contract, None
    required_sig = _filled(contract, target)
    if _channels_differ(impl_method, required_sig):
        return _Verdict.CHANNEL, contract, required_sig
    if not _signatures_match(impl_method, required_sig):
        return _Verdict.SIGNATURE, contract, required_sig
    return _Verdict.MATCH, contract, required_sig


def _contract_of_marker(contract: PerkMethodSignature, impl: FuncDef, perk_def: PerkDef,
                        tables: Optional['SymbolTables'],
                        target: Optional[Type]) -> PerkMethodSignature:
    """The contract method that an implementation method is judged against.

    When the contract declared the name more than one time (CE0101), each declaration as
    written is a candidate, the kept one first. The first candidate with the static
    marker of the implementation and a signature that agrees with it wins (#1495). Then
    the first candidate with the marker, and last the kept one. So a declaration that
    CE0101 dropped gives no CE4014 and no CE4004 beside its CE0101, and an
    implementation that agrees with no declaration is still checked."""
    if tables is None:
        return contract
    dropped = tables.perks.second_names.get((perk_def.name, contract.name), ())
    if not dropped:
        return contract
    marked = [sig for sig in (contract, *dropped) if sig.is_static == impl.is_static]
    return next((sig for sig in marked if _signatures_match(impl, _filled(sig, target))),
                marked[0] if marked else contract)


def _reject_static_mismatch(impl: FuncDef, contract: PerkMethodSignature, perk_def: PerkDef,
                            reporter: Reporter, tables: Optional['SymbolTables']) -> None:
    """CE4014 (PC14): the static marker of the contract and of the implementation do not
    agree. Relational: a note at the contract."""
    span = (impl.static_span if impl.is_static else None) or impl.name_span or impl.loc
    diagnostic = er.emit_with(reporter, er.ERR.CE4014, span, perk=perk_def.name,
                              method=impl.name)
    kind = "a static method" if contract.is_static else "an instance method"
    contract_span = contract.static_span or contract.name_span or contract.loc
    if contract_span is not None:
        filename = tables.perks.files.get(perk_def.name) if tables is not None else None
        diagnostic = diagnostic.note_at(
            f"perk '{perk_def.name}' declares '{impl.name}' as {kind} here", contract_span,
            filename)
    if contract.is_static:
        diagnostic.help(f"write 'static fn {impl.name}(...)', as the contract does").emit()
    else:
        diagnostic.help("remove the 'static' marker: the contract declares an instance "
                        "method").emit()


def _reject_static_collisions(method: FuncDef, target: Optional[Type],
                              tables: 'SymbolTables', reporter: Reporter) -> None:
    """A static perk method has one home behind the dot of its target: no variant of the
    enum has its name (CE2103). The BASE name is what is looked up, so a template target
    (`Opt@(T)`) and an instance of a generic type are judged as the concrete type is. The
    collision with a built-in static (CE2097) is the `shadowing` pass's
    (`_check_perk_methods_shadow_builtin`)."""
    from sushi_lang.semantics.passes.collect.utils import emit_variant_collision
    from sushi_lang.semantics.statics import static_owner
    owner = static_owner(target)
    if owner is None:
        return
    span = method.name_span or method.loc
    enum = tables.enums.by_name.get(owner) or tables.generic_enums.by_name.get(owner)
    if enum is not None and any(v.name == method.name for v in enum.variants):
        emit_variant_collision(reporter, method.name, span, owner,
                               tables.enums.spans.get(owner)
                               or tables.generic_enums.spans.get(owner),
                               tables.enums.files.get(owner)
                               or tables.generic_enums.files.get(owner))


def reject_unmet_superperks(tables: 'SymbolTables', impl: ExtendWithDef,
                            target: Optional[Type], reporter: Reporter,
                            filename: Optional[str] = None) -> None:
    """CE4022 (PC16): the target satisfies each direct superperk of the perk.

    The question is `holds_own`: a written implementation, a template that covers the
    target or a derived contract of that superperk. Its own superperks are the fault of
    its own implementation, so a missing perk gives one CE4022, at the implementation
    that names it directly. Each
    implementation is collected before this pass, so the order of the `extend` blocks
    does not matter. An instance that no unit reaches is interned in an overlay, so its
    derived contracts are answered as for a used one. Each (implementation, superperk)
    pair is reported one time (`PerkTable.unmet`): a refused call reports through here
    too.
    """
    if target is None:
        return
    target, tables = _interned_target(tables, target)
    perks = tables.perks
    validator = tables.bound_validator()
    for edge in perks.direct_superperks(impl.perk_name):
        if (not validator.holds_own(target, edge.name)
                and not _refused_for_a_hierarchy(perks, target, edge.name)):
            _emit_unmet(perks, impl, target, edge, reporter, filename)


def _refused_for_a_hierarchy(perks: 'PerkTable', target: Type, perk_name: str) -> bool:
    """The written implementation of `perk_name` on the target was refused with no
    diagnostic, for a hierarchy fault that the perk definition reported (#1493)."""
    from sushi_lang.semantics.passes.types.calls.methods import refusal_keys
    return any((key, perk_name) in perks.hierarchy_refused
               for key in refusal_keys(target))


def _emit_unmet(perks, impl: ExtendWithDef, target: Type, edge, reporter: Reporter,
                filename: Optional[str]) -> None:
    """One CE4022, with a note at the superperk in `perk A: B`."""
    if not perks.unmet.claim(impl, edge.name):
        return
    from sushi_lang.semantics.generics.type_display import display_type
    # A template is named as written (`Box@(T)`), whichever instance found the fault.
    shown = display_type(impl.target_type if _is_template_target(impl) else target)
    diagnostic = er.emit_with(reporter, er.ERR.CE4022, impl.perk_name_span or impl.loc,
                              filename=filename, type=shown, perk=impl.perk_name,
                              parent=edge.name)
    if edge.span is not None:
        diagnostic = diagnostic.note_at(
            f"'{impl.perk_name}' names the superperk '{edge.name}' here", edge.span,
            perks.files.get(impl.perk_name))
    diagnostic.help(f"implement it: '{_extend_header(impl, shown)} with {edge.name}'") \
        .emit()


def report_muted_superperks(tables: 'SymbolTables', reporter_of) -> None:
    """CE4022 for each constraint refusal that `validate_constraint` muted (#1474).

    A refused constraint whose own perk holds and whose superperk does not is the fault
    of the implementation, so CE4022 is its one diagnostic. The analysis can stop before
    the typecheck pass reaches that implementation, so the refusal reports it here.
    `reporter_of(unit_name)` answers the reporter to emit to.
    """
    perks = tables.perks
    for refusal in perks.unmet.take_muted():
        edge = next((e for e in perks.direct_superperks(refusal.impl.perk_name)
                     if e.name == refusal.parent), None)
        if edge is None:
            continue
        reporter = reporter_of(refusal.unit_name)
        _emit_unmet(perks, refusal.impl, refusal.target, edge, reporter, refusal.filename)


def _interned_target(tables: 'SymbolTables', target: Type):
    """The target and the tables that know it. An instance that no unit reaches is not in
    the program tables (#898); it is interned in an overlay, which is then discarded."""
    from sushi_lang.semantics.generics.types import GenericTypeRef
    if not isinstance(target, GenericTypeRef):
        return target, tables
    from sushi_lang.semantics.template_scope import template_scope
    from sushi_lang.semantics.type_resolution import resolve_type_recursively
    scope = template_scope(tables)
    scope.intern(target)
    resolved = resolve_type_recursively(target, scope.tables.structs.by_name,
                                        scope.tables.enums.by_name)
    return resolved, scope.tables


def _extend_header(impl: ExtendWithDef, shown: str) -> str:
    """`extend Dog`, or `extend@(T) Box@(T)` for a template target."""
    names = [param.name for param in impl.target_params or () if param is not None]
    return f"extend@({', '.join(names)}) {shown}" if names else f"extend {shown}"


def _is_template_target(impl: ExtendWithDef) -> bool:
    """A written target over a type parameter: `Box@(T)` or `T[]`."""
    return any(param is not None for param in impl.target_params or ())


def _resolved_target(tables: 'SymbolTables', target: Optional[Type]) -> Optional[Type]:
    """The written target as the tables know it: a struct or an enum, not a bare name."""
    from sushi_lang.semantics.generics.types import GenericTypeRef
    from sushi_lang.semantics.type_resolution import resolve_unknown_type
    from sushi_lang.semantics.typesys import UnknownType
    if isinstance(target, (UnknownType, GenericTypeRef)):
        return resolve_unknown_type(target, tables.structs.by_name, tables.enums.by_name)
    return target


def validate_template_header(validator, impl: ExtendWithDef) -> None:
    """The contract check on a generic-target perk implementation as WRITTEN (#811).

    Each instantiation gets its own copy of the implementation, and every copy carries
    the template's header. Judged on the copies, one written method reported its fault
    once per instantiation, and a template with no instantiation was never judged.

    The name-conflict check is part of the header, so it is judged here too (#861).

    A perk that does not exist is refused where the copies are read, so it is not
    judged here.
    """
    perk_def = validator.perk_table.by_name.get(impl.perk_name)
    if perk_def is not None and not reject_unnamable_implemented_perk(validator, impl):
        validate_perk_implementation(impl, perk_def, validator.reporter, validator.tables)
        existing = _template_extensions_beside(impl, validator.tables)
        if existing is not None:
            _reject_name_conflicts(impl, existing, validator.tables, validator.reporter)


def _answer(sig) -> tuple:
    """What a signature answers: (has a channel, the value arm, the error arm).

    `T | E` is sugar for `Result@(T, E)`, so both spellings give the same answer, and
    a bare signature answers its return with no error arm. The channel is read by the
    one predicate (docs/design/error-channel.md).
    """
    from sushi_lang.semantics.channel import has_channel
    from sushi_lang.semantics.generics.results import signature_result_arms
    if not has_channel(sig):
        return False, sig.ret, None
    arms = signature_result_arms(sig.ret, getattr(sig, "err_type", None))
    if arms is None:
        return True, sig.ret, None
    return True, arms[0], arms[1]


def _channel_phrase(answer: tuple) -> str:
    """How a signature's error channel reads in a diagnostic, present or absent."""
    if not answer[0]:
        return "no error channel"
    if answer[2] is None:
        return "an error channel"
    from sushi_lang.semantics.generics.type_display import display_type
    return f"the error channel '| {display_type(answer[2])}'"


def _channels_differ(impl: FuncDef, required: PerkMethodSignature) -> bool:
    """The channel of the implementation is not the channel of the contract (ruling R1)."""
    impl_answer = _answer(impl)
    required_answer = _answer(required)
    return (impl_answer[0], impl_answer[2]) != (required_answer[0], required_answer[2])


def _reject_channel_mismatch(impl: FuncDef, required: PerkMethodSignature,
                             perk_def: PerkDef, reporter: Reporter) -> bool:
    """CE0133: the implementation's channel must be the contract's channel (ruling R1).

    Relational in both directions -- a contract that declares a channel the
    implementation omits, and an implementation that invents one the contract has
    not got, are the same mismatch read from opposite ends. Either spelling of the
    channel counts, `| E` or an explicit `Result@(T, E)`.
    """
    if not _channels_differ(impl, required):
        return False
    impl_answer = _answer(impl)
    required_answer = _answer(required)
    diag = er.emit_with(
        reporter, er.ERR.CE0133,
        getattr(impl, "name_span", None) or getattr(impl, "loc", None),
        name=impl.name, found=_channel_phrase(impl_answer), perk=perk_def.name,
        expected=_channel_phrase(required_answer))
    contract_span = (getattr(required, "name_span", None)
                     or getattr(required, "loc", None))
    if contract_span is not None:
        diag.note_at(f"perk '{perk_def.name}' declares '{impl.name}' here", contract_span)
    diag.emit()
    return True


def _filled(required: PerkMethodSignature, target: Optional[Type]) -> PerkMethodSignature:
    """The contract with the target of the implementation in the place of `Self` (PC1):
    the parameters, the return and the channel, at every depth."""
    from dataclasses import replace
    if target is None or not _names_receiver(required):
        return required
    return replace(
        required,
        params=[replace(p, ty=substitute_receiver(p.ty, target)) for p in required.params],
        ret=substitute_receiver(required.ret, target),
        err_type=substitute_receiver(required.err_type, target))


def _names_receiver(required: PerkMethodSignature) -> bool:
    """Does the contract name the implementing type (`Self`), at any depth?"""
    return (any(contains_receiver(p.ty) for p in required.params)
            or contains_receiver(required.ret) or contains_receiver(required.err_type))


def _contract_spelling(required: PerkMethodSignature) -> str:
    """The contract as the implementation must write it: `_filled` gives the target.

    The `static` marker, a written receiver mode and a `nom` parameter are part of it
    (#1496). `peek` and `poke` of a parameter ride on its type."""
    from sushi_lang.semantics.generics.type_display import display_type
    params = [f"{required.self_mode} self"] if required.self_mode else []
    params += [f"{'nom ' if p.is_nom else ''}{display_type(p.ty)} {p.name}"
               for p in required.params]
    marker = "static " if required.is_static else ""
    spelling = (f"{marker}fn {required.name}({', '.join(params)}) "
                f"{display_type(required.ret)}")
    if required.err_type is not None:
        spelling += f" | {display_type(required.err_type)}"
    return spelling


def _same_type(impl_ty, required_ty) -> bool:
    """One type of the implementation against the contract's, with the target filled in.

    The target may still spell a name that the implementation already resolved (or the
    other way round), so the key both sides file under also answers.
    """
    if impl_ty == required_ty:
        return True
    if impl_ty is None or required_ty is None:
        return False
    from sushi_lang.semantics.passes.collect.perks import perk_type_name
    return perk_type_name(impl_ty) == perk_type_name(required_ty)


def _modes_differ(impl: FuncDef, required: PerkMethodSignature) -> bool:
    """Does a parameter of the implementation have a mode that the contract does not
    give it (#1511)? The help then writes the contract with its modes."""
    from sushi_lang.semantics.param_modes import declared_modes
    return (len(impl.params) == len(required.params)
            and declared_modes(impl.params) != declared_modes(required.params))


def _signatures_match(impl: FuncDef, required: PerkMethodSignature) -> bool:
    """Check if implementation signature matches requirement, `_filled` already."""
    # Check receiver mode (#327). The caller compared the static marker (CE4014); a static
    # has no receiver, and a receiver mode on one is CE0134, so its mode is not compared.
    if not required.is_static and impl.self_mode != required.self_mode:
        return False

    if len(impl.params) != len(required.params):
        return False

    for impl_param, req_param in zip(impl.params, required.params, strict=False):
        if not _same_type(impl_param.ty, req_param.ty):
            return False
    # The mode of each parameter is part of the contract (#1511), in both directions.
    if _modes_differ(impl, required):
        return False

    if not _same_type(_answer(impl)[1], _answer(required)[1]):
        return False

    # The channel is part of the signature (ruling R1). `_reject_channel_mismatch`
    # owns the diagnostic; the predicate stays total so no other reader of it can
    # call a mismatched pair a match.
    return not _channels_differ(impl, required)


def check_no_conflicts_with_regular_methods(
    resolved_type: Type,
    perk_impl: ExtendWithDef,
    tables: 'SymbolTables',
    reporter: Reporter
) -> bool:
    """Ensure perk methods don't conflict with regular extension methods.

    A generic-target method has no row until a call cuts its copy, so the one lookup of
    the templates that give the instance the method answers too (#1196), as it does in
    `validate_unreached_header`.
    """
    return _reject_name_conflicts(
        perk_impl, _extensions_beside(resolved_type, perk_impl, tables), tables, reporter)


def _existing_beside(impl: ExtendWithDef, tables: 'SymbolTables',
                     template: bool) -> Optional[dict]:
    """The extension methods that the perk methods of `impl` meet, by name."""
    if template:
        return _template_extensions_beside(impl, tables)
    from sushi_lang.semantics.type_resolution import resolve_unknown_type
    target = resolve_unknown_type(impl.target_type, tables.structs.by_name,
                                  tables.enums.by_name)
    return None if target is None else _extensions_beside(target, impl, tables)


def meets_an_extension(impl: ExtendWithDef, tables: 'SymbolTables', template: bool) -> bool:
    """Does an extension method of the program have the name of a perk method of `impl` on
    its target? The typecheck pass of the unit of `impl` then reports CE4007, so the answer
    depends on the other units of the program."""
    existing = _existing_beside(impl, tables, template) or {}
    names = {method.name for method in impl.methods}
    names.update(sig.name for sig in tables.perk_impls.omitted_defaults(impl))
    return bool(names & set(existing))


def _extensions_beside(target, perk_impl: ExtendWithDef, tables: 'SymbolTables') -> dict:
    """The extension method of each perk method's name that applies to `target`.

    A generic-target method has no row until a call cuts its copy, so the one lookup of
    the templates that give the instance the method answers too (#1196). A target that
    is still a `GenericTypeRef` names an instantiation no unit reaches (#898), and the
    template that applies to its key answers.
    """
    from sushi_lang.semantics.generics.extension_targets import instantiation_key
    from sushi_lang.semantics.generics.extensions import target_methods_of
    from sushi_lang.semantics.generics.types import GenericTypeRef
    # Every method of the perk: the written ones and the defaults it omits (#1476).
    names = [method.name for method in perk_impl.methods]
    names += [sig.name for sig in tables.perk_impls.omitted_defaults(perk_impl)]
    if isinstance(target, GenericTypeRef):
        key = instantiation_key(target.base_name, tuple(target.type_args))
        existing = {}
        for name in names:
            found = tables.generic_extensions.find_applicable(target.base_name, name, key)
            if found is not None:
                existing[name] = found
        return existing
    existing = dict(tables.extensions.first_by_name(target))
    for name in names:
        if name not in existing:
            found = target_methods_of(tables.generic_extensions, target, name, tables)
            if found:
                existing[name] = found[0]
    return existing


def _template_extensions_beside(impl: ExtendWithDef, tables: 'SymbolTables') -> Optional[dict]:
    """The extension methods a template implementation meets, by name (#861, #699).

    The template covers every instantiation of its base, so an extension method of the
    same name on that base -- a template or one concrete instantiation -- gives the name
    a second home. An array template's base is every dynamic array, so an extension on
    one concrete array type is on it too.
    """
    from sushi_lang.semantics.generics.extension_targets import ARRAY_BASE_KEY
    is_array = isinstance(impl.target_type, DynamicArrayType)
    base_name = (ARRAY_BASE_KEY if is_array
                 else getattr(impl.target_type, "base_name", None))
    if base_name is None:
        return None
    existing: dict = {}
    for (name, _key, _unit), method in tables.generic_extensions.by_type.get(
            base_name, {}).items():
        existing.setdefault(name, method)
    if is_array:
        for target in tables.extensions.by_type:
            if isinstance(target, DynamicArrayType):
                for name, method in tables.extensions.first_by_name(target).items():
                    existing.setdefault(name, method)
    return existing


def validate_unreached_header(tables, impl: ExtendWithDef, reporter: Reporter) -> None:
    """The header of a perk implementation on one instantiation that no unit reaches (#898).

    Such an implementation is dropped before the typecheck pass, and the header is
    judged here on the way out: the contract check, and CE4007 against the extension
    method that applies to the same instantiation, a concrete one or a template. A
    reached one is judged in the typecheck pass, so the two answers agree.
    """
    perk_def = tables.perks.by_name.get(impl.perk_name)
    if perk_def is None:
        return
    validate_perk_implementation(impl, perk_def, reporter, tables)
    _reject_name_conflicts(impl, _extensions_beside(impl.target_type, impl, tables), tables,
                           reporter)


def _reject_name_conflicts(perk_impl: ExtendWithDef, existing_methods: dict,
                           tables: 'SymbolTables', reporter: Reporter) -> bool:
    """One CE4007 for each perk method that an extension method of one name meets.

    Every method of the perk counts: a written one, with the caret at it, and a default
    that the implementation omits, with the caret at the perk name (#1476).
    """
    given = [(m.name, m.loc) for m in perk_impl.methods]
    given += [(sig.name, perk_impl.perk_name_span or perk_impl.loc)
              for sig in tables.perk_impls.omitted_defaults(perk_impl)]
    conflicts = {name for name, _span in given} & set(existing_methods)
    if not conflicts:
        return True

    for name, span in given:
        if name in conflicts:
            existing = existing_methods[name]
            # Relational: the perk method is only a conflict BECAUSE the extension
            # exists. Point at it -- the table already carries its span.
            prev_span = existing.name_span or existing.loc
            prev_file = getattr(existing, "filename", None)
            if prev_span is not None and _stdlib_beside_program(reporter.filename, prev_file):
                diag = er.emit_with(reporter, er.ERR.CE4007, prev_span, filename=prev_file,
                                    method=name, perk=perk_impl.perk_name)
                diag.note_at(f"the implementation of '{perk_impl.perk_name}' gives "
                             f"'{name}' here", span, filename=reporter.filename)
                diag.emit()
                continue
            diag = er.emit_with(reporter, er.ERR.CE4007, span,
                                method=name, perk=perk_impl.perk_name)
            if prev_span is not None:
                diag.note_at(f"extension method '{name}' is defined here", prev_span,
                             filename=prev_file)
            diag.emit()

    return False


def _stdlib_beside_program(impl_file: Optional[str], extension_file: Optional[str]) -> bool:
    """Is the perk implementation in a bundled stdlib module, and the extension method
    outside the stdlib? Then the caret of CE4007 goes to the extension, the declaration
    that the program wrote, and the note to the stdlib."""
    return (impl_file is not None and extension_file is not None
            and source_stdlib_module_of(impl_file) is not None
            and source_stdlib_module_of(extension_file) is None)


def check_perk_default_bodies(validator, perk: PerkDef) -> bool:
    """Check the default bodies of one perk declaration, one time, at the perk (#1476).
    Answers whether a body was checked. A perk that the table does not hold (a refused
    one) is not checked: its refusal is the one fault."""
    defaults = [method.default for method in perk.methods if method.default is not None]
    if not defaults or validator.perk_table.get(perk.name) is not perk:
        return False
    from .templates import check_default_bodies
    check_default_bodies(validator, perk.name, perk.name_span, defaults)
    return True


def refuse_mismatched_methods(tables: 'SymbolTables') -> None:
    """Record each written implementation method that CE4004 or CE0133 refuses, in the
    refusal record of the perk implementations (`declaration_was_refused` reads it).

    The CE4004 or the CE0133 at the implementation is the one diagnostic of the fault: a call of the
    method, direct or in the copy of a generic body that reached it through a constraint,
    adds nothing. The typecheck pass reports CE4004 per unit, after the bodies of the
    unit, so the record is written for the whole program before the first unit. The
    judgment is `_verdict`, the one that reports, and the guards are those of
    `validate_perk_implementation`.
    """
    from sushi_lang.semantics.ast_walk import is_written
    from sushi_lang.semantics.passes.collect.perks import refusal_key
    record = tables.generic_perk_impls
    if record is None:
        return
    blocks = []
    for held in tables.perk_impls.held():
        if held.is_default or not is_written(held.impl):
            continue
        written = [found.method for found in tables.perk_impls.methods_of(
            held.type_name, perk=held.perk_name) if found.held.impl is held.impl]
        blocks.append((held.impl, written, refusal_key(held.impl, held.type_name)))
    for template in record.held():
        blocks.append((template.impl, list(record.template_methods(template)),
                       refusal_key(template.impl, None)))
    for block, written, key in blocks:
        perk_def = tables.perks.by_name.get(block.perk_name)
        if perk_def is None or key is None:
            continue
        for name in _mismatched(block, written, perk_def, tables):
            record.refuse(key, name)


def _mismatched(block: ExtendWithDef, written: list, perk_def: PerkDef,
                tables: 'SymbolTables') -> list:
    """The names of the methods of one written block that CE4004 or CE0133 refuses. None
    when the block misses a method: CE4005 is then its one diagnostic, and no method is
    judged."""
    from sushi_lang.semantics.passes.collect.perks import missing_methods_of
    if missing_methods_of(perk_def, {method.name for method in written}):
        return []
    contracts = {sig.name: sig for sig in perk_def.methods}
    return [method.name for method in written
            if method.name in contracts
            and _verdict(method, contracts[method.name], perk_def, tables,
                         block.target_type)[0] in _REFUSED_AT_CALLS]
