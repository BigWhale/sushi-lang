"""One answer to "does the compiler already define this method on this type?"."""
from __future__ import annotations

from typing import Any, Callable, Mapping

from sushi_lang.internals import errors as er
from sushi_lang.internals.errors import raise_internal_error
from sushi_lang.semantics.derived_methods import DerivedMethodTable
from sushi_lang.semantics.typesys import ReferenceType, Type


def builtin_method_exists(receiver_type: Type | None, method_name: str,
                          derived_methods: DerivedMethodTable) -> bool:
    """Is `method_name` a compiler-defined method on `receiver_type`?

    The family table answers (#812): a name is built in when a family of
    `METHOD_TYPE_REGISTRY` defines it on this receiver. A perk implementation does not
    change the answer -- it is the sanctioned override, and an extension of a built-in
    name is still CE2097. `derived_methods` is the COMPILATION's auto-derived pair (hash,
    clone) -- one program's `Point` is not another's, however alike the two names look
    (#601).
    """
    if receiver_type is None:
        return False
    if isinstance(receiver_type, ReferenceType):
        receiver_type = receiver_type.referenced_type
    from sushi_lang.semantics.passes.types.method_registry import METHOD_TYPE_REGISTRY
    return METHOD_TYPE_REGISTRY.answers(receiver_type, method_name, derived_methods)


def builtin_method_beats_perk(receiver_type: Type | None, method_name: str,
                              derived_methods: DerivedMethodTable) -> bool:
    """Is `method_name` a compiler-defined method on `receiver_type` that answers BEFORE a
    perk implementation (`MethodFamily.beats_perk`)? Then a perk method of that name
    could never be called (CE2097, #1504). A family that yields to a perk (a derived
    `hash()`, a primitive `to_str()`) is the sanctioned override, and is not asked."""
    if receiver_type is None:
        return False
    if isinstance(receiver_type, ReferenceType):
        receiver_type = receiver_type.referenced_type
    from sushi_lang.semantics.passes.types.method_registry import METHOD_TYPE_REGISTRY
    return METHOD_TYPE_REGISTRY.answers(receiver_type, method_name, derived_methods,
                                        beats_perk=True)


def note_default(diagnostic: Any, default: tuple[str, Any, str | None] | None) -> None:
    """The note of a CE2097 at a default body of a perk that the implementation does not
    write: `default` is (message, span, filename), or None for a written method."""
    if default is not None and default[1] is not None:
        message, span, filename = default
        diagnostic.note_at(message, span, filename)


def reject_builtin_static_shadow(reporter: Any, span: Any, method_name: str, written: str,
                                 owner: str, *, filename: str | None = None,
                                 default: tuple[str, Any, str | None] | None = None) -> None:
    """CE2097 for a user static with the name of a built-in static of its type (#1489).

    The one text for an extension static and a static perk method. `written` is the target
    as the source wrote it, and `owner` the name that the built-in static is filed under.
    `default` is (message, span, filename) of a note at a default body of a perk that the
    implementation does not write.
    """
    diagnostic = er.emit_with(reporter, er.ERR.CE2097, span, filename=filename,
                              name=method_name, type=written)
    diagnostic.note(f"'{owner}.{method_name}()' is a built-in static")
    note_default(diagnostic, default)
    diagnostic.help("a built-in static is always chosen first, so this one could never be "
                    "called -- rename it").emit()


def reject_builtin_miscount(reporter: Any, loc: Any, method: str, given: int, callee: str,
                            arity: Mapping[str, int | tuple[int, ...]]) -> bool:
    """CE2009: a built-in method or static took the wrong number of arguments.

    `arity` is the family's table (`MethodFamily.arity`); a name it does not hold is
    measured elsewhere. A name with two rows holds the two counts, and either fits.
    `callee` is the name the text shows; `given` is the written count. Answers whether it
    reported.
    """
    expected = arity.get(method)
    if expected is None:
        return False
    counts = expected if isinstance(expected, tuple) else (expected,)
    if given in counts:
        return False
    er.emit(reporter, er.ERR.CE2009, loc, name=callee,
            expected=" or ".join(str(count) for count in counts), got=given)
    return True


def derived_method(target_type: Type, *, name: str, kind: str, return_type: Type,
                   factory_getter: Callable[[str], Any], ice: Any) -> Any:
    """The auto-derived zero-argument method (`hash`, `clone`) of a type, to register.

    The emitter is LAZY: the backend deposits its factory for `kind` at import time, and
    semantics may not import the backend, so the factory is found at the first emission.
    A missing factory is the internal error `ice`. The count is the derived family's row
    (`MethodFamily.arity`), so the method carries no validator.
    """
    def emit(codegen, args, receiver_value, receiver_type):
        factory = factory_getter(kind)
        if factory is None:
            raise_internal_error(ice.code, kind=kind)
        return factory(target_type)(codegen, args, receiver_value, receiver_type)

    from sushi_lang.sushi_stdlib.src.common import BuiltinMethod
    return BuiltinMethod(
        name=name,
        return_type=return_type,
        description=f"Auto-derived {name} for {kind} {target_type}",
        llvm_emitter=emit,
    )
