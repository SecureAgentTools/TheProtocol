"""V0691 90-SM C16: what a saved table writes into a cell (DESIGN_90SM.md). A spreadsheet reads a cell that begins with
one of these as a formula, and titles, notes and names are other people's words: such a text gets a leading apostrophe.
A plain number stays a number. The console's shared writer (components/common/csvExport.ts) has the same rule."""
from __future__ import annotations

import re
from typing import Any

_STARTS = ("=", "+", "-", "@", "\t", "\r")
_PLAIN_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")


def text_cell(value: Any) -> Any:
    """`value` as a cell: a text a spreadsheet would run is kept as text, anything else is as it was."""
    if isinstance(value, str) and value.startswith(_STARTS) and not _PLAIN_NUMBER.fullmatch(value):
        return "'" + value
    return value
