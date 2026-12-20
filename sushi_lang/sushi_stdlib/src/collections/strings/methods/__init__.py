"""User-facing string methods compiled into stdlib .bc file."""

from .basic import (
    emit_string_size,
    emit_string_len,
    emit_string_concat,
    emit_string_append,
)
from .slice import (
    emit_string_get,
)
from .trim import (
    emit_string_trim,
    emit_string_tleft,
    emit_string_tright,
)
from .modify import (
    emit_string_strip_prefix,
    emit_string_strip_suffix,
)

__all__ = [
    'emit_string_size',
    'emit_string_len',
    'emit_string_concat',
    'emit_string_append',
    'emit_string_get',
    'emit_string_trim',
    'emit_string_tleft',
    'emit_string_tright',
    'emit_string_strip_prefix',
    'emit_string_strip_suffix',
]
