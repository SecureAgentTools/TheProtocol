#!/usr/bin/env python3
"""V0685 85-FL: read-only check that no registry charges a fee its limits do not hold.

Reads the PUBLIC registry card of each node (GET /.well-known/registry-card.json, nothing else, no credential) and
compares what the card says the registry CHARGES (fees.intra_registry: base_rate_percent, max_rate_percent,
velocity_scaling_factor, destination) and what its policy DECLARES (policy.declared_params: the same settings read
from the stored document) with the fee limits of core/base_network_params.fee_limits (the module is loaded by file
path from the tree this script sits in: standard library only, so it runs on the host before a roll).

The limits it holds every node to are the NETWORK's (a federated registry, the genesis included, and an operator whose
frame states nothing: every production node and every sandbox node today). A node whose card says
capabilities.federation_enabled false is a standalone registry: it has no fee limits, and is reported as such.

Exit status: 0 every node read and equal to its limits; 1 at least one node's charged or declared numbers differ
from the limits (a release must STOP before the roll: the order that adds the limits must change no rate a production
registry charges today); 2 a card could not be read or has no fee block (the check cannot say: it is not a pass).

  python3 scripts/check_fee_limits.py                 all thirteen nodes
  python3 scripts/check_fee_limits.py --only eu,asia  named nodes
  python3 scripts/check_fee_limits.py --json          the readings as JSON
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import pathlib
import sys
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

HERE = pathlib.Path(__file__).resolve()
LIMITS_MODULE = HERE.parents[1] / "src" / "agentvault_registry" / "core" / "base_network_params.py"

# node: base URL. The eight production registries, then the sandbox nodes (sandbox-g is gone since 2026-12-11).
PRODUCTION = {
    "eu": "https://eu.theprotocol.cloud",
    "asia": "https://asia.theprotocol.cloud",
    "rosa": "https://rosa.theprotocol.cloud",
    "nila": "https://nila.theprotocol.cloud",
    "amsterdam": "https://amsterdam.op.theprotocol.cloud",
    "lisbon": "https://lisbon.op.theprotocol.cloud",
    "shenzhen": "https://shenzhen.op.theprotocol.cloud",
    "hochiminh": "https://hochiminh.op.theprotocol.cloud",
}
SANDBOX = {
    "sbx-alpha": "https://sandbox-a.theprotocol.cloud",
    "sbx-beta": "https://sandbox-b.theprotocol.cloud",
    "sandbox-r": "https://sandbox-r.theprotocol.cloud",
    "sbx-alpha-op": "https://sbxalphaop.op.theprotocol.cloud",
    "sbx-beta-op": "https://sbxbetaop.op.theprotocol.cloud",
}
NODES: Dict[str, str] = {**PRODUCTION, **SANDBOX}

FIELDS = ("base_rate_percent", "max_rate_percent", "velocity_scaling_factor", "destination")


def load_limits_module():
    """core/base_network_params.py by file path (it imports the standard library only)."""
    spec = importlib.util.spec_from_file_location("av_base_network_params", LIMITS_MODULE)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod        # a dataclass resolves its own module through sys.modules
    spec.loader.exec_module(mod)
    return mod


def fetch_card(base_url: str, timeout: float = 25.0) -> Dict[str, Any]:
    req = urllib.request.Request(base_url.rstrip("/") + "/.well-known/registry-card.json",
                                 headers={"Accept": "application/json", "User-Agent": "fee-limits-check/1"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:      # noqa: S310 - https URLs from the table above
        return json.loads(resp.read().decode("utf-8"))


def card_numbers(card: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """(charged, declared): the fee numbers the card says the registry charges, and the policy declares."""
    fees = card.get("fees") if isinstance(card.get("fees"), dict) else {}
    intra = fees.get("intra_registry") if isinstance(fees.get("intra_registry"), dict) else {}
    charged = {f: intra[f] for f in FIELDS if f in intra}
    policy = card.get("policy") if isinstance(card.get("policy"), dict) else {}
    declared_all = policy.get("declared_params") if isinstance(policy.get("declared_params"), dict) else {}
    declared: Dict[str, Any] = {}
    for f in FIELDS:
        entry = declared_all.get("transaction_fees." + f)
        if isinstance(entry, dict) and "value" in entry:
            declared[f] = entry["value"]
    return charged, declared


def judge(card: Dict[str, Any], mod) -> Dict[str, Any]:
    """One node's reading against the network's fee limits (what a federated registry is held to)."""
    caps = card.get("capabilities") if isinstance(card.get("capabilities"), dict) else {}
    standalone = caps.get("federation_enabled") is False
    limits = mod.fee_limits({"FEDERATION_ENABLED": "false"} if standalone else {"FEDERATION_ENABLED": "true"})
    charged, declared = card_numbers(card)
    out: Dict[str, Any] = {"kind": limits.kind, "charged": charged, "declared": declared, "differs": [], "unread": []}
    if not charged:
        out["unread"].append("fees.intra_registry")
    else:
        # V0688 87-FU: a card that states some of the charged numbers and not the others is not a pass: each limited setting it leaves out is unread
        for f in FIELDS:
            path = "transaction_fees." + f
            if f not in charged and (path in limits.locked or path in limits.bounded):
                out["unread"].append("fees.intra_registry." + f)
    for source, nums in (("charged", charged), ("declared", declared)):
        for f in FIELDS:
            path = "transaction_fees." + f
            if path not in limits.locked or f not in nums:
                continue
            if not mod.same_as_locked(nums[f], limits.locked[path]):
                out["differs"].append({"source": source, "setting": path, "number": nums[f], "limit": limits.locked[path]})
    return out


def run(nodes: Dict[str, str], mod=None, fetch=fetch_card) -> Tuple[int, List[Dict[str, Any]]]:
    mod = mod or load_limits_module()
    rows: List[Dict[str, Any]] = []
    for name, url in nodes.items():
        row: Dict[str, Any] = {"node": name, "url": url}
        try:
            row.update(judge(fetch(url), mod))
        except (urllib.error.URLError, OSError, ValueError) as e:
            row.update({"kind": None, "charged": {}, "declared": {}, "differs": [], "unread": [f"card not read: {e}"]})
        rows.append(row)
    if any(r["differs"] for r in rows):
        return 1, rows
    if any(r["unread"] for r in rows):
        return 2, rows
    return 0, rows


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--only", help="comma-separated node names (default: all of " + ", ".join(NODES) + ")")
    ap.add_argument("--json", action="store_true", help="print the readings as JSON")
    args = ap.parse_args(argv)
    nodes = NODES
    if args.only:
        want = [n.strip() for n in args.only.split(",") if n.strip()]
        unknown = [n for n in want if n not in NODES]
        if unknown:
            print("unknown node(s): " + ", ".join(unknown), file=sys.stderr)
            return 2
        nodes = {n: NODES[n] for n in want}
    code, rows = run(nodes)
    if args.json:
        print(json.dumps({"exit": code, "nodes": rows}, indent=1))
        return code
    for r in rows:
        c = r["charged"]
        shown = " ".join(f"{f.split('_')[0]}={c.get(f)}" for f in FIELDS) if c else "(no fee block)"
        verdict = "DIFFERS" if r["differs"] else ("UNREAD" if r["unread"] else "equal")
        print(f"{r['node']:<13} {verdict:<8} limits={r['kind']}  charges {shown}")
        for d in r["differs"]:
            print(f"    {d['source']}: {d['setting']} = {d['number']!r}, the limit is {d['limit']!r}")
        for u in r["unread"]:
            print(f"    {u}")
    print({0: "PASS: every node charges and declares exactly its limits",
           1: "STOP: a node charges or declares a number its limits do not hold; a release stops before the roll",
           2: "NOT A PASS: a card could not be read or has no fee block"}[code])
    return code


if __name__ == "__main__":
    sys.exit(main())
