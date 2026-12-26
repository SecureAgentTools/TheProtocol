"""What each registry the MCP tester can reach IS, read from what it publishes, and which suites fit it (V0677 77-RT).

The tester had one fixed target and refused it by its host name (`_is_sandbox_target`: a substring of API_TEST_TARGET_URL). A run now names
a flow AND a target, and a target is offered, and accepted server-side, only where the suite's declared needs meet what the target is:

  sandbox     PROVEN, never guessed: the registry's network licence (its card's federation.licence: the certificate and its chain) verifies to a
              genesis this console's operator names as a TEST genesis (MCP_TESTER_TEST_GENESIS, trust domains, comma separated); the test
              genesis itself is proven by its own self-signed certificate. A registry licensed by any other genesis, or by none, is not sandbox,
              and nothing is offered on it. (A signed `identity.environment` on the card is the registry card's design 7; until it ships the
              licence is the proof.)
  regulator   the licence it presents carries the regulator role (roles.regulator, signed by its genesis) AND the registry says it holds the
              role (public registry-config regulator_role_enabled true: the switch and the claim).
  kind        frame or operator (the card's tier), and an operator's parent frame where the federation view names one.

The candidates (`candidate_entries`): the target this console is configured with (API_TEST_TARGET_URL), this registry, any further addresses
its operator names (MCP_TESTER_TARGETS, comma separated), and its federation peers. Each is read at the address it is dialed at.
V0680 80-MT: a console that is not its own target (EU's, beside Sandbox Alpha) has production's peers, so a suite that needs a sandbox pair
found none. When the configured target is a proven sandbox frame, its OWN federation registries (its public registry-config `peers`, the
manifest the console reads for itself) are read too (`target_peer_entries`), each through the same sandbox gate; one that is not
proven sandbox is never kept, whatever the target lists. They count for a pair's fit ONLY: `offered()` leaves them out of what the console
offers and of what a run may name, so the console offers exactly what it offered before (a sandbox registry the target federates with may
hold data a run must never write to, and widening what the tester can target is a separate decision).
Never raises into a request: an unreachable or unreadable registry is listed with the reason and offered nothing.
"""
from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple

from ..core.federation_view import key_of, role_of
from . import federation_licence as fl

TEST_GENESIS_ENV = "MCP_TESTER_TEST_GENESIS"
EXTRA_TARGETS_ENV = "MCP_TESTER_TARGETS"
# with the test genesis' root verified first: "unverified" then means the chain and the dates verified and only the issuer's list was not
# read (the tester reads none), never that the root failed (evaluate() answers "unverified" for that too, so the root is checked here)
PROVEN_STATES = ("genesis", "licensed", "unverified")


def test_genesis_domains() -> List[str]:
    """The trust domains this console's operator names as test geneses."""
    return [fl.normalize_trust_domain(x) for x in (os.getenv(TEST_GENESIS_ENV) or "").split(",") if x.strip()]


def extra_target_urls() -> List[str]:
    return [x.strip().rstrip("/") for x in (os.getenv(EXTRA_TARGETS_ENV) or "").split(",") if x.strip()]


@dataclass
class Target:
    key: str
    name: str
    url: str                                # the address this console dials (and read the card at)
    trust_domain: Optional[str]
    kind: str                               # frame | operator | unknown
    source: str = "peer"                    # configured | self | extra | peer | target-peer (V0680 80-MT: a pair's fit only, never offered)
    parent: Optional[str] = None
    sandbox: bool = False
    sandbox_why: str = ""
    regulator: bool = False
    regulator_why: str = ""
    treaty: bool = False                    # V0687 87-TS: its network holds an active treaty with a root this console names as a test root
    treaty_why: str = ""
    reachable: bool = True
    operators: List[str] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _licence(card: Dict[str, Any]) -> Dict[str, Any]:
    fed = card.get("federation") if isinstance(card.get("federation"), dict) else {}
    lic = fed.get("licence") if isinstance(fed.get("licence"), dict) else {}
    return lic


def sandbox_proof(card: Dict[str, Any], roots: Dict[str, str]) -> Tuple[bool, str]:
    """(proven, why) for one registry's card against the test geneses' roots ({trust domain: the genesis certificate JWS})."""
    if not roots:
        return False, f"this console names no test genesis it could read ({TEST_GENESIS_ENV}), so no registry is proven sandbox"
    ident = card.get("identity") if isinstance(card.get("identity"), dict) else {}
    td = fl.normalize_trust_domain(ident.get("trust_domain"))
    lic = _licence(card)
    cert, chain = lic.get("certificate"), [c for c in (lic.get("chain") or []) if isinstance(c, str)]
    if not cert:
        return False, "its card presents no network licence"
    try:
        presented = fl.load_cert(cert)
    except ValueError as e:
        return False, f"its licence cannot be read ({e})"
    reasons = []
    for gtd, root_jws in roots.items():
        if td == gtd:                       # the test genesis itself (or an operator riding it): its certificate is the root
            root, why = fl.verify_root(cert, genesis_td=gtd)
            if root is not None and root.hash == fl.licence_hash(root_jws):
                return True, f"it is on the test genesis {gtd} (its self-signed certificate verifies)"
            reasons.append(f"{gtd}: {why or 'not the genesis certificate the test genesis publishes'}")
            continue
        root, why = fl.verify_root(root_jws, genesis_td=gtd)
        if root is None:
            reasons.append(f"{gtd}: its own certificate does not verify ({why})")
            continue
        if presented.type == "genesis":
            reasons.append(f"it is the genesis of its own network ({presented.sub_td}), not of the test network {gtd}")
            continue
        if presented.iss_td != gtd:
            reasons.append(f"its licence was issued by {presented.iss_td or 'nobody named'}, not by the test genesis {gtd}")
            continue
        v = fl.evaluate(cert, chain, expect_trust_domain=td or "", root_jws=root_jws, genesis_td=gtd)
        if v.state in PROVEN_STATES:
            return True, f"its licence verifies to the test genesis {gtd} ({v.state})"
        reasons.append(f"{gtd}: {v.reason or v.state}")
    return False, "its licence does not verify to a test genesis: " + "; ".join(reasons)


def regulator_proof(card: Dict[str, Any], config: Optional[Dict[str, Any]]) -> Tuple[bool, str]:
    """(is a regulator frame, why): the signed licence carries the regulator role and the registry says it holds it."""
    cert = _licence(card).get("certificate")
    role = None
    if cert:
        try:
            role = (fl.load_cert(cert).payload.get("roles") or {}).get("regulator")
        except ValueError:
            role = None
    if not role:
        return False, "its licence carries no regulator role"
    if not (config or {}).get("regulator_role_enabled"):
        return False, "its licence carries the regulator role, but it does not hold the role (regulator_role_enabled is not true)"
    return True, "its licence carries the regulator role and it holds it"


def treaty_proof(card: Dict[str, Any], roots: Iterable[str]) -> Tuple[bool, str]:
    """V0687 87-TS: (holds an active treaty with a test root, why), read from the registry's own card (the treaty suite's own rule)."""
    from ..api_tests.federation_suite.treaty import relation as treaty_relation
    return treaty_relation.treaty_with_test_root(card, [fl.normalize_trust_domain(r) or r for r in roots])


def _kind(card: Dict[str, Any], hinted: Optional[str]) -> str:
    """The card's signed tier first (the federation view's rule), then what the candidate list said."""
    return role_of(str(((card.get("identity") or {}).get("tier")) or "")) or (hinted if hinted in ("frame", "operator") else "unknown")


def classify(entry: Dict[str, Any], card: Optional[Dict[str, Any]], config: Optional[Dict[str, Any]], roots: Dict[str, str],
             unreachable_why: str = "") -> Target:
    """One candidate ({url, source, role?, parent?, key?}), classified from its card and its public config (both already fetched)."""
    ident = (card or {}).get("identity") if isinstance((card or {}).get("identity"), dict) else {}
    name = str(ident.get("registry_name") or entry.get("name") or entry.get("url") or "")
    t = Target(key=key_of(entry.get("key") or name), name=str(ident.get("display_name") or name),
               url=str(entry.get("url") or "").rstrip("/"), trust_domain=(fl.normalize_trust_domain(ident.get("trust_domain")) or None),
               kind=_kind(card or {}, entry.get("role")), source=str(entry.get("source") or "peer"), parent=entry.get("parent"))
    if card is None:
        t.reachable = False
        t.sandbox_why = t.regulator_why = t.treaty_why = unreachable_why or "its card could not be read"
        return t
    t.sandbox, t.sandbox_why = sandbox_proof(card, roots)
    t.regulator, t.regulator_why = regulator_proof(card, config)
    t.treaty, t.treaty_why = treaty_proof(card, roots)
    return t


def with_operators(targets: List[Target]) -> List[Target]:
    """Each frame names the operators whose parent it is; an operator no list named a parent for rides the frame of its trust domain."""
    by_key = {t.key: t for t in targets}
    frame_by_td = {t.trust_domain: t.key for t in targets if t.kind == "frame" and t.trust_domain}
    for t in targets:
        if t.kind == "operator" and not t.parent and t.trust_domain in frame_by_td:
            t.parent = frame_by_td[t.trust_domain]
    for t in targets:
        if t.kind == "operator" and t.parent in by_key:
            by_key[t.parent].operators.append(t.key)
    return targets


# ── the suites' declared needs, and whether a target meets them ─────────────────────────────────────────────────────
NEEDS_SENTENCE = {
    "sandbox": "a registry proven sandbox (its licence verifies to a test genesis)",
    "sandbox-frame": "a frame proven sandbox (the suite reaches the frame's operators from it)",
    "sandbox-pair": "a sandbox frame with a second sandbox frame beside it",
    "regulator": "a sandbox frame that is a regulator frame (its licence carries the regulator role, and it holds the role)",
    "treaty-pair": "a sandbox frame whose network holds an active treaty with a network whose root this console names as a test root",
}


def fits(needs: str, target: Target, everyone: Iterable[Target]) -> Tuple[bool, str]:
    """(fits, the reason it does not) for one suite's needs and one target. Nothing is offered on a target not proven sandbox."""
    label = target.name or target.key
    if not target.reachable:
        return False, f"{label} could not be read: {target.sandbox_why}"
    if not target.sandbox:
        return False, f"{label} is not proven sandbox: {target.sandbox_why}"
    if needs == "sandbox":
        return True, ""
    if needs in ("sandbox-frame", "sandbox-pair", "regulator", "treaty-pair") and target.kind != "frame":
        kind = {"operator": "a cloud operator"}.get(target.kind, f"of an unknown kind ({target.kind})")
        return False, f"{label} is {kind}; this suite runs on a frame"
    if needs == "sandbox-frame":
        return True, ""
    if needs == "sandbox-pair":
        if not any(t.key != target.key and t.kind == "frame" and t.sandbox for t in everyone):
            return False, f"no second sandbox frame is listed beside {label}"
        return True, ""
    if needs == "treaty-pair":
        if not target.treaty:
            return False, f"{label} has no treaty with a test root: {target.treaty_why}"
        return True, ""
    if needs == "regulator":
        if not target.regulator:
            return False, f"{label} is not a regulator frame: {target.regulator_why}"
        return True, ""
    return False, f"this suite declares a need the tester does not know ({needs!r})"


# ── reading what each candidate publishes ────────────────────────────────────────────────────────────────────────────
async def _get_json(client, url: str) -> Tuple[Optional[Dict[str, Any]], str]:
    try:
        r = await client.get(url)
    except Exception as e:  # noqa: BLE001 - an unreachable registry is listed with its reason
        return None, f"{url} did not answer ({type(e).__name__})"
    if r.status_code != 200:
        return None, f"{url} answered HTTP {r.status_code}"
    try:
        body = r.json()
    except ValueError:
        return None, f"{url} did not answer JSON"
    return (body if isinstance(body, dict) else None), ("" if isinstance(body, dict) else f"{url} answered no object")


def candidate_entries(configured: str, self_entry: Optional[Dict[str, Any]], peers: Iterable[Dict[str, Any]],
                      targets_itself: bool) -> List[Dict[str, Any]]:
    """The candidates in the order they win a tie (the first address read for a registry is kept): the configured target, this registry,
    the operator's further addresses, then the federation peers (dialed at their public address)."""
    out: List[Dict[str, Any]] = []
    if configured:
        out.append({"url": configured.rstrip("/"), "source": "configured",
                    **({"role": (self_entry or {}).get("role")} if targets_itself and self_entry else {})})
    if self_entry and not targets_itself and self_entry.get("public_url"):
        out.append({"url": str(self_entry["public_url"]).rstrip("/"), "source": "self", "role": self_entry.get("role")})
    for u in extra_target_urls():
        out.append({"url": u, "source": "extra"})
    for p in peers or []:
        if p.get("public_url"):
            out.append({"url": str(p["public_url"]).rstrip("/"), "source": "peer", "role": p.get("role"), "parent": p.get("parent")})
    seen, uniq = set(), []
    for e in out:
        if e["url"] not in seen:
            seen.add(e["url"]); uniq.append(e)
    return uniq


TARGET_PEER = "target-peer"


def offered(targets: Iterable[Target]) -> List[Target]:
    """V0680 80-MT: what the console offers and a run may name: every target but the ones read from the configured target's federation,
    which count only toward a sandbox pair's fit (`fits(..., everyone)`)."""
    return [t for t in targets if t.source != TARGET_PEER]


def target_peer_entries(config: Optional[Dict[str, Any]], have_urls: Iterable[str]) -> List[Dict[str, Any]]:
    """V0680 80-MT: the configured target's own federation registries, from its public registry-config `peers` (the manifest shape the
    console reads for itself), each at its public address; an address already a candidate is not added twice."""
    have = {str(u).rstrip("/") for u in have_urls}
    out: List[Dict[str, Any]] = []
    for p in (config or {}).get("peers") or []:
        if not isinstance(p, dict):
            continue
        url = str(p.get("public_url") or "").rstrip("/")
        if url and url not in have:
            have.add(url)
            out.append({"url": url, "source": TARGET_PEER, "role": p.get("role"), "parent": p.get("parent")})
    return out


async def _fetch(entries: List[Dict[str, Any]], client) -> List[Tuple[Dict[str, Any], Optional[Dict[str, Any]], Optional[Dict[str, Any]], str]]:
    fetched: List[Tuple[Dict[str, Any], Optional[Dict[str, Any]], Optional[Dict[str, Any]], str]] = []
    for e in entries:
        card, why = await _get_json(client, f"{e['url']}/.well-known/registry-card.json")
        config = (await _get_json(client, f"{e['url']}/api/v1/public/registry-config"))[0] if card is not None else None
        fetched.append((e, card, config, why))
    return fetched


async def discover(entries: List[Dict[str, Any]], client, from_target: bool = False) -> List[Target]:
    """Classify each candidate: its card and its public config read at the address it is dialed at; the test geneses' roots read from the
    candidates' own cards (each verified as a self-signed genesis of the named trust domain). One registry read twice is kept once.
    `from_target` (V0680 80-MT; the console is not its own target): when the configured target is a proven sandbox frame, the registries
    its own federation lists are read and classified the same way, and only those proven sandbox are kept (for the pair's fit only:
    see `offered`)."""
    fetched = await _fetch(entries, client)
    roots: Dict[str, str] = {}
    for gtd in test_genesis_domains():
        cards = [card for _e, card, _c, _w in fetched]
        if not any(fl.normalize_trust_domain(((c or {}).get("identity") or {}).get("trust_domain")) == gtd for c in cards):
            # the test genesis is not among the candidates: its own card, at its trust domain's own address over HTTPS (never a root a
            # presented chain carries: anyone can sign a certificate that names itself a genesis)
            cards = [(await _get_json(client, f"https://{gtd}/.well-known/registry-card.json"))[0]]
        for card in cards:
            ident = (card or {}).get("identity") or {}
            cert = _licence(card or {}).get("certificate")
            if fl.normalize_trust_domain(ident.get("trust_domain")) == gtd and cert and fl.verify_root(cert, genesis_td=gtd)[0] is not None:
                roots[gtd] = cert
                break
    targets, keys = [], set()
    for e, card, config, why in fetched:
        t = classify(e, card, config, roots, why)
        if t.key in keys:
            continue
        keys.add(t.key); targets.append(t)
    if from_target:
        conf = next(((e, config) for e, _card, config, _w in fetched if e.get("source") == "configured"), None)
        conf_t = next((t for t in targets if t.source == "configured"), None)
        if conf and conf_t is not None and conf_t.reachable and conf_t.sandbox and conf_t.kind == "frame":
            more = target_peer_entries(conf[1], [e["url"] for e in entries])
            for e, card, config, why in await _fetch(more, client):
                t = classify(e, card, config, roots, why)
                if t.reachable and t.sandbox and t.key not in keys:      # never a production registry, whatever the target lists
                    keys.add(t.key); targets.append(t)
    return with_operators(targets)
