"""Minimal `.env` loader for the real-API configuration (no extra dependency).

Only `LLM_*` variables are read, variables that are already set in the environment win, and values are never printed
or logged: the loader returns the names it set, nothing else.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

_LINE = re.compile(r"^(?:export\s+)?(LLM_[A-Z0-9_]*)\s*=\s*(.*)$")


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def load_dotenv(path: Path) -> list[str]:
    """Set missing `LLM_*` variables from `path`. Returns the names that were set (never the values)."""
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    loaded = []
    for line in lines:
        match = _LINE.match(line.strip())
        if not match or line.lstrip().startswith("#"):
            continue
        name, value = match.group(1), _unquote(match.group(2))
        if value and name not in os.environ:
            os.environ[name] = value
            loaded.append(name)
    return loaded
