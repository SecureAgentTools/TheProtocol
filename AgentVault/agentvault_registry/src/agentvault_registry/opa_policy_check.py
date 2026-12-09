"""Does this registry's OPA sidecar hold every policy the registry asks it? (V0676 76-OP)

An OPA sidecar answers only the modules it loaded: `opa run --server` never re-reads its policy directory, and a roll that ships a registry
asking a new policy path (V0671's agentvault/audit/allow) changed no running frame's directory. The registry then logs `opa=null
cause=no_result` for that path and, under enforce, decides on Python alone (fail-open): the OPA check of that act is silently absent.

    python -m agentvault_registry.opa_policy_check [--json]

  - the paths: the first argument of every call to the sidecar's client (shadow_check, query_opa; since V0677 77-OI observe_invariant and
    observe_invariant_later) in this registry's own source: never a hand
    list, and never the verifier's rules (layer C evaluates its own policy file with `opa eval`, no sidecar);
  - the sidecar's: GET /v1/policies through the registry's own client (its SVID, its OPA_URL; the sidecar's system.authz lets the registry read
    it), a path held when a loaded module declares that package and that rule;
  - exit 0 every path held, 1 a path missing (named), 2 NOT MEASURED (OPA switched off here, the sidecar did not answer, or refused the read):
    never "held" for a sidecar it could not read.
"""
from __future__ import annotations

import ast
import asyncio
import functools
import json
import pathlib
import sys
from typing import Any, Dict, List, Optional, Set, Tuple

from . import opa_client

PACKAGE = pathlib.Path(__file__).resolve().parent
CLIENT_CALLS = ("shadow_check", "query_opa", "observe_invariant", "observe_invariant_later")   # V0677 77-OI: the shadow invariants too
_SKIP_PARTS = {"tests", "api_tests", "__pycache__"}


@functools.lru_cache(maxsize=4)
def _client_policy_paths(root: pathlib.Path) -> Tuple[str, ...]:
    paths: Set[str] = set()
    for p in root.rglob("*.py"):
        if _SKIP_PARTS.intersection(p.relative_to(root).parts):
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        if not any(f"{c}(" in text for c in CLIENT_CALLS):     # parse only a file that can call the client
            continue
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not node.args:
                continue
            f = node.func
            name = f.attr if isinstance(f, ast.Attribute) else (f.id if isinstance(f, ast.Name) else None)
            first = node.args[0]
            if name in CLIENT_CALLS and isinstance(first, ast.Constant) and isinstance(first.value, str) and first.value.strip("/"):
                paths.add(first.value.strip("/"))
    return tuple(sorted(paths))


def client_policy_paths(root: pathlib.Path = PACKAGE) -> List[str]:
    """Every policy path this registry's code asks its sidecar: the literal first argument of a call to shadow_check or query_opa."""
    return list(_client_policy_paths(root))


def _rule_name(head: Dict[str, Any]) -> Optional[str]:
    """A rule's name in either head shape OPA answers: {"name": ...} or {"ref": [{"value": ...}, ...]}."""
    if head.get("name"):
        return str(head["name"])
    ref = head.get("ref") or []
    if ref and isinstance(ref[0], dict) and ref[0].get("value"):
        return str(ref[0]["value"])
    return None


def held_policy_paths(body: Dict[str, Any]) -> Tuple[Set[str], List[str]]:
    """(the slash paths the loaded modules define, the packages loaded) from GET /v1/policies."""
    held: Set[str] = set()
    packages: Set[str] = set()
    for module in (body or {}).get("result") or []:
        tree = module.get("ast") or {}
        terms = [str(t.get("value")) for t in (tree.get("package") or {}).get("path") or [] if isinstance(t, dict)]
        pkg = [t for t in terms[1:]] if terms and terms[0] == "data" else terms
        if not pkg:
            continue
        packages.add(".".join(pkg))
        for rule in tree.get("rules") or []:
            name = _rule_name(rule.get("head") or {})
            if name:
                held.add("/".join(pkg + [name]))
    return held, sorted(packages)


async def check() -> Dict[str, Any]:
    """The verdict for this registry's sidecar: held, missing, or not_measured (with the reason)."""
    asked = client_policy_paths()
    base: Dict[str, Any] = {"asked": asked}
    if not opa_client.opa_enabled():
        return {**base, "status": "not_measured", "reason": "OPA_ENABLED is off here: this registry asks its sidecar nothing"}
    try:
        client = await opa_client.get_client()
        resp = await client.get(f"{opa_client.opa_url()}/v1/policies")
    except Exception as e:  # noqa: BLE001 - an unreadable sidecar is a verdict of its own
        return {**base, "status": "not_measured", "reason": f"the sidecar did not answer ({type(e).__name__})"}
    finally:
        try:
            await opa_client.close_client()
        except Exception:  # noqa: BLE001
            pass
    if resp.status_code != 200:
        return {**base, "status": "not_measured", "reason": f"the sidecar refused the read of its policies (HTTP {resp.status_code})"}
    held, packages = held_policy_paths(resp.json())
    missing = [p for p in asked if p not in held]
    return {**base, "status": "missing" if missing else "held", "held": len(asked) - len(missing), "missing": missing,
            "packages": packages}


async def held_in_process(path: str) -> Dict[str, Any]:
    """Whether the sidecar holds one policy path, read from inside a serving worker (V0682 82-ST, the switch tree's
    probe): the read and the parse check() makes, through the request lease of the process's own client, which it never
    closes (check() closes that client because it runs as a command; a serving worker's requests share it).
    {"status": "held" | "missing" | "not_measured", "reason"?}: never "held" for a sidecar it could not read."""
    if not opa_client.opa_enabled():
        return {"status": "not_measured", "reason": "OPA_ENABLED is off here: this registry asks its sidecar nothing"}
    try:
        async with opa_client._lease() as client:
            resp = await client.get(f"{opa_client.opa_url()}/v1/policies", timeout=opa_client.opa_timeout_seconds())
    except Exception as e:  # noqa: BLE001 - an unreadable sidecar is a verdict of its own
        return {"status": "not_measured", "reason": f"the sidecar did not answer ({type(e).__name__})"}
    if resp.status_code != 200:
        return {"status": "not_measured", "reason": f"the sidecar refused the read of its policies (HTTP {resp.status_code})"}
    try:
        held, _ = held_policy_paths(resp.json())
    except Exception as e:  # noqa: BLE001
        return {"status": "not_measured", "reason": f"the sidecar's answer could not be read ({type(e).__name__})"}
    return {"status": "held" if path in held else "missing"}


def exit_code(result: Dict[str, Any]) -> int:
    return {"held": 0, "missing": 1}.get(result.get("status"), 2)


def verdict_line(result: Dict[str, Any]) -> str:
    n = len(result.get("asked") or [])
    if result.get("status") == "held":
        return f"OPA policies: HELD, the sidecar holds all {n} paths this registry asks"
    if result.get("status") == "missing":
        return (f"OPA policies: MISSING {len(result['missing'])} of {n}: " + ", ".join(result["missing"])
                + f" (the sidecar's packages: {', '.join(result.get('packages') or []) or 'none'})")
    return f"OPA policies: NOT MEASURED: {result.get('reason')}"


def main(argv: Optional[List[str]] = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    result = asyncio.run(check())
    print(json.dumps(result) if "--json" in argv else verdict_line(result))
    return exit_code(result)


if __name__ == "__main__":
    sys.exit(main())
