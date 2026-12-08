"""Struct definition collection."""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple, TYPE_CHECKING

from sushi_lang.internals.report import Reporter, Span
from sushi_lang.internals import errors as er
from sushi_lang.internals.errors import ERR
from sushi_lang.semantics.ast import StructDef, Program
from sushi_lang.semantics.passes.collect.unit_names import RefusedDeclarations
from sushi_lang.semantics.typesys import Type, StructType
from sushi_lang.semantics.generics.types import GenericStructType

from sushi_lang.semantics.visibility import (
    VisibilityTable,
    library_clash_for_type_name,
    record_declaration,
    reject_library_clash,
)

if TYPE_CHECKING:
    from .dont_panic import MarkerGate
    from .enums import EnumTable, GenericEnumTable

from .utils import (
    extract_type_param_names, note_first_declaration, reject_duplicate_type_name,
    reject_reference_in, reject_type_pack_param, type_name_rules)


@dataclass
class StructTable:
    """Table of struct types collected by the collect pass."""
    by_name: Dict[str, StructType] = field(default_factory=dict)
    order: List[str] = field(default_factory=list)
    # Where each name was declared. A StructType is a frozen semantic type and has
    # no business carrying a source span, but a duplicate-declaration error needs to
    # point at the original -- so the TABLE remembers. A name that is here but not in
    # `spans` was predefined by the compiler.
    spans: Dict[str, Optional[Span]] = field(default_factory=dict)
    # The unit each span is in, keyed alike: a duplicate is reported while ANOTHER
    # unit is being collected, so the note has to name this file (#473).
    files: Dict[str, Optional[str]] = field(default_factory=dict)
    # True only for the overlay of a template check (#1070): an instance over an OPAQUE
    # type parameter is a type there. A program table never holds one (CE0148).
    admits_opaque: bool = False


@dataclass
class GenericStructTable:
    """Table of generic struct types collected by the collect pass."""
    by_name: Dict[str, GenericStructType] = field(default_factory=dict)
    order: List[str] = field(default_factory=list)
    spans: Dict[str, Optional[Span]] = field(default_factory=dict)
    # The unit each span is in, keyed alike: a duplicate is reported while ANOTHER
    # unit is being collected, so the note has to name this file (#473).
    files: Dict[str, Optional[str]] = field(default_factory=dict)


class StructCollector:
    """Collector for struct definitions."""

    def __init__(
        self,
        reporter: Reporter,
        structs: StructTable,
        generic_structs: GenericStructTable,
        enums: 'EnumTable',
        generic_enums: 'GenericEnumTable',
    ) -> None:
        """Initialize struct collector."""
        self.r = reporter
        # The unit being collected. This pass shares one reporter across every
        # unit, so a record it stores has to remember its own file (#473).
        self.current_unit_file: Optional[str] = None
        self.current_unit_name: Optional[str] = None
        self.refused = RefusedDeclarations()
        self.library_units: Set[str] = set()
        # The names this collector refused with CE3011 (#814): the analyzer stops on them.
        self.refused_library_types: list[str] = []
        # The names whose type-parameter list holds a type pack (CE0115). No copy of
        # one can be cut, so the analysis stops after the collect pass.
        self.refused_pack_types: list[str] = []
        self.visibility: Optional[VisibilityTable] = None
        # What the unit may do that only the stdlib may do (`MarkerGate.stdlib`): mark a
        # struct `opaque`. With None, nothing judges the marker.
        self.marker_gate: Optional['MarkerGate'] = None
        self.structs = structs
        self.generic_structs = generic_structs
        self.enums = enums
        self.generic_enums = generic_enums

    def _reject_library_clash(self, name: str, name_span: Optional[Span]) -> bool:
        """CE3011 when a library already took this name. True when it was refused."""
        clash = library_clash_for_type_name(
            self.visibility, name,
            current_unit=self.current_unit_name, library_units=self.library_units)
        if clash is None or clash.is_public:
            return False  # A public library type stays the plain duplicate (CE0004).
        reject_library_clash(self.r, clash, name_span, kind="struct", name=name,
                             filename=self.current_unit_file)
        self.refused_library_types.append(name)
        return True

    def collect(self, root: Program) -> None:
        """Collect all struct definitions from program AST."""
        structs = root.structs
        if isinstance(structs, list):
            for struct in structs:
                if isinstance(struct, StructDef) and self.refused.admits(struct):
                    self._collect_struct_def(struct)

    def register_predefined_structs(self) -> None:
        """Register stdlib-provided structs that are built into the language."""
        from sushi_lang.semantics.typesys import BuiltinType

        # Datagram - what one recv_from() answers with. It is a predefined
        # struct rather than a <net/udp> one because the .bc layer builds it,
        # and a .bc module cannot name a Sushi-source type. An unconnected
        # datagram socket has no getpeername, so the sender exists only at the
        # instant the datagram arrives and has to ride along with the bytes.
        from sushi_lang.semantics.typesys import DynamicArrayType
        datagram = StructType(
            name="Datagram",
            fields=(
                ("data", DynamicArrayType(BuiltinType.U8)),
                ("peer_ip", BuiltinType.STRING),
                ("peer_port", BuiltinType.I32),
            ),
        )
        if "Datagram" not in self.structs.by_name:
            self.structs.order.append("Datagram")
            self.structs.by_name["Datagram"] = datagram

    def _judge_opaque(self, struct: StructDef) -> None:
        """CE3024 for an `opaque` marker in a unit that may not use the stdlib internals.
        The refused marker is dropped, so no use of the struct hears CE3025 too."""
        gate = self.marker_gate
        if struct.opaque_span is None or gate is None or gate.stdlib:
            return
        er.emit(self.r, ERR.CE3024, struct.opaque_span)
        struct.opaque_span = None

    def _collect_struct_def(self, struct: StructDef) -> None:
        """Collect struct definition and create StructType or GenericStructType."""
        name = struct.name
        if not isinstance(name, str):
            return

        name_span: Optional[Span] = struct.name_span or struct.loc
        self._judge_opaque(struct)
        record_declaration(self.visibility, "struct", struct,
                           unit_name=self.current_unit_name,
                           filename=self.current_unit_file)

        type_params_raw = struct.type_params
        type_params: Optional[List[str]] = extract_type_param_names(type_params_raw)

        if reject_duplicate_type_name(self.r, "struct", name, name_span, type_name_rules(
            "struct", structs=self.structs, generic_structs=self.generic_structs,
            enums=self.enums, generic_enums=self.generic_enums,
        ), library_clash=self._reject_library_clash, generic=bool(type_params)):
            return

        if reject_type_pack_param(self.r, type_params_raw, name_span, "a struct"):
            self.refused_pack_types.append(name)

        fields_list: List[Tuple[str, Type]] = []
        field_spans: Dict[str, Optional[Span]] = {}

        struct_fields = struct.fields
        for field_node in struct_fields:
            field_name = field_node.name
            field_type = field_node.ty
            field_loc = field_node.loc

            if not isinstance(field_name, str):
                continue

            if field_name in field_spans:
                note_first_declaration(
                    er.emit_with(self.r, ERR.CE0005, field_loc,
                                 name=field_name, struct_name=name),
                    field_spans, field_name,
                    what="first declared here",
                ).emit()
                continue

            if field_type is None:
                er.emit(self.r, ERR.CE0104, field_loc, name=f"field '{field_name}'")
                continue

            # A reference field has no semantics, and reading one is an internal error
            # (CE2415, #315). Reported, then KEPT: dropping it makes every construction
            # report a spurious CE2027 about a field the user did write, and the report
            # already stops the compile before codegen.
            reject_reference_in(self.r, field_type, field_loc, ERR.CE2415)

            # NOTE: Field types may be TypeParameter instances (e.g., T, U) for generic structs
            # These will be resolved during monomorphization
            field_spans[field_name] = field_loc
            fields_list.append((field_name, field_type))

        if type_params and len(type_params) > 0:

            type_param_instances = tuple(type_params_raw)

            generic_struct = GenericStructType(
                name=name,
                type_params=type_param_instances,
                fields=tuple(fields_list)
            )

            self.generic_structs.order.append(name)
            self.generic_structs.by_name[name] = generic_struct
            self.generic_structs.spans[name] = name_span
            self.generic_structs.files[name] = self.current_unit_file
        else:
            struct_type = StructType(
                name=name,
                fields=tuple(fields_list)
            )

            self.structs.order.append(name)
            self.structs.by_name[name] = struct_type
            self.structs.spans[name] = name_span
            self.structs.files[name] = self.current_unit_file

            # Hash registration is deferred to the derive pass (passes/derive.py), which runs
            # after the resolve pass resolved every type and the monomorphize pass made every
            # generic concrete.
            # before we attempt to register hash methods
