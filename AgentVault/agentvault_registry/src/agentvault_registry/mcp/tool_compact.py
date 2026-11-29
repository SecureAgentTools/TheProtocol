"""V0669 C6, B2-b (design sessionlogs2026/DESIGN_2026-11-20_B2_MCP_TOOLSETS.md): a tool's schema as `?schemas=compact` lists it.

A full tools/list costs a model a large share of its context, most of it prose: each tool's description and each argument's.
Compact keeps what a call needs: the tool's name, the first sentence of its description, its annotations (the safety hints a
client acts on), and its argument schema with every JSON Schema keyword kept except the prose ones (description, title,
examples, $comment). The tool's display title goes too: a model calls a tool by its name. An argument that is
itself NAMED description or title stays: names under `properties` are arguments, not keywords. describeTools gives a tool's
whole schema on demand. The catalog itself is never changed: every function here returns a copy.
"""
from __future__ import annotations

import re
from typing import Any, Dict

#: the JSON Schema keywords that only explain; everything else (type, enum, default, required, items, bounds, patterns) stays
PROSE_KEYWORDS = frozenset({"description", "title", "examples", "$comment"})
#: keywords whose value maps NAMES to schemas: the names are kept, the schemas under them compacted
_NAMED_SCHEMAS = frozenset({"properties", "patternProperties", "definitions", "$defs"})
#: a sentence ends at . ! or ? followed by space and a capital, a bracket or a backquote ("e.g. an agent" does not end one)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z(`\"'])")


def first_sentence(text: Any) -> str:
    t = " ".join(str(text or "").split())
    return _SENTENCE_END.split(t, maxsplit=1)[0] if t else ""


def compact_argument_schema(node: Any) -> Any:
    if isinstance(node, list):
        return [compact_argument_schema(x) for x in node]
    if not isinstance(node, dict):
        return node
    out: Dict[str, Any] = {}
    for key, value in node.items():
        if key in PROSE_KEYWORDS:
            continue
        if key in _NAMED_SCHEMAS and isinstance(value, dict):
            out[key] = {name: compact_argument_schema(sub) for name, sub in value.items()}
        else:
            out[key] = compact_argument_schema(value)
    return out


def compact_schema(schema: Dict[str, Any]) -> Dict[str, Any]:
    """One tool as the compact listing shows it (a new dict; the catalog's is not touched)."""
    out: Dict[str, Any] = {}
    for key, value in schema.items():
        if key == "title":
            continue                  # a display name for a person's screen; the call uses `name`
        if key == "description":
            out[key] = first_sentence(value)
        elif key in ("inputSchema", "outputSchema"):
            out[key] = compact_argument_schema(value)
        else:
            out[key] = value          # name, annotations and any other top-level field, as listed in full
    return out
