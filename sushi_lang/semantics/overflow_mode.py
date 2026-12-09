"""The overflow mode of a build (`--overflow`, docs/adr/0004-overflow-wrap-default.md)."""
from __future__ import annotations

from enum import Enum


class OverflowMode(Enum):
    """What a checked integer operator does at run time with a result that its type cannot
    hold: `TRAP` stops the program, `WRAP` loses the bits that leave the type.

    `DEFAULT` is the mode of a build with no `--overflow` flag. It is an alias of one
    member, and it is the one place that holds the default.
    """
    TRAP = "trap"
    WRAP = "wrap"
    DEFAULT = WRAP
