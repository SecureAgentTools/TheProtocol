"""89-OP: the values a new operator's set-up writes into SQL text, and the one shape they must have.

Both sides of a set-up read this: the registry, before it sets anything up, and the host work (host_work.py), which
runs in a container of its own with no database URL and no API key. So this module imports the standard library only.
"""
from __future__ import annotations

import re
from typing import Any, List, Mapping

# A value that does not fit is refused rather than escaped by hand
SQL_SAFE = re.compile(r"^[A-Za-z0-9 ._:/@+-]{1,200}$")
SQL_SAFE_WORDS = "letters, digits, spaces and . _ : / @ + - only, at most 200"


def unusable_values(values: Mapping[str, Any]) -> List[str]:
    """The names of the values that cannot go into SQL text; names only, never the values."""
    return [name for name, value in values.items() if not SQL_SAFE.match(str(value or ""))]
