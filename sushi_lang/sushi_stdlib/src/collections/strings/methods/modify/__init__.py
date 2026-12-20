"""String Modification Operations"""

from .replace import emit_string_replace
from .trim import emit_string_strip_prefix, emit_string_strip_suffix

__all__ = [
    'emit_string_replace',
    'emit_string_strip_prefix',
    'emit_string_strip_suffix',
]
