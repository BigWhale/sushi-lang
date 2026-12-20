"""The pytest layer never writes the per-user tree of the developer, `~/.sushi`."""
from __future__ import annotations

from pathlib import Path

from sushi_lang.internals.user_cache import sushi_home


def test_sushi_home_is_not_the_real_home():
    assert sushi_home() != Path.home() / ".sushi"
