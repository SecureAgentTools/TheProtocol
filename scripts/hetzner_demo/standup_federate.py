"""§ONESHOT P2.1 (2026-09-12) — the `federate` step of the one-pass standup.

WHY THIS EXISTS. The driver federates nothing (the runbook's own sentence, §7.3): every fact that only
exists after the bilateral approve lived in two hand scripts (`scratchpad/batch6/federate_pair.py`,
`scratchpad/batch10/after_standups.sh`, EU/ASIA hardcoded) and in the hands of whoever ran them.
Appendix A of `PLAN_2026-09-12_AUTONOMOUS_PACKAGES.md` counted four mechanisms (#4 host half, #7, #9,
#12) that are all consequences of that approve and that the driver could not write because it runs
before the peer exists and never runs again. `--federate-with <peer stack dir>` on the SECOND frame's
run is the one actor that holds both frames' admins, so it does the whole post-approve state on BOTH
frames, idempotently, and verifies the three layers on both sides before it calls the pair federated.

WHAT IT DOES, in order, for each peer (a third peer APPENDS, never overwrites):
  0. preconditions, each a sentence naming the fix (nothing is written before all pass)
  1. the invitation dance: create-on-approver + approve, both directions (an already-completed
     invitation for the peer's trust domain is reused), then resync-eventstore on both
  2. the licence the dead finalize callback never delivers (row 44): the plain key an approve issued
     is seeded into the OTHER frame's env + `.<name>_frame_licence.secret.json` (600) — the anchor of
     a new network holds no licence otherwise (measured on EU, `PLAN_2026-09-12_ONESHOT.md` §2)
  3. the post-approve env on BOTH frames: replication on + `<td>|<es url>`, `<peer>-registry` into
     KNOWN_INTERNAL_SERVICES, the peer td into TRUSTED_SPIFFE_DOMAINS, the six FX keys (list append
     by registry_id, dict merge), EVENT_STORE_B_URL, the FRESH_NETWORK_JSON entry; on a frame with an
     @fx_router DID, the peer on its TEG's FX list (TEG_FX_PEERS, `<td>=<cap>`, a cap of 1000 a day unless
     --fx-peer-cap names one; an entry already there keeps its cap); baks first
  4. recreate `--no-deps` event-store, teg, registry on both (health each; the public rails after)
  5. two roots on the four proxies, else the parked `registry:federation:cardpull_*` keys are cleared
  6. the reserve-keeper PUT on both, then `/fx/rates` available on both
  7. verify: typed peer row, `federation list`, `bundle list`, `entry show FederatesWith`, the
     cached registry card, Δ=0 on both ledgers — refused if any layer is missing
  8. `<stack>/federation.json` on both, so teardown knows what to unwire and a third peer appends
Credentials are read from the stacks' 600 files BY NAME and never printed.
"""
import importlib.util as _ilu
import json
import os
import re
import secrets
import subprocess
import time
import urllib.parse
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

_HERE = os.path.dirname(os.path.abspath(__file__))
_spec = _ilu.spec_from_file_location("standup_extras", os.path.join(_HERE, "standup_extras.py"))
extras = _ilu.module_from_spec(_spec); _spec.loader.exec_module(extras)   # type: ignore[union-attr]
http, log = extras.http, extras.log

SECRETS_DIR = extras.SECRETS_DIR
DOMAIN = extras.DOMAIN
PROXIES = ("nginx-federation", "nginx-teg")          # the two per-frame proxies that must carry both roots
RECREATE_ORDER = ("event-store", "teg", "registry")  # the registry proxies to the TEG; the ES first
KEEPER_FLOATS = {"target_float": "100000", "min_float": "50000", "max_float": "200000", "max_move_per_cycle": "100000"}
# V0682 82-S4: a frame's TEG answers its FX routes (GET fx/reserve, POST fx/move) only for the peer frames it names in
# TEG_FX_PEERS (`<trust domain>=<cap>,...`, each cap in that TEG's units per 24 hours; 0 reads the reserve and moves
# nothing). The step names each frame of a pair on the other's TEG with this cap unless the run names one.
TEG_FX_PEERS_KEY = "FT_TEG_TEG_FX_PEERS"
FX_PEER_CAP_DEFAULT = "1000"


# ── pure helpers (unit-tested in tests/test_standup_federate.py) ──────────────────────────────────

def read_env(path: str) -> Dict[str, str]:
    d: Dict[str, str] = {}
    for line in open(path):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            d[k.strip()] = v.strip().strip('"').strip("'")
    return d


def env_get(text: str, key: str) -> Optional[str]:
    m = re.search(rf"^{re.escape(key)}=(.*)$", text, re.M)
    return None if m is None else m.group(1).strip().strip('"').strip("'")


def upsert_env_line(text: str, key: str, value: str) -> Tuple[str, bool]:
    """Replace `KEY=...` (any value) or append. Returns (text, changed)."""
    cur = env_get(text, key)
    if cur == str(value):
        return text, False
    pat = re.compile(rf"^{re.escape(key)}=.*$", re.M)
    line = f"{key}={value}"
    if pat.search(text):
        return pat.sub(lambda _m: line, text, count=1), True
    return text.rstrip("\n") + f"\n{line}\n", True


def merge_csv(text: str, key: str, items: List[str]) -> Tuple[str, bool]:
    """Comma list, order kept, deduped; appends what is missing."""
    cur = [x.strip() for x in (env_get(text, key) or "").split(",") if x.strip()]
    out = list(cur)
    for it in items:
        if it and it not in out:
            out.append(it)
    return upsert_env_line(text, key, ",".join(out)) if out != cur else (text, False)


def merge_pipe_list(text: str, key: str, ident: str, entry: str) -> Tuple[str, bool]:
    """`a|x,b|y` entries keyed on the part before `|`: replace the entry with that key or append."""
    cur = [x.strip() for x in (env_get(text, key) or "").split(",") if x.strip()]
    out = [x for x in cur if x.split("|", 1)[0] != ident] + [entry]
    return upsert_env_line(text, key, ",".join(out)) if out != cur else (text, False)


def _json_load(raw: Optional[str], default):
    if raw is None or not raw.strip():
        return default
    try:
        v = json.loads(raw)
    except Exception:
        return default
    return v if isinstance(v, type(default)) else default


def merge_json_list(text: str, key: str, entry: Dict[str, Any], id_field: str) -> Tuple[str, bool]:
    """A JSON list env value: the entry with the same id is REPLACED, a new one is APPENDED."""
    cur = _json_load(env_get(text, key), [])
    out = [e for e in cur if not (isinstance(e, dict) and e.get(id_field) == entry.get(id_field))] + [entry]
    if out == cur:
        return text, False
    return upsert_env_line(text, key, json.dumps(out, separators=(",", ":")))


def merge_json_dict(text: str, key: str, mapping: Dict[str, Any]) -> Tuple[str, bool]:
    cur = _json_load(env_get(text, key), {})
    out = dict(cur); out.update(mapping)
    if out == cur:
        return text, False
    return upsert_env_line(text, key, json.dumps(out, separators=(",", ":")))


def fresh_network_entry(peer: Dict[str, Any]) -> Dict[str, Any]:
    """The peer's tile as `standup_driver._fresh_network_json` shapes it (the socket path is the lane this
    console serves for the peer; facts the driver cannot know are omitted, never guessed)."""
    e = {"name": str(peer.get("frame_label") or peer["name"]).upper(), "slug": peer["name"], "role": "frame",
         "group": peer.get("env_label") or "sandbox", "console": peer["public_url"].rstrip("/"),
         "status_url": peer["public_url"].rstrip("/") + "/#/status",
         "registry_url": peer["public_url"].rstrip("/"), "es_url": (peer.get("es_public_url") or "").rstrip("/"),
         "ws_path": f"/ws/events-{peer['name']}"}
    if peer.get("ticker"):
        e["currency"] = peer["ticker"]
    if peer.get("currency_name"):
        e["currency_name"] = peer["currency_name"]
    return e


def post_approve_env(text: str, peer: Dict[str, Any]) -> Tuple[str, List[str]]:
    """Everything a frame's env must carry about a federated peer. Returns (text, changed keys).
    The six FX keys are written only when the peer has an `@fx_router` DID — a route to nobody is
    the §FXSTRAND shape, and the caller SAYS which peer stays FX-less."""
    changed: List[str] = []
    def apply(fn, *a):
        nonlocal text
        text, ch = fn(text, *a)
        if ch:
            changed.append(a[0])
    apply(upsert_env_line, "FT_ES_CROSS_FRAME_REPLICATION_ENABLED", "true")
    apply(merge_pipe_list, "FT_ES_CROSS_FRAME_PEERS", peer["td"], f"{peer['td']}|{peer['es_public_url']}")
    apply(merge_csv, "FT_ES_KNOWN_INTERNAL_SERVICES", [f"{peer['name']}-registry"])
    apply(merge_csv, "FT_TRUSTED_SPIFFE_DOMAINS", [peer["td"]])
    apply(merge_json_list, "FT_REG_FRESH_NETWORK_JSON", fresh_network_entry(peer), "slug")
    if peer.get("router_did", "").startswith("did:"):
        apply(upsert_env_line, "FT_REG_FX_ENABLED", "true")
        apply(upsert_env_line, "FT_REG_FX_RATE_MODE", "pool")
        apply(merge_json_list, "FT_REG_FX_ROUTE_PEERS",
              {"currency": peer["ticker"], "registry_id": peer["name"], "teg_id": f"teg-layer-{peer['name']}",
               "router_did": peer["router_did"]}, "registry_id")
        apply(merge_json_dict, "FT_REG_TEG_SIDECAR_MAP",
              {f"teg-layer-{peer['name']}": f"{peer['name']}-nginx-teg", f"registry-{peer['name']}": f"{peer['name']}-nginx-teg"})
        apply(upsert_env_line, "FT_REG_FX_RESERVE_KEEPER_ENABLED", "true")
        apply(upsert_env_line, "FT_REG_EVENT_STORE_B_URL", peer["es_public_url"])
    return text, changed


def network_anchor(peer: Dict[str, Any], tok: str) -> str:
    """V0680 80-FX: the currency the network's reserve keepers peg to, as the PEER's keeper holds it, or "" when its keeper is not on
    (a fresh peer: the caller takes the peer's own ticker, as before). A frame that joins a network takes the network's anchor, never
    the peer's ticker: "the peer stood first" re-anchored a TRACKING frame onto itself once a third frame joined (Sandbox R's
    federation with Sandbox Beta set Beta's anchor to SBXB, 2026-11-29: two anchors, 1:1 only while their floats were equal)."""
    st, r = http("GET", f"{base(peer)}/api/v1/teg/fx/reserve-keeper", headers=hdr(tok), timeout=30)
    cfg = r.get("config") if isinstance(r, dict) and isinstance(r.get("config"), dict) else (r if isinstance(r, dict) else {})
    ccy = str(cfg.get("anchor_currency") or "").strip().upper()
    return ccy if st == 200 and cfg.get("enabled") is True and ccy else ""


def fx_peer_cap(raw: Optional[str]) -> Tuple[str, bool]:
    """(cap, given) from --fx-peer-cap. Empty means the default and nothing given. A cap is a number of 0 or more, read the
    way the TEG reads it; anything else raises ValueError, because an entry whose cap the TEG cannot read names no peer."""
    s = (raw or "").strip()
    if not s:
        return FX_PEER_CAP_DEFAULT, False
    try:
        v: Optional[Decimal] = Decimal(s)
    except (InvalidOperation, ValueError):
        v = None
    if v is None or not v.is_finite() or v < 0:
        raise ValueError(f"--fx-peer-cap must be a number of 0 or more (the peer's units per 24 hours on this frame's "
                         f"TEG), got {s!r}")
    return s, True


def _fx_entry_domain(entry: str) -> str:
    return entry.partition("=")[0].strip().lower()


def _fx_entry_names(entry: str, td: str) -> bool:
    """True when one TEG_FX_PEERS entry names `td` as the TEG reads it: `<td>=<cap>`, the cap a number of 0 or more."""
    domain, sep, raw = entry.partition("=")
    if domain.strip().lower() != td or not sep:
        return False
    try:
        v = Decimal(raw.strip())
    except (InvalidOperation, ValueError):
        return False
    return v.is_finite() and v >= 0


def fx_peer_entry(text: str, td: str) -> Optional[str]:
    """The TEG_FX_PEERS entry that names `td` in a frame's env (the last readable one, as the TEG keeps the last), or None."""
    td = (td or "").strip().lower()
    hits = [x.strip() for x in (env_get(text, TEG_FX_PEERS_KEY) or "").split(",") if _fx_entry_names(x.strip(), td)]
    return hits[-1] if hits else None


def merge_fx_peer(text: str, key: str, td: str, cap: str, *, replace: bool) -> Tuple[str, bool]:
    """A TEG's FX peer list (`<trust domain>=<cap>,...`). A peer the list does not name is appended with `cap`. An entry that
    already names it keeps its cap, so a cap raised by hand survives a re-run, unless `replace` (the run named a cap): then
    the peer's entries become one, with that cap, where the first stood. An entry for the peer the TEG cannot read is
    replaced either way. Other peers and their order are kept."""
    td = (td or "").strip().lower()
    cur = [x.strip() for x in (env_get(text, key) or "").split(",") if x.strip()]
    if not replace and any(_fx_entry_names(x, td) for x in cur):
        return text, False
    out: List[str] = []
    placed = False
    for x in cur:
        if _fx_entry_domain(x) == td:
            if not placed:
                out.append(f"{td}={cap}")
                placed = True
            continue
        out.append(x)
    if not placed:
        out.append(f"{td}={cap}")
    return upsert_env_line(text, key, ",".join(out)) if out != cur else (text, False)


def teg_fx_peer_env(text: str, me: Dict[str, Any], peer: Dict[str, Any], cap: str, *, replace: bool) -> Tuple[str, List[str]]:
    """The peer on THIS frame's TEG (TEG_FX_PEERS). A payment from the peer into this frame's currency is paid out of this
    frame's FX reserve: the peer's registry reads the reserve and moves units out of it on this TEG, through the route that
    post_approve_env writes on the PEER's env when THIS frame has an @fx_router DID. So this frame names the peer exactly
    when it has a router DID itself; a frame without one is paid by no route and names no peer."""
    if not str(me.get("router_did") or "").startswith("did:") or not peer.get("td"):
        return text, []
    text, ch = merge_fx_peer(text, TEG_FX_PEERS_KEY, peer["td"], cap, replace=replace)
    return text, ([TEG_FX_PEERS_KEY] if ch else [])


def keeper_body(own_ticker: str, anchor_ticker: str) -> Dict[str, Any]:
    body: Dict[str, Any] = {"enabled": True, "anchor_currency": anchor_ticker, "ratio_vs_anchor": "1"}
    body.update(KEEPER_FLOATS)
    if own_ticker != anchor_ticker:
        body.pop("target_float", None)   # the non-anchor pegs by ratio; the anchor holds the float
    return body


def classify_preconditions(me: Dict[str, Any], peer: Dict[str, Any], *, peer_health: int, my_svid_verifies: bool,
                           federated_pem_roots: int) -> List[str]:
    """Every reason NOT to start, as sentences naming the fix. Empty = go."""
    out: List[str] = []
    if peer_health != 200:
        out.append(f"the peer registry at 127.0.0.1:{peer.get('registry_port')} does not answer /health "
                   f"({peer_health}): stand the peer up first, or point --federate-with at its stack dir")
    if not peer.get("td") or not peer.get("es_public_url") or not peer.get("admin_email"):
        out.append(f"the peer stack {peer.get('stack_dir')} lacks a trust domain, EVENT_STORE_PUBLIC_URL or "
                   f"FIRST_ADMIN_EMAIL in .env.frame-test: it is not a frame this driver stood up")
    if me.get("identity_net") and peer.get("identity_net") and me["identity_net"] != peer["identity_net"]:
        out.append(f"identity networks differ ({me['identity_net']} vs {peer['identity_net']}): both frames must "
                   f"declare the same --identity-net so their SPIRE servers resolve each other by name")
    if me.get("td") == peer.get("td"):
        out.append("both frames carry the same trust domain: a frame cannot federate with itself")
    if federated_pem_roots < 2:
        out.append(f"the host federated bundle carries {federated_pem_roots} root(s), the peer's ES vhost cannot verify "
                   f"this frame's SVID: register both frames in /etc/theprotocol/frame-spire-bundles.list and run "
                   f"/usr/local/bin/frame-spire-bundle.sh (FORCE=1)")
    elif not my_svid_verifies:
        out.append("this frame's registry SVID does not verify against the host federated bundle: the bundle is "
                   "stale — run /usr/local/bin/frame-spire-bundle.sh and retry")
    return out


# ── facts about a frame, from its stack dir (by name; never printed) ─────────────────────────────

def admin_creds_override(frame_name: str) -> Optional[Dict[str, str]]:
    """The frame's CURRENT admin login from a 600 JSON file named by STANDUP_ADMIN_CREDS_FILE (`{"<frame name>": {"admin_email": ..., "admin_password": ...}}`), or None.
    A frame whose admin password was rotated after its standup still carries the standup's FIRST_ADMIN_PASSWORD in its env file, which no longer logs in (a federate step
    against it stops at 401). Unset = byte-inert; a file readable by others, or one that does not name the frame, is ignored."""
    path = os.environ.get("STANDUP_ADMIN_CREDS_FILE", "").strip()
    if not path or not os.path.exists(path) or (os.stat(path).st_mode & 0o077):
        return None
    try:
        row = (json.load(open(path)) or {}).get(frame_name) or {}
    except Exception:
        return None
    return {"admin_email": row["admin_email"], "admin_password": row["admin_password"]} if row.get("admin_email") and row.get("admin_password") else None


def frame_facts(stack_dir: str) -> Dict[str, Any]:
    sd = stack_dir.rstrip("/")
    meta = json.load(open(os.path.join(sd, "hetzner-demo-run.json")))
    env = read_env(os.path.join(sd, ".env.frame-test"))
    comp = open(os.path.join(sd, "docker-compose.frame-test.yml")).read()
    def port(inner: str) -> Optional[int]:
        m = re.search(rf'127\.0\.0\.1:(\d+):{inner}"?', comp)
        return int(m.group(1)) if m else None
    name = meta["name"]
    public_url = (meta.get("public_url") or env.get("PUBLIC_URL") or "").rstrip("/")
    host = urllib.parse.urlparse(public_url).hostname or f"{name}.{DOMAIN}"
    # V0680 80-KC: the CURRENT login from the frame admins' secret files (73-R1's override first); the env file's standup password last
    _ov = admin_creds_override(name) or extras.frame_admin_login(name, env)
    return {
        "name": name, "ts": meta.get("ts"), "stack_dir": sd,
        # V0686 86-NW: a label the run record does not carry is unknown, never "sandbox" (the status page's group keeps its own
        # default); what the frame STATES it is comes as written, nothing defaulted, for sandbox_refusal(): REGISTRY_ENVIRONMENT
        # (the statement its registry serves), FRAME_POSTURE (the standup's birth declaration) and the record's own label
        "frame_label": meta.get("frame_label") or name, "env_label": meta.get("env_label") or "",
        "registry_environment": env.get("REGISTRY_ENVIRONMENT"), "frame_posture": env.get("FRAME_POSTURE"),
        "env_label_stated": meta.get("env_label"),
        "td": env.get("SPIRE_TRUST_DOMAIN") or env.get("FT_SPIRE_TRUST_DOMAIN") or meta.get("trust_domain") or "",
        "ticker": meta.get("ticker") or env.get("FRAME_CURRENCY") or "", "currency_name": meta.get("currency_name") or "",
        "public_url": public_url, "host": host,
        "es_public_url": (env.get("FT_REG_EVENT_STORE_PUBLIC_URL") or env.get("EVENT_STORE_PUBLIC_URL")
                          or meta.get("es_public_url") or "").rstrip("/"),
        "fed_url": (meta.get("federation_public_url") or f"https://{host}:8443").rstrip("/"),
        # §F6 WP6.5/A4: the endpoint the frame ADVERTISES (its own env), not a compose-internal name no peer resolves
        "bundle_url": env.get("FRAME_LOCAL_BUNDLE_ENDPOINT_URL") or f"https://{name}-spire-server:8443/",
        "admin_email": _ov.get("admin_email") or env.get("FIRST_ADMIN_EMAIL", ""), "admin_password": _ov.get("admin_password") or env.get("FIRST_ADMIN_PASSWORD", ""),
        "router_did": env.get("FT_REG_FX_ROUTER_DID", ""),
        "identity_net": env.get("FT_REG_IDENTITY_NETWORK") or env.get("IDENTITY_NETWORK") or "",
        "registry_port": (meta.get("ports") or {}).get("registry") or port("8000"),
        "es_port": (meta.get("ports") or {}).get("es") or port("8200"),
        "has_license": bool(env.get("FEDERATION_LICENSE_KEY")),
        # V0686 86-NW: the network licence settings, so the step can tell a frame that joins a network from one that runs it
        "genesis_td": env.get("FEDERATION_GENESIS_TRUST_DOMAIN", ""), "licence_mode": env.get("FEDERATION_LICENCE_MODE", ""),
        "genesis_pin": env.get("FEDERATION_GENESIS_CERT_HASH", ""),
    }


def _stated_value(v: Any) -> str:
    v = str(v or "").strip().lower()
    return "production" if v in ("production", "prod") else ("sandbox" if v == "sandbox" else "another value")


def sandbox_refusal(f: Dict[str, Any]) -> Optional[str]:
    """V0686 86-NW: None when the frame positively reads as a sandbox, else why this step refuses it. The step writes into
    both frames' env files and registries and recreates both, so it runs only on frames that STATE they are sandboxes:
    REGISTRY_ENVIRONMENT exactly "sandbox" in the frame's own env file (the statement its registry serves, where unset or
    empty reads production), with FRAME_POSTURE and the run record's env_label, where either is written, saying sandbox
    too. Nothing is defaulted: a frame that states nothing is refused."""
    name = f.get("name") or "a frame"
    stated = str(f.get("registry_environment") or "").strip()
    if stated != "sandbox":
        what = "is not set (its registry reads production)" if not stated else "names another environment"
        return (f"{name} does not state that it is a sandbox: REGISTRY_ENVIRONMENT in its env file {what}. This step writes "
                f"into and recreates both frames, so it federates only frames whose env file says REGISTRY_ENVIRONMENT=sandbox")
    for key, value in (("FRAME_POSTURE", f.get("frame_posture")), ("env_label", f.get("env_label_stated"))):
        if str(value or "").strip() and _stated_value(value) != "sandbox":
            return (f"{name} states REGISTRY_ENVIRONMENT=sandbox but its {key} says {_stated_value(value)}: this step "
                    f"federates only a frame whose statements all say sandbox")
    return None


def base(f: Dict[str, Any]) -> str:
    return f"http://127.0.0.1:{f['registry_port']}"


def login(f: Dict[str, Any]) -> str:
    st, r = http("POST", f"{base(f)}/api/v1/auth/login",
                 {"username": f["admin_email"], "password": f["admin_password"]}, form=True)
    if st != 200 or not isinstance(r, dict) or "access_token" not in r:
        raise SystemExit(f"federate: admin login on {f['name']} failed HTTP {st}")
    return r["access_token"]


def hdr(tok: str) -> Dict[str, str]:
    return {"Authorization": f"Bearer {tok}"}


# ── the licence the callback never delivers ──────────────────────────────────────────────────────

def pre_issue_license(peer_stack_dir: str, my_name: str, my_td: str) -> Optional[str]:
    """Before render: the PEER (the anchor) issues this frame's licence so the frame is licensed from
    its first boot (§12c's order, done by the driver instead of by hand). Returns the plain key ONCE."""
    peer = frame_facts(peer_stack_dir)
    tok = login(peer)
    key = extras.issue_frame_license(base(peer), hdr(tok), frame_name=my_name, frame_trust_domain=my_td)
    if key:
        rec = {"operator_name": my_name, "operator_did": f"spiffe://{my_td}", "licensee_type": "frame", "license_key": key,
               "issued_by": peer["name"], "issued_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "status": "active",
               "note": "issued by the anchor BEFORE this frame's first boot (--federate-with); the env carries it as FEDERATION_LICENSE_KEY"}
        rp = f"{SECRETS_DIR}/.{my_name}_frame_licence.secret.json"
        open(rp, "w").write(json.dumps(rec, indent=1)); os.chmod(rp, 0o600)
        log(f"federate: {peer['name']} issued {my_name}'s federation licence before its first boot ({rp} 600)")
    else:
        log(f"federate: {peer['name']} did not issue a licence for {my_name} (see the line above); "
            f"the approve will issue one and the step seeds it")
    return key


def seed_license(f: Dict[str, Any], key: str, issuer: str) -> bool:
    """Write the plain key into the frame's env (FEDERATION_LICENSE_KEY) and its 600 secret file."""
    envp = os.path.join(f["stack_dir"], ".env.frame-test")
    txt = open(envp).read()
    txt, ch = upsert_env_line(txt, "FEDERATION_LICENSE_KEY", key)
    if ch:
        open(envp, "w").write(txt)
    rec = {"operator_name": f["name"], "operator_did": f"spiffe://{f['td']}", "licensee_type": "frame",
           "license_key": key, "issued_by": issuer, "issued_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "status": "active"}
    p = f"{SECRETS_DIR}/.{f['name']}_frame_licence.secret.json"
    open(p, "w").write(json.dumps(rec, indent=1)); os.chmod(p, 0o600)
    log(f"federate: {f['name']} now holds the licence {issuer} issued (env {'updated' if ch else 'unchanged'}, {p} 600)")
    return ch


# ── §FEDLICENCE (2026-09-28): the network licence rides the invitation ──────────────────────────
# Under FEDERATION_LICENCE_MODE=enforce an approve refuses an initiator that presents no licence it can verify, and only
# the network's genesis admits an unlicensed one, by issuing it a licence in the same approve (network_licence_plan).
# This step creates each invitation ON the approver, so it carries what the initiator's own outbound call would: its
# licence-signing key and the licence it holds. Measured by the kit dry run (agentvault2-a4, 2026-09-28): without these
# facts both approves answer 403 in enforce, so no new frame could join a network that enforces.

def _licence_route(f: Dict[str, Any]) -> Dict[str, Any]:
    try:
        st, r = http("GET", f"{base(f)}/api/v1/federation/licence/own", timeout=20)
    except Exception:  # noqa: BLE001 - a frame that cannot say is a frame without licence facts
        return {}
    return r if st == 200 and isinstance(r, dict) else {}


def licence_route_refusal(f: Dict[str, Any], lic: Dict[str, Any]) -> Optional[str]:
    """V0686 86-NW: None when the licence route answered for the frame itself (it names the trust domain the frame's env
    file carries) or did not answer at all, else why the step reads nothing from it. The route is read from whatever
    answers on the frame's loopback port, and a genesis's hash read there becomes another frame's pin."""
    if not lic:
        return None
    named, own = _td(lic.get("trust_domain")), _td(f.get("td"))
    if named and named == own:
        return None
    return (f"{f.get('name') or 'a frame'}'s licence route at 127.0.0.1:{f.get('registry_port')} answers for "
            f"{named or 'no trust domain'}, not for {own or '(its env file names no trust domain)'}: the step reads no "
            f"licence (and no genesis pin) from another registry")


def licence_facts(f: Dict[str, Any]) -> Dict[str, Any]:
    """The frame's own licence block from its public route ({trust_domain, state, key, certificate, chain, ...}); {} from
    an image without licences (404) or on any failure, and then the frame federates exactly as before. A route that
    answers for another trust domain stops the step (licence_route_refusal)."""
    lic = _licence_route(f)
    why = licence_route_refusal(f, lic)
    if why:
        log(f"federate: REFUSED — {why}")
        raise SystemExit(2)
    return lic


def licence_invitation_fields(lic: Dict[str, Any]) -> Dict[str, Any]:
    """The optional invitation fields describing a frame's licence: its key (so a genesis can issue to it) and the
    licence it holds (so an approver that enforces can verify it)."""
    out: Dict[str, Any] = {}
    key = lic.get("key")
    if isinstance(key, dict) and key.get("kty") == "OKP" and key.get("x"):
        out["licence_key"] = {k: key.get(k) for k in ("kty", "crv", "x")}
    cert = lic.get("certificate")
    if isinstance(cert, str) and cert and lic.get("state") in ("genesis", "licensed"):
        out["licence_certificate"] = cert
        out["licence_chain"] = [c for c in (lic.get("chain") or []) if isinstance(c, str)][:2]
    return out


def approve_licence_fields(approver_lic: Dict[str, Any], described_lic: Dict[str, Any], plan: str) -> Dict[str, Any]:
    """On the network's genesis, admitting a frame that holds no licence: issue one under `plan`. Anywhere else, or for
    a frame that already holds one, nothing: the approve verifies what the invitation presents."""
    if not plan or approver_lic.get("state") != "genesis" or described_lic.get("state") in ("genesis", "licensed"):
        return {}
    return {"network_licence_plan": plan}


def genesis_first(my_lic: Dict[str, Any], peer_lic: Dict[str, Any]) -> bool:
    """A frame without a licence joining the genesis is admitted BY the genesis first: it then holds its licence (and,
    through FEDERATION_GENESIS_CERT_HASH, the root) before its own approve verifies the genesis."""
    return peer_lic.get("state") == "genesis" and my_lic.get("state") not in ("genesis", "licensed")


def install_issued_licence(issuer: Dict[str, Any], holder: Dict[str, Any], holder_tok: str,
                           netlic: Optional[Dict[str, Any]]) -> Optional[str]:
    """The licence an approve issued, installed on the frame it names when the finalize callback did not (a same-host
    pair's callback often cannot reach the initiator). Returns the verdict sentence, or None when there is nothing to do."""
    if not isinstance(netlic, dict) or not netlic.get("issued_hash"):
        return None
    done = netlic.get("installed_by_peer") or {}
    if isinstance(done, dict) and done.get("installed"):
        return f"installed by the callback ({done.get('state')})"
    h = netlic["issued_hash"]
    st, r = http("GET", f"{base(issuer)}/api/v1/public/federation/licences/{h}", timeout=20)
    root = (licence_facts(issuer) or {}).get("certificate")
    if st != 200 or not isinstance(r, dict) or not r.get("certificate") or not root:
        raise SystemExit(f"federate: {issuer['name']} issued {holder['name']} licence {h[:16]} but it could not be read "
                         f"back (HTTP {st}); install it with POST /api/v1/admin/federation/licence/install")
    st, r2 = http("POST", f"{base(holder)}/api/v1/admin/federation/licence/install",
                  {"certificate": r["certificate"], "chain": [root]}, headers=hdr(holder_tok), timeout=60)
    if st >= 300 or not isinstance(r2, dict):
        raise SystemExit(f"federate: [{holder['name']}] install of licence {h[:16]} refused HTTP {st}: {str(r2)[:200]}")
    v = r2.get("verdict") if isinstance(r2.get("verdict"), dict) else {}   # the route answers {installed, verdict}
    return f"installed {h[:16]}: {v.get('state')} ({str(v.get('reason') or '')[:120]})"


# ── V0686 86-NW: what a frame joining a network needs before the dance, done by this step ────────────────────────────
# A runner frame joining a network that holds licences needed four hand steps before this step would run: the licence
# settings with the genesis pinned, a licence-signing key, its root in the bundle list the peer's store vhost verifies
# with (and the peer's in its own), and a join of the peer's identity net; and the genesis had to be wired first. The
# step does the first three itself and orders the genesis first or refuses with a sentence naming it. The identity-net
# join stays a hand step; the step's own recreates keep it (compose_recreate).

HELD = ("genesis", "licensed")


def holds_licence(lic: Dict[str, Any]) -> bool:
    return (lic or {}).get("state") in HELD


def is_joiner(lic: Dict[str, Any]) -> bool:
    """A frame whose licence route answers and that holds no verified network licence (unlicensed, or unverified)."""
    return bool(lic) and not holds_licence(lic)


def _td(x: Any) -> str:
    return str(x or "").strip().lower()


def licence_env_plan(joiner: Dict[str, Any], joiner_lic: Dict[str, Any], genesis: Dict[str, Any],
                     genesis_lic: Dict[str, Any]) -> Dict[str, str]:
    """The licence settings `joiner` needs in its env to be admitted by `genesis` and to verify it back: the genesis's
    trust domain, its licence mode, and its licence hash as FEDERATION_GENESIS_CERT_HASH (the pin: a delivered root is
    stored only through it until a sync cycle fetches one, and that cycle reads a genesis this frame already federates
    with). {} when there is nothing to write: `genesis` is no genesis, the joiner holds a verified licence, it names
    another genesis (a frame of another network: left as it is), or it already names this one and carries the pin."""
    if (genesis_lic or {}).get("state") != "genesis" or not is_joiner(joiner_lic):
        return {}
    named = _td(joiner.get("genesis_td"))
    if named and named != _td(genesis.get("td")):
        return {}
    out: Dict[str, str] = {}
    if not named:
        out["FEDERATION_GENESIS_TRUST_DOMAIN"] = _td(genesis.get("td"))
        if genesis.get("licence_mode") and not joiner.get("licence_mode"):
            out["FEDERATION_LICENCE_MODE"] = str(genesis["licence_mode"]).strip().lower()
    if not joiner.get("genesis_pin") and genesis_lic.get("hash"):
        out["FEDERATION_GENESIS_CERT_HASH"] = str(genesis_lic["hash"]).strip().lower()
    return out


def write_licence_env(f: Dict[str, Any], plan: Dict[str, str], genesis_name: str, log_fn=None) -> bool:
    """Write `plan` into the frame's env (its bak first) and read it back; the caller recreates the registry. Values are
    not logged (the hash and the trust domain are public, the habit is not to print env values)."""
    if not plan:
        return False
    envp = os.path.join(f["stack_dir"], ".env.frame-test")
    bak = f"{envp}.bak-pre-federate-licence-{genesis_name}"
    if not os.path.exists(bak):
        subprocess.run(["cp", "-a", envp, bak], check=True)
    txt = open(envp).read()
    for k, v in plan.items():
        txt, _ = upsert_env_line(txt, k, v)
    open(envp, "w").write(txt)
    back = read_env(envp)
    wrong = [k for k, v in plan.items() if back.get(k) != v]
    if wrong:
        raise SystemExit(f"federate: [{f['name']}] {wrong} do not read back as written in {envp} — refusing")
    f.update({"genesis_td": back.get("FEDERATION_GENESIS_TRUST_DOMAIN", ""), "licence_mode": back.get("FEDERATION_LICENCE_MODE", ""),
              "genesis_pin": back.get("FEDERATION_GENESIS_CERT_HASH", "")})
    (log_fn or log)(f"federate: [{f['name']}] licence settings for {genesis_name}'s network written: {sorted(plan)} "
                    f"(bak {bak}); its registry is recreated to read them")
    return True


def ensure_licence_key(f: Dict[str, Any], tok: str, lic: Dict[str, Any], log_fn=None) -> bool:
    """A frame's licence-signing key, made when it has none: a genesis issues a licence to the key the invitation carries,
    and without one its approve answers 409 (the invitation carries no licence key)."""
    key = (lic or {}).get("key")
    if isinstance(key, dict) and key.get("x"):
        return False
    st, r = http("POST", f"{base(f)}/api/v1/admin/federation/licence/key", {}, headers=hdr(tok), timeout=60)
    if st != 200 or not isinstance(r, dict) or not isinstance(r.get("key"), dict):
        raise SystemExit(f"federate: [{f['name']}] making its licence-signing key answered HTTP {st}: {str(r)[:200]}")
    (log_fn or log)(f"federate: [{f['name']}] made its licence-signing key (POST /api/v1/admin/federation/licence/key): "
                    f"the genesis issues its licence to it")
    return True


def reinstall_held_licence(f: Dict[str, Any], tok: str, lic: Dict[str, Any], genesis_lic: Dict[str, Any], log_fn=None) -> Optional[str]:
    """A frame that holds an unverified licence from before the pin installs it again, so the root is stored through the
    pin (an install is the one place a delivered root is stored). None when there is nothing to install."""
    cert, root = (lic or {}).get("certificate"), (genesis_lic or {}).get("certificate")
    if holds_licence(lic) or not cert or not root:
        return None
    st, r = http("POST", f"{base(f)}/api/v1/admin/federation/licence/install", {"certificate": cert, "chain": [root]},
                 headers=hdr(tok), timeout=60)
    if st >= 300 or not isinstance(r, dict):
        raise SystemExit(f"federate: [{f['name']}] installing its held licence again after the pin answered HTTP {st}: {str(r)[:200]}")
    v = r.get("verdict") if isinstance(r.get("verdict"), dict) else {}
    out = f"{v.get('state')} ({str(v.get('reason') or '')[:120]})"
    (log_fn or log)(f"federate: [{f['name']}] its held licence installed again through the pin: {out}")
    return out


def genesis_count_refusal(named: List[Tuple[str, Dict[str, Any]]]) -> Optional[str]:
    """V0686 86-NW: None unless more than one frame of the step reads as a network's genesis (`named`: [(name, its licence
    facts)]). The step pins the genesis it federates a frame with; it does not choose between two."""
    g = [n for n, lic in named if (lic or {}).get("state") == "genesis"]
    if len(g) < 2:
        return None
    return (f"{', '.join(g)} each read as a network's genesis: this step federates a frame with one network's genesis and "
            f"pins that one, so it federates none of them here. Federate with one genesis per run")


def genesis_order(me_lic: Dict[str, Any], peers: List[Tuple[str, Dict[str, Any]]]) -> List[str]:
    """--federate-with in the order a frame without a licence needs: the genesis first (it issues the licence every
    licensed frame then asks for). `peers`: [(stack dir, its licence facts)]; any other frame keeps the order given."""
    dirs = [d for d, _ in peers]
    if not is_joiner(me_lic):
        return dirs
    first = [d for d, lic in peers if (lic or {}).get("state") == "genesis"]
    return first + [d for d in dirs if d not in first]


def genesis_first_refusal(a: Dict[str, Any], a_lic: Dict[str, Any], b: Dict[str, Any], b_lic: Dict[str, Any],
                          plan: str = "") -> Optional[str]:
    """The sentence that refuses a pair this step cannot federate in an enforcing network, or None. A frame without a
    licence is admitted only by the genesis, which issues it one under a plan; a licensed frame that is not the genesis
    and enforces refuses it, and the frame could not verify that frame either before the genesis licensed it."""
    for x, xl, y, yl in ((a, a_lic, b, b_lic), (b, b_lic, a, a_lic)):
        if not is_joiner(xl) or _td(y.get("licence_mode")) != "enforce":
            continue
        if (yl or {}).get("state") == "licensed":
            g = (yl or {}).get("network") or y.get("genesis_td") or "the network's genesis"
            return (f"{x['name']} holds no network licence yet, and {y['name']} enforces licences and is not the network's "
                    f"genesis: its approve would refuse {x['name']}. Federate {x['name']} with the genesis {g} first (it issues "
                    f"{x['name']}'s licence), then with {y['name']}")
        if (yl or {}).get("state") == "genesis" and not (plan or "").strip():
            return (f"{x['name']} holds no network licence yet and {y['name']}, the genesis, enforces licences: the genesis "
                    f"admits it only by issuing it a licence under a plan. Pass --federate-licence-plan "
                    f"(or FRAME_FEDERATE_LICENCE_PLAN) and run the step again")
    return None


FRAME_PEM = "/etc/nginx/{name}-spire-bundle.pem"   # a frame's own SPIRE root file on this host (sidecars.register_bundle)


def store_client_ca(f: Dict[str, Any], enabled_dir: Optional[str] = None) -> Optional[str]:
    """The client-CA file the frame's store vhost on this host verifies a calling frame's SVID with: the
    `ssl_client_certificate` of the vhost named by its public store host. None when no such vhost is here."""
    host = urllib.parse.urlparse(f.get("es_public_url") or "").hostname
    if not host:
        return None
    try:
        text = open(os.path.join(enabled_dir or extras.NGINX_ENABLED, host)).read()
    except OSError:
        return None
    m = re.search(r"^\s*ssl_client_certificate\s+([^\s;]+)\s*;", text, re.M)
    return m.group(1) if m else None


def bundle_list_of(ca: str, lists_file: str) -> Optional[str]:
    """The bundle list the host builds the client-CA file `ca` from (its line `<list> <pem>` in the federated lists file)."""
    try:
        for line in open(lists_file):
            parts = line.split()
            if len(parts) == 2 and parts[1] == ca:
                return parts[0]
    except OSError:
        return None
    return None


def _lines(path: str) -> List[str]:
    try:
        return [l.strip() for l in open(path) if l.strip()]
    except OSError:
        return []


def bundle_lines_needed(me: Dict[str, Any], peer: Dict[str, Any], ca_me: str, ca_peer: str, lists_file: str, *,
                        read=_lines, exists=None) -> Tuple[List[Tuple[str, str]], Optional[str]]:
    """The lines the host's bundle lists need so each frame's store vhost verifies the OTHER frame's SVID: the frame's own
    root file in the list the peer's client-CA file is built from, and the other way round. Returns ([(list, line)], a
    refusal or None). Nothing is written into the production network's file or for a frame labelled production (that
    stays a hand step, and the refusal names the lines); a client-CA file built from no list this host knows, or a frame
    whose own root file is not under the host's refresh, leaves the decision to the preconditions."""
    need: List[Tuple[str, str]] = []
    exists = exists or os.path.exists
    for f, ca in ((me, ca_peer), (peer, ca_me)):
        lst = bundle_list_of(ca, lists_file)
        line = FRAME_PEM.format(name=f["name"])
        if not lst or not exists(line):
            return [], None
        if line not in read(lst):
            need.append((lst, line))
    if need and (extras.FEDERATED_BUNDLE_PEM in (ca_me, ca_peer)
                 or "production" in (str(me.get("env_label")).lower(), str(peer.get("env_label")).lower())):
        return [], ("the store vhosts verify with different bundle files and one of them is production's: add "
                    + "; ".join(f"{line} to {lst}" for lst, line in need)
                    + " by hand and run /usr/local/bin/frame-spire-bundle.sh (FORCE=1)")
    return need, None


def wire_bundle_lists(me: Dict[str, Any], peer: Dict[str, Any], sc, m: Dict[str, Any], log_fn=None,
                      verifies=None, exists=None) -> List[Tuple[str, str]]:
    """Each frame's root in the bundle list the OTHER frame's store vhost verifies with, when their vhosts verify with
    different files (a frame on its own identity net joining a network's frames); the federated files rebuilt (the
    refresh script, FORCE=1, which reloads the host nginx); then each frame's SVID read against the other's file.
    Returns the lines added ([] when the two vhosts share a file, or a vhost is not on this host)."""
    _log = log_fn or log
    ca_me, ca_peer = store_client_ca(me), store_client_ca(peer)
    if not ca_me or not ca_peer or ca_me == ca_peer:
        return []
    b = m.get("bundles") or {}
    if not b.get("federated_lists") or not b.get("refresh"):   # a manifest naming no lists: the preconditions decide
        return []
    need, refusal = bundle_lines_needed(me, peer, ca_me, ca_peer, sc.resolve(m, b["federated_lists"]), exists=exists)
    if refusal:
        _log(f"federate: REFUSED — {refusal}")
        raise SystemExit(2)
    if need:
        # V0686 86-NW: no lock, no line; the lines go all or none (a failed second line takes the first back)
        with sc._bundle_writer_lock(_log) as held:
            if not held:
                what = f"the bundle lines of {me['name']} and {peer['name']}"
                _log(f"federate: REFUSED — {sc.bundle_lock_refusal(what)}")
                raise SystemExit(2)
            sc.append_lines(need, log=_log)
        r = subprocess.run([sc.resolve(m, b["refresh"])], env={**os.environ, "FORCE": "1"}, capture_output=True, text=True, timeout=300)
        _log(f"federate: bundle lists: added {need}; {b['refresh']} FORCE=1 rc={r.returncode}")
    check = verifies or svid_verifies
    bad = [f"{f['name']}'s SVID against {ca}" for f, ca in ((me, ca_peer), (peer, ca_me)) if not check(f, ca)]
    if bad:
        _log(f"federate: REFUSED — after the bundle lists, {', '.join(bad)} does not verify: run "
             f"/usr/local/bin/frame-spire-bundle.sh (FORCE=1) and read its output, then run the step again")
        raise SystemExit(2)
    return need


def shares_network(a: str, b: str, nets=None) -> bool:
    """Two containers on one docker network on which a container resolves another by name."""
    nets = nets or container_networks
    return bool((set(nets(a)) & set(nets(b))) - set(_NO_NAME_NETS))


def invitation_bundle_url(approver: Dict[str, Any], peer: Dict[str, Any], shared=None) -> str:
    """The bundle endpoint an invitation on `approver` names for `peer`. The peer's SPIRE server by its container name
    when the approver's registry (which probes it) and SPIRE server (which fetches from it) share a network with it: a
    container on this host does not reach the published port of a server it shares a network with (the hairpin falls to
    the docker proxy and the firewall drops it, measured 2026-09-27). Else the address the peer advertises."""
    srv, shared = f"{peer['name']}-spire-server", shared or shares_network
    if production_pair(approver, peer):
        return peer["bundle_url"]
    if shared(f"{approver['name']}-registry", srv) and shared(f"{approver['name']}-spire-server", srv):
        return f"https://{srv}:8443/"
    return peer["bundle_url"]


def production_pair(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    """Either frame labelled production: the step names and leaves its SPIRE addresses exactly as it always did."""
    return "production" in (str(a.get("env_label")).lower(), str(b.get("env_label")).lower())


def parse_federation_list(text: str) -> Dict[str, Dict[str, str]]:
    """`spire-server federation list` text → {trust domain: {url, profile, endpoint_spiffe_id}} (the registry's parser)."""
    out: Dict[str, Dict[str, str]] = {}
    cur: Optional[str] = None
    for raw in (text or "").splitlines():
        key, sep, val = raw.partition(":")
        if not sep:
            continue
        key, val = key.strip(), val.strip()
        if key == "Trust domain":
            cur = _td(val)
            out[cur] = {"url": "", "profile": "", "endpoint_spiffe_id": ""}
        elif cur and key == "Bundle endpoint URL":
            out[cur]["url"] = val
        elif cur and key == "Bundle endpoint profile":
            out[cur]["profile"] = val
        elif cur and key == "Endpoint SPIFFE ID":
            out[cur]["endpoint_spiffe_id"] = val
    return out


def relationship_update_argv(existing: Dict[str, Dict[str, str]], td: str, want: str) -> Optional[List[str]]:
    """`federation update` arguments pointing the relationship for `td` at `want`, or None (none exists: the approve's
    kill switch may have left it a hand step; or it already points there)."""
    cur = existing.get(_td(td))
    if not cur or not want or cur.get("url", "").rstrip("/") == want.rstrip("/"):
        return None
    if (cur.get("profile") or "https_spiffe") != "https_spiffe":   # a web-PKI endpoint is not reached by container name
        return None
    return ["federation", "update", "-trustDomain", _td(td), "-bundleEndpointURL", want.rstrip("/"),
            "-bundleEndpointProfile", cur.get("profile") or "https_spiffe",
            "-endpointSpiffeID", cur.get("endpoint_spiffe_id") or f"spiffe://{_td(td)}/spire/server"]


def align_relationships(me: Dict[str, Any], peer: Dict[str, Any], log_fn=None) -> Dict[str, str]:
    """After the dance, for a pair whose SPIRE servers share a network: each server fetches the other's bundle at the
    other's container name. An approve leaves a relationship that exists as it is, and the finalize callback that may
    have made it first hands the approver's ADVERTISED (public) address, which a server on a shared network cannot
    reach. Returns {frame: the url it was pointed at} for each relationship changed."""
    done: Dict[str, str] = {}
    for f, other in ((me, peer), (peer, me)):
        want = f"https://{other['name']}-spire-server:8443"
        argv = relationship_update_argv(parse_federation_list(spire(f, "federation", "list")), other["td"], want)
        if not argv:
            continue
        rc, out = sh(["docker", "exec", f"{f['name']}-spire-server", "/opt/spire/bin/spire-server", *argv], timeout=60)
        if rc != 0:
            raise SystemExit(f"federate: [{f['name']}] could not point its SPIRE federation for {other['td']} at {want} "
                             f"(rc={rc}: {out.strip()[-200:]})")
        done[f["name"]] = want
        (log_fn or log)(f"federate: [{f['name']}] its SPIRE federation for {other['td']} now fetches at {want} "
                        f"(the two servers share a network)")
    return done


def pending_invitations_for(approver: Dict[str, Any], tok: str, td: str) -> List[Dict[str, Any]]:
    """The invitations describing `td` still pending on `approver`, whoever sent them ([] when the list cannot be read)."""
    st, r = http("GET", f"{base(approver)}/api/v1/admin/federation/frame-invitations?status=pending&limit=200",
                 headers=hdr(tok), timeout=60)
    rows = ((r.get("invitations") or r.get("items") or []) if isinstance(r, dict) else []) if st == 200 else []
    return [inv for inv in rows if isinstance(inv, dict) and inv.get("id") and str(inv.get("status")).lower() == "pending"
            and _td(inv.get("initiator_trust_domain")) == _td(td)]


def invitation_line(approver: Dict[str, Any], inv: Dict[str, Any], what: str) -> str:
    """V0686 86-NW: one output line naming an invitation the step or the approver's registry decided, and why."""
    who = " ".join(str(inv.get("initiator_name") or "").split())[:80] or "no name"
    return f"federate: [{approver['name']}] invitation {inv.get('id')} (sent as {who}) {what}"


def reject_pending(approver: Dict[str, Any], tok: str, td: str, reason: str) -> List[Any]:
    """Reject the invitations for `td` still pending on `approver` (an older registry answers a new invitation with 409
    while a refused one is pending), each named in the output with the reason. Returns the ids rejected."""
    done = []
    for inv in pending_invitations_for(approver, tok, td):
        s2, r2 = http("POST", f"{base(approver)}/api/v1/admin/federation/frame-invitations/{inv['id']}/reject",
                      {"reason": reason}, headers=hdr(tok), timeout=60)
        if s2 != 200:
            raise SystemExit(f"federate: [{approver['name']}] rejecting the pending invitation {inv['id']} answered HTTP {s2}: {str(r2)[:200]}")
        done.append(inv["id"])
        log(invitation_line(approver, inv, f"rejected by this step: {reason}"))
    return done


def name_replaced(approver: Dict[str, Any], tok: str, earlier: List[Dict[str, Any]], new_id: Any) -> List[Tuple[Any, str]]:
    """V0686 86-NW: the approver's registry replaces the invitations describing the same frame that were still pending when
    its admin sent a new one (`earlier`, listed just before). Each is read back and named in the output with its record's
    own reason, or as left as it is when it was no longer pending at the replacement. Returns [(id, status)]."""
    out = []
    for inv in earlier:
        st, r = http("GET", f"{base(approver)}/api/v1/admin/federation/frame-invitations/{inv['id']}", headers=hdr(tok), timeout=60)
        status = str((r or {}).get("status") or "unread").lower() if st == 200 and isinstance(r, dict) else "unread"
        if status == "rejected":
            log(invitation_line(approver, inv, f"rejected by the registry: {str(r.get('rejection_reason') or '(no reason recorded)')[:300]}"))
        else:
            log(invitation_line(approver, inv, f"was pending before invitation {new_id} and now reads {status}: left as it is"))
        out.append((inv["id"], status))
    return out


# ── the dance ────────────────────────────────────────────────────────────────────────────────────

APPROVE_UNVERIFIED_WAIT_S = 300   # a few licence cycles (one per federation-sync cycle, 30 s on the sandbox)
APPROVE_UNVERIFIED_STEP_S = 15


def approve_could_not_verify(st: int, r: Any) -> bool:
    """V0680 80-FX: True for the approve refusal that says the approver could not verify a presented licence YET, and for
    no other answer. The approve route verifies against the licence lists of the gunicorn worker that takes the request
    (services/federation_licence._LISTS, in-process); a worker that has not itself led a licence cycle since the
    registry's boot holds none, so right after the federate step's own recreate an approve is refused with "no verified
    licence list from <genesis>" whatever licence the peer presented (measured 2026-11-29 on Sandbox Gallery, 4 workers,
    and sbx-alpha, 8). A licence that IS bad (revoked, suspended, expired, unsigned) or none presented is not this."""
    if st != 403:
        return False
    d = str(r)
    if "federation licence required" not in d:
        return False
    return "no verified licence list from " in d or bool(re.search(r"the licence list from \S+ is \d+ s old \(max \d+\)", d))


def completed_invitation_for(approver: Dict[str, Any], tok: str, peer_td: str) -> Optional[Dict[str, Any]]:
    st, r = http("GET", f"{base(approver)}/api/v1/admin/federation/frame-invitations?status=completed", headers=hdr(tok))
    items = (r.get("invitations") or r.get("items") or []) if isinstance(r, dict) else []
    for it in items:
        if isinstance(it, dict) and it.get("initiator_trust_domain") == peer_td:
            return it
    return None


PENDING_EXISTS = "A pending invitation already exists for trust domain"   # an older registry's create refusal


def ensure_approved(approver: Dict[str, Any], tok: str, peer: Dict[str, Any], notes: str, *,
                    described_lic: Optional[Dict[str, Any]] = None, approver_lic: Optional[Dict[str, Any]] = None,
                    plan: str = "", bundle_url: Optional[str] = None) -> Tuple[Optional[int], Optional[str], bool, Optional[Dict[str, Any]]]:
    """On `approver`, an invitation DESCRIBING `peer`, approved as approver's admin.
    Returns (peer_registry_id, plain licence key the approve issued to the peer or None, reused, the approve's
    `network_licence` block or None). §FEDLICENCE: the invitation carries the peer's licence facts, and the genesis
    issues an unlicensed peer its licence under `plan`."""
    ex = completed_invitation_for(approver, tok, peer["td"])
    if ex:
        pid = ex.get("peer_registry_id")
        if not pid:
            pid = peer_row(approver, tok, peer["td"], want_active=False).get("id")
        log(f"federate: [{approver['name']}] invitation describing {peer['name']} already completed (id {ex.get('id')}, peer row {pid}) — reused")
        return pid, None, True, None
    body = {"trust_domain": peer["td"], "bundle_endpoint_url": bundle_url or peer["bundle_url"], "federation_endpoint_url": peer["fed_url"],
            "event_store_url": peer["es_public_url"], "name": peer["name"], "contact_email": peer["admin_email"],
            "initiator_nonce": secrets.token_hex(16), **licence_invitation_fields(described_lic or {})}
    # §FINDINGS-A4 3d (2026-09-27): the route lets only a FEDERATION ADMIN name an internal bundle host (it refuses an
    # anonymous caller any address that is not globally routable, on every redirect hop); a same-host pair's bundle URL
    # is compose-internal, so the invitation goes in as the approver's admin. An older registry ignores the header.
    earlier = pending_invitations_for(approver, tok, peer["td"])   # V0686 86-NW: named below when the registry replaces them
    st, r = http("POST", f"{base(approver)}/api/v1/federation/frame-invitations", body, headers=hdr(tok))
    if st == 409 and PENDING_EXISTS in str(r):
        # V0686 86-NW: an approve that was refused leaves its invitation pending, and an older registry then refuses the
        # next one (a current one replaces it when its admin sends the new one, as this step does)
        gone = reject_pending(approver, tok, peer["td"],
                              f"replaced by the federate step's new invitation for {peer['td']}: an earlier try left this one pending")
        log(f"federate: [{approver['name']}] an earlier invitation describing {peer['name']} was still pending: rejected {gone}, "
            f"sending the new one")
        body["initiator_nonce"] = secrets.token_hex(16)
        st, r = http("POST", f"{base(approver)}/api/v1/federation/frame-invitations", body, headers=hdr(tok))
        earlier = []   # rejected by the step above, and named there
    if st >= 300 or not isinstance(r, dict) or not r.get("id"):
        raise SystemExit(f"federate: [{approver['name']}] invitation describing {peer['name']} refused HTTP {st}: {str(r)[:200]}")
    inv = r["id"]
    name_replaced(approver, tok, earlier, inv)
    deadline = time.time() + APPROVE_UNVERIFIED_WAIT_S
    while True:
        st, r = http("POST", f"{base(approver)}/api/v1/admin/federation/frame-invitations/{inv}/approve",
                     {"notes": notes, **approve_licence_fields(approver_lic or {}, described_lic or {}, plan)},
                     headers=hdr(tok), timeout=240)
        if not (approve_could_not_verify(st, r) and time.time() < deadline):
            break
        log(f"federate: [{approver['name']}] approve of {peer['name']}: the worker that took it holds no verified licence list "
            f"yet; asking again in {APPROVE_UNVERIFIED_STEP_S} s (the same invitation {inv})")
        time.sleep(APPROVE_UNVERIFIED_STEP_S)
    if st >= 300 or not isinstance(r, dict):
        raise SystemExit(f"federate: [{approver['name']}] approve of {peer['name']} refused HTTP {st}: {str(r)[:200]}")
    log(f"federate: [{approver['name']}] approved {peer['name']}: status={r.get('status')} peer_row={r.get('peer_registry_id')} "
        f"relationship={'yes' if r.get('federation_relationship') else 'no'} licence_issued={'yes' if r.get('federation_license_key') else 'no'}")
    netlic = r.get("network_licence") if isinstance(r.get("network_licence"), dict) else None
    if netlic and (netlic.get("issued_hash") or netlic.get("error")):
        log(f"federate: [{approver['name']}] network licence for {peer['name']}: plan={netlic.get('plan')} "
            f"issued={str(netlic.get('issued_hash') or '-')[:16]} error={netlic.get('error') or '-'}")
    return r.get("peer_registry_id"), r.get("federation_license_key") or None, False, netlic


def resync_es(f: Dict[str, Any], tok: str, peer_id: int) -> Dict[str, Any]:
    st, r = http("POST", f"{base(f)}/api/v1/admin/federation/frames/{peer_id}/resync-eventstore", {}, headers=hdr(tok), timeout=120)
    log(f"federate: [{f['name']}] resync-eventstore peer {peer_id}: HTTP {st} sf4={r.get('sf4_registered') if isinstance(r, dict) else '?'}")
    return r if isinstance(r, dict) else {}


PEER_PAGE = 1000   # the route's own ceiling (limit le=1000)


def all_peer_rows(f: Dict[str, Any], tok: str) -> List[Dict[str, Any]]:
    """Every row of `f`'s peer table, page by page. V0680 80-FX: GET /admin/federation/peers/all answers 100 rows unless asked for
    more, and sbx-alpha holds 113 (2026-11-29): the federate step's verify read one page, missed sbx-alpha's row for Sandbox Gallery
    (row 129, ACTIVE frame) and stopped the run with "the pair is NOT federated - missing: sbx-alpha:peer_row"."""
    rows: List[Dict[str, Any]] = []
    skip = 0
    while True:
        st, r = http("GET", f"{base(f)}/api/v1/admin/federation/peers/all?limit={PEER_PAGE}&skip={skip}", headers=hdr(tok), timeout=60)
        page = peer_list_rows(r) if st == 200 else []
        rows += page
        if len(page) < PEER_PAGE:
            return rows
        skip += PEER_PAGE


def peer_row(f: Dict[str, Any], tok: str, td: str, want_active: bool = True) -> Dict[str, Any]:
    items = all_peer_rows(f, tok)
    rows = [p for p in items if isinstance(p, dict) and p.get("trust_domain") == td and p.get("peer_type") == "frame"]
    if want_active:
        rows = [p for p in rows if str(p.get("status", "")).upper() == "ACTIVE"] or rows
    rows.sort(key=lambda p: (0 if str(p.get("base_url", "")).endswith(":8443") else 1, -(p.get("id") or 0)))
    return rows[0] if rows else {}


# ── host actions ─────────────────────────────────────────────────────────────────────────────────

def sh(cmd: List[str], timeout: int = 120) -> Tuple[int, str]:
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


_NO_NAME_NETS = ("bridge", "host", "none")   # docker's own networks: no container resolves another by name on them
_SHORT_ID = re.compile(r"^[0-9a-f]{12}$")


def container_networks(container: str) -> Dict[str, List[str]]:
    """{network: the aliases the container carries on it}, from `docker inspect`; {} when it cannot be read (no such
    container, no docker here)."""
    try:
        rc, out = sh(["docker", "inspect", container, "--format", "{{json .NetworkSettings.Networks}}"], timeout=30)
        nets = json.loads(out) if rc == 0 else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}
    if not isinstance(nets, dict):
        return {}
    return {str(n): [str(a) for a in ((v or {}).get("Aliases") or []) if a] for n, v in nets.items()}


def networks_to_rejoin(before: Dict[str, List[str]], after: Dict[str, List[str]], container: str) -> Dict[str, List[str]]:
    """The networks a container was on before its recreate and is not on after it ({network: aliases to carry}): a compose
    recreate puts a container back on its compose networks only, so a `docker network connect` made by hand (a frame
    joined to another frame's identity net) is gone after it. The old container's own id and name are not carried."""
    return {n: [a for a in al if a != container and not _SHORT_ID.match(a)]
            for n, al in before.items() if n not in after and n not in _NO_NAME_NETS}


def compose_recreate(f: Dict[str, Any], service_suffix: str) -> None:
    svc = f"{f['name']}-{service_suffix}"
    before = container_networks(svc)
    rc, out = sh(["docker", "compose", "-f", os.path.join(f["stack_dir"], "docker-compose.frame-test.yml"),
                  "--env-file", os.path.join(f["stack_dir"], ".env.frame-test"),
                  "up", "-d", "--no-deps", "--no-build", "--pull", "never", "--force-recreate", svc], timeout=900)
    if rc != 0:
        raise SystemExit(f"federate: recreate of {svc} failed rc={rc}: {out[-300:]}")
    # V0686 86-NW: the recreate keeps the networks the container was joined to by hand (each one said in the log)
    for net, aliases in networks_to_rejoin(before, container_networks(svc) if before else {}, svc).items():
        argv = ["docker", "network", "connect", *[x for a in aliases for x in ("--alias", a)], net, svc]
        rc, out = sh(argv, timeout=60)
        if rc != 0 and "already exists" not in out:
            raise SystemExit(f"federate: {svc} was on the network {net} before its recreate and could not join it again "
                             f"(rc={rc}: {out.strip()[-200:]}): docker network connect {net} {svc}, then run the step again")
        log(f"federate: {svc} joined {net} again after its recreate (it was on it before; aliases {aliases or 'none'})")


def wait(desc: str, fn, tries: int, sleep: float) -> bool:
    for i in range(tries):
        ok, detail = fn()
        if ok:
            log(f"federate: {desc}: OK ({detail})"); return True
        if i % 10 == 0:
            log(f"federate: {desc}: waiting ({detail})")
        time.sleep(sleep)
    log(f"federate: {desc}: TIMEOUT"); return False


RATES_WAIT_TRIES, RATES_WAIT_SLEEP = 60, 10     # V0688 87-FU: ten minutes (it was five: a fresh frame had its rates after about six and a half)
CARD_PULL_EVERY = 6                              # a sync is asked for again every sixth try, once a minute


def rates_wait_fn(rates, pull):
    """V0688 87-FU: what the wait for a frame's first exchange rates runs on each try. The rates exist once the frame has read its peer's card, and the
    scheduled read of a fresh frame came after about six and a half minutes (86-NW's check, run 1: the old five-minute wait ended first), so the sync is asked
    for on the first try and again every minute, as the nightly pair's card pull does, and the line says what is being waited for. `pull` never raises."""
    state = {"n": 0}

    def fn():
        n = state["n"]
        state["n"] += 1
        if n % CARD_PULL_EVERY == 0:
            pull()
        ok, detail = rates()
        return ok, detail if ok else f"the peer's card is read first, then the rates come: {detail}"
    return fn


def _code(url: str, timeout: int = 8) -> int:
    st, _ = http("GET", url, timeout=timeout); return st


def teg_health_probe(healthcheck_test) -> str:
    """The python the step runs INSIDE a TEG container to ask its /health, read from the container's OWN compose
    healthcheck. §NIGHTPROV (2026-09-27): a socket-only TEG (§MTLSHOPS T2 S4, `uvicorn --uds /sock/teg/teg.sock`) names
    its socket there (`curl --unix-socket <path>`) and listens on no TCP port, so the old probe (TCP 8080) was refused
    after every recreate and the step failed a healthy frame (nt260927x1b, "did not come back healthy" while docker
    called it healthy). A TEG born before T2 has no socket in its healthcheck and listens on TCP 8080. Pure."""
    test = [str(x) for x in (healthcheck_test or [])]
    sock = test[test.index("--unix-socket") + 1] if "--unix-socket" in test[:-1] else None
    if sock:
        return ("import socket;s=socket.socket(socket.AF_UNIX);s.settimeout(5);s.connect(%r);"
                "s.sendall(b'GET /health HTTP/1.0\\r\\nHost: localhost\\r\\n\\r\\n');"
                "print(s.recv(64).split()[1].decode())") % sock
    return "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:8080/health',timeout=5).status)"


def health_after_recreate(f: Dict[str, Any], suffix: str) -> None:
    if suffix == "event-store":
        ok = wait(f"{f['name']}-event-store health", lambda: (_code(f"http://127.0.0.1:{f['es_port']}/health") == 200, f"es:{f['es_port']}"), 60, 3)
    elif suffix == "teg":
        rc, out = sh(["docker", "inspect", f"{f['name']}-teg", "--format", "{{json .Config.Healthcheck}}"], timeout=30)
        try:
            hc = (json.loads(out) or {}).get("Test") if rc == 0 else None
        except ValueError:
            hc = None
        probe = teg_health_probe(hc)
        where = "teg:socket" if "AF_UNIX" in probe else "teg:8080"

        def teg():
            rc, out = sh(["docker", "exec", f"{f['name']}-teg", "python", "-c", probe], timeout=30)
            return (rc == 0 and out.strip().endswith("200"), where)
        ok = wait(f"{f['name']}-teg health", teg, 60, 5)
    else:
        ok = wait(f"{f['name']}-registry health", lambda: (_code(f"{base(f)}/health") == 200, f"registry:{f['registry_port']}"), 100, 3)
        if ok:
            for rail in ("agent-cards/discover?limit=1", "agent-cards/?limit=1", "public/registry-config", "federation/registries", "reputation-bond/config"):
                c = _code(f"{base(f)}/api/v1/{rail}", timeout=25)
                if c != 200:
                    raise SystemExit(f"federate: {f['name']} public rail /{rail} answered {c} after the recreate — refusing to call it live")
            log(f"federate: {f['name']} five public rails 200")
    if not ok:
        raise SystemExit(f"federate: {f['name']}-{suffix} did not come back healthy")


def proxy_roots(f: Dict[str, Any]) -> Dict[str, int]:
    out = {}
    for p in PROXIES:
        rc, o = sh(["docker", "exec", f"{f['name']}-{p}", "sh", "-c", 'grep -c "BEGIN CERT" /certs/bundle.0.pem'], timeout=30)
        try:
            out[f"{f['name']}-{p}"] = int(o.strip().splitlines()[-1]) if o.strip() else 0
        except ValueError:
            out[f"{f['name']}-{p}"] = 0
    return out


def reload_proxies(f: Dict[str, Any]) -> Dict[str, int]:
    """`nginx -s reload` in each proxy of `f`, {container: rc}. A proxy reads its client CA (/certs/bundle.0.pem) at start
    and at each reload only, and its own loop reloads every RELOAD_SEC (300 s), so a file that just gained the peer's root
    is not yet what it serves. Measured 2026-09-27 (§F6 stage 5): nt260927x4b's /fx/rates stayed unavailable through the
    whole 5-minute wait below, because nt260927x4a's nginx-teg answered "400 The SSL certificate error" to b's registry
    until its next scheduled reload; nt260927x5 passed only because that reload fell 61 s inside the wait, and x3 the same
    way. A failed reload is reported, never fatal: the sidecar's own loop still takes the file."""
    out = {}
    for p in PROXIES:
        rc, _o = sh(["docker", "exec", f"{f['name']}-{p}", "nginx", "-s", "reload"], timeout=30)
        out[f"{f['name']}-{p}"] = rc
    return out


def pem_fingerprints(pem: str) -> set:
    """V0676 76-SR: the sha256 of each certificate's DER in a PEM text (a root is named by its fingerprint, never counted)."""
    import base64
    import hashlib
    out = set()
    for block in re.findall(r"-----BEGIN CERTIFICATE-----(.*?)-----END CERTIFICATE-----", pem or "", re.S):
        try:
            out.add(hashlib.sha256(base64.b64decode("".join(block.split()))).hexdigest())
        except (ValueError, TypeError):
            continue
    return out


def own_roots(f: Dict[str, Any]) -> set:
    """V0676 76-SR: the frame's OWN trust-bundle roots, read from its SPIRE server (empty when it cannot be read)."""
    rc, o = sh(["docker", "exec", f"{f['name']}-spire-server", "/opt/spire/bin/spire-server", "bundle", "show", "-format", "pem"], timeout=30)
    return pem_fingerprints(o) if rc == 0 else set()


def proxy_fingerprints(f: Dict[str, Any]) -> Dict[str, set]:
    """V0676 76-SR: per proxy of `f`, the fingerprints of the roots its client CA file (/certs/bundle.0.pem) holds now."""
    out = {}
    for p in PROXIES:
        rc, o = sh(["docker", "exec", f"{f['name']}-{p}", "cat", "/certs/bundle.0.pem"], timeout=30)
        out[f"{f['name']}-{p}"] = pem_fingerprints(o) if rc == 0 else set()
    return out


def missing_roots(held: Dict[str, set], want: Dict[str, set]) -> Dict[str, set]:
    """V0676 76-SR: per proxy, the wanted roots its bundle does not hold yet (an empty dict: every proxy holds its peer's root)."""
    return {k: set(w) - set(held.get(k) or set()) for k, w in want.items() if set(w) - set(held.get(k) or set())}


def wait_for_peer_roots(read, want: Dict[str, set], bound: float = 420, step: float = 10, clock=time.time, sleep=time.sleep):
    """V0676 76-SR (found by the rehearsal 73-R3b, 2026-11-25): wait until every proxy's bundle holds its PEER's own roots, by
    fingerprint, up to `bound` seconds; (True, {}) when they do, else (False, {proxy: missing roots}). A count of roots cannot
    tell: a peer that already holds another frame's roots, or an OLD root of the same trust domain (a frame torn down and stood
    up again), passes a count while it still refuses the new frame (400 "The SSL certificate error")."""
    deadline = clock() + bound
    while True:
        miss = missing_roots(read(), want)
        if not miss:
            return True, {}
        if clock() > deadline:
            return False, miss
        sleep(step)


def peer_list_rows(resp: Any) -> List[Dict[str, Any]]:
    """V0676 76-AR: the rows of an admin peers list, whatever shape it answers in: a list, {"items": [...]} (GET
    /api/v1/admin/federation/peers/all today) or {"peers": [...]}. The rehearsal 73-R3b's rollback read only "peers" and so
    saw NO rows at all: it left a rolled-back frame's peer rows as they were."""
    if isinstance(resp, list):
        return [r for r in resp if isinstance(r, dict)]
    if isinstance(resp, dict):
        for k in ("items", "peers"):
            if isinstance(resp.get(k), list):
                return [r for r in resp[k] if isinstance(r, dict)]
    return []


def rows_naming_frame(rows: List[Dict[str, Any]], *, name: Any, trust_domain: str, url: str = "") -> List[Dict[str, Any]]:
    """V0676 76-AR: a frame's peer rows among `rows`, found by its trust domain, by its address (the host of `url`, any port) or by
    its name (one name or several), ACTIVE rows first. A frame stood up again can sit beside a retired row of the same trust domain at another address
    and a row learned under another name ("Sandbox Regulator" and "sandbox-r"): a rollback must find every one."""
    td = (trust_domain or "").strip().lower()
    host = urllib.parse.urlsplit(url).hostname if url else ""
    names = {str(n).strip().lower() for n in ((name,) if isinstance(name, str) or name is None else name) if n and str(n).strip()}
    out = []
    for r in rows:
        rtd = str(r.get("trust_domain") or "").strip().lower()
        rhost = (urllib.parse.urlsplit(str(r.get("base_url") or "")).hostname or "").lower()
        rname = str(r.get("name") or "").strip().lower()
        if (td and rtd == td) or (host and rhost == host.lower()) or (rname in names):
            out.append(r)
    return sorted(out, key=lambda r: str(r.get("status") or "") != "ACTIVE")


# §MTLSHOPS T3 (2026-09-15): a TLS-only Redis (--port 0) keeps a unix socket inside its container for local tooling; the
# socket takes the same ACL users.
REDIS_SOCKET = "/run/redis/redis.sock"


def registry_redis_password(f: Dict[str, Any]) -> str:
    """The registry's Redis ACL password from the frame's env file (§MTLSHOPS G3); empty for a frame from an older template."""
    url = urllib.parse.urlparse(read_env(os.path.join(f["stack_dir"], ".env.frame-test")).get("FT_REG_REDIS_URL", ""))
    return (url.password or "") if url.username == "registry" else ""


def clear_parked_pulls(f: Dict[str, Any]) -> int:
    """Deletes the registry's parked card-pull keys (db 0). On a frame whose Redis takes ACL users (§MTLSHOPS G3) redis-cli
    authenticates as the registry with the password on stdin, never on a command line. A refusal raises: an
    unauthenticated scan answers NOPERM, which would otherwise read as nothing parked."""
    pw = registry_redis_password(f)
    # §MTLSHOPS T3: a frame whose Redis serves TLS only is asked over its socket; an older frame has none and keeps its port
    script = (f'if [ -S {REDIS_SOCKET} ]; then set -- -s {REDIS_SOCKET} "$@"; fi; '
              + ('read -r REDISCLI_AUTH; export REDISCLI_AUTH; exec redis-cli --no-auth-warning --user registry "$@"' if pw
                 else 'exec redis-cli "$@"'))

    def cli(*args: str) -> Tuple[int, str]:
        r = subprocess.run(["docker", "exec", "-i", f"{f['name']}-redis", "sh", "-c", script, "redis-cli", *args],
                           input=(pw + "\n") if pw else "", capture_output=True, text=True, timeout=30)
        return r.returncode, (r.stdout or "") + (r.stderr or "")

    rc, o = cli("--scan", "--pattern", "registry:federation:cardpull_*")
    if rc != 0 or any(w in o for w in ("NOPERM", "NOAUTH", "WRONGPASS")):
        raise SystemExit(f"federate: {f['name']}-redis refused the parked-pull scan (rc {rc}): {o.strip()[:120]}")
    keys = [k for k in o.split() if k.startswith("registry:federation:")]
    for k in keys:
        cli("del", k)
    return len(keys)


def spire(f: Dict[str, Any], *args: str) -> str:
    rc, o = sh(["docker", "exec", f"{f['name']}-spire-server", "/opt/spire/bin/spire-server", *args], timeout=60)
    return o


def host_pem_roots(pem: str) -> int:
    try:
        return open(pem).read().count("BEGIN CERTIFICATE")
    except OSError:
        return 0


def svid_verifies(f: Dict[str, Any], pem: str) -> bool:
    rc, svid = sh(["docker", "exec", f"{f['name']}-registry", "cat", "/certs/svid.0.pem"], timeout=30)
    if rc != 0 or "BEGIN CERTIFICATE" not in svid:
        return False
    r = subprocess.run(["openssl", "verify", "-CAfile", pem], input=svid, capture_output=True, text=True)
    return r.returncode == 0 and "OK" in r.stdout


def add_peer_ledger_lane(name: str, peer_name: str, peer_es_port: int, *, log_fn=log) -> bool:
    """The console vhost must proxy `/ws/events-<peer>` to the peer's EventStore, or the ledger tile the
    FRESH_NETWORK_JSON entry promises renders EMPTY (a `ws_path` is same-origin; runbook §10.3b, §FRAMELIC's
    "always the allow same origin problem"). The SECOND frame renders the lane at birth (--peer-ledger is
    derived from --federate-with); the FIRST frame was rendered before the peer existed, so the lane is
    inserted into its rendered vhost here, before the last `location / {` of the file. Idempotent."""
    path = os.path.join(extras.NGINX_AVAIL, f"{name}-theprotocol")
    if not os.path.exists(path):
        log_fn(f"federate: {name} has no rendered console vhost (--render-vhosts unset) — no ledger lane to add")
        return False
    s = open(path).read()
    if f"location /ws/events-{peer_name} " in s:
        return False
    block = extras._peer_ledger_block({peer_name: int(peer_es_port)})
    idx = s.rfind("\n    location / {")
    if idx < 0:
        log_fn(f"federate: {path} has no `location / {{` anchor — ledger lane for {peer_name} NOT added"); return False
    extras._bak(path, f"lane-{peer_name}")
    open(path, "w").write(s[:idx + 1] + block + s[idx + 1:])
    rc = subprocess.run(["nginx", "-t"], capture_output=True, text=True)
    if rc.returncode != 0:
        raise SystemExit(f"federate: nginx -t failed after adding /ws/events-{peer_name} to {path}: {rc.stderr[-300:]}")
    subprocess.run(["nginx", "-s", "reload"], check=True)   # the binary, not the unit: the edge runs in a container (nginx is its shim)
    log_fn(f"federate: console vhost {name}-theprotocol now proxies /ws/events-{peer_name} → 127.0.0.1:{peer_es_port}")
    return True


# ── the step ─────────────────────────────────────────────────────────────────────────────────────

def write_post_approve_envs(me: Dict[str, Any], peer: Dict[str, Any], cap: str, *, replace: bool,
                            log_fn=None) -> Dict[str, List[str]]:
    """Step 3 on BOTH frames, each env's bak first: the post-approve keys about the other frame (post_approve_env) and, on a
    frame with an @fx_router DID, the other frame on its TEG's FX list (teg_fx_peer_env). Each env is read back for what the
    merges must have written, and the step refuses when a merge matched nothing. Returns {frame name: changed keys}."""
    _log = log_fn or log
    changed: Dict[str, List[str]] = {}
    for f, other in ((me, peer), (peer, me)):
        envp = os.path.join(f["stack_dir"], ".env.frame-test")
        bak = f"{envp}.bak-pre-federate-{other['name']}"
        if not os.path.exists(bak):
            subprocess.run(["cp", "-a", envp, bak], check=True)
        txt = open(envp).read()
        txt, keys = post_approve_env(txt, other)
        txt, teg_keys = teg_fx_peer_env(txt, f, other, cap, replace=replace)
        keys = keys + teg_keys
        if keys:
            open(envp, "w").write(txt)
        changed[f["name"]] = keys
        if not other.get("router_did", "").startswith("did:"):
            _log(f"federate: {other['name']} has no @fx_router DID in its env — {f['name']} gets no FX keys for it (no route to nobody)")
        _log(f"federate: [{f['name']}] env keys changed for {other['name']}: {keys or 'none (already there)'}")
        # read-back: the merge that matched nothing is the class this driver keeps paying for
        back = open(envp).read()
        for k in ("FT_ES_CROSS_FRAME_PEERS", "FT_ES_KNOWN_INTERNAL_SERVICES", "FT_TRUSTED_SPIFFE_DOMAINS"):
            v = env_get(back, k) or ""
            needle = {"FT_ES_CROSS_FRAME_PEERS": other["td"] + "|", "FT_ES_KNOWN_INTERNAL_SERVICES": f"{other['name']}-registry",
                      "FT_TRUSTED_SPIFFE_DOMAINS": other["td"]}[k]
            if needle not in v:
                raise SystemExit(f"federate: [{f['name']}] {k} does not carry {needle!r} after the merge — refusing")
        if str(f.get("router_did") or "").startswith("did:"):
            entry = fx_peer_entry(back, other["td"])
            if not entry:
                raise SystemExit(f"federate: [{f['name']}] {TEG_FX_PEERS_KEY} does not name {other['td']} after the merge — "
                                 f"refusing (its TEG would refuse {other['name']}'s FX calls)")
            _log(f"federate: [{f['name']}] its TEG names {other['name']} as an FX peer: {entry} (units per 24 h"
                 f"{'' if TEG_FX_PEERS_KEY in teg_keys else ', kept as it was'})")
        else:
            _log(f"federate: [{f['name']}] has no @fx_router DID — its TEG names no FX peer for {other['name']}")
    return changed


def verify_layers(me: Dict[str, Any], tok: str, peer: Dict[str, Any]) -> Dict[str, Any]:
    row = peer_row(me, tok, peer["td"])
    fed = spire(me, "federation", "list"); bl = spire(me, "bundle", "list")
    ent = spire(me, "entry", "show", "-spiffeID", f"spiffe://{me['td']}/service/{me['name']}-registry")
    st, sa = http("GET", f"http://127.0.0.1:{me['es_port']}/api/v1/projections/supply-audit", timeout=30)
    delta = (sa.get("delta"), sa.get("status")) if isinstance(sa, dict) else (None, f"HTTP {st}")
    return {
        "peer_row": bool(row) and row.get("hop_distance") == 1 and str(row.get("base_url", "")).endswith(":8443"),
        "peer_row_detail": {k: row.get(k) for k in ("id", "name", "status", "base_url", "hop_distance")},
        "federation_list": peer["td"] in fed, "bundle_list": peer["td"] in bl,
        "entry_federates_with": ("FederatesWith" in ent and peer["td"] in ent),
        # the admin peers rail carries no card body; the card sync stamps `last_synced_at` on every OK
        # (measured: the row gained it the minute `[RegistryCardSync] peer=… OK` was logged)
        "cached_card": bool(row.get("last_synced_at") or row.get("cached_registry_card")) if row else False,
        "delta": delta,
    }


def run(args, ctx, meta, ports: Dict[str, int], log_fn=None) -> Dict[str, Any]:
    """Called by the driver at the `federate` step, on the frame the driver is standing up (`me`)."""
    _log = log_fn or log
    me = frame_facts(ctx.stack_dir_host)
    # V0686 86-NW: before anything is read from or written into a frame, each frame of this step states it is a sandbox
    refused = [why for why in (sandbox_refusal(f) for f in [me] + [frame_facts(d) for d in args.federate_with]) if why]
    if refused:
        for why in refused:
            _log(f"federate: REFUSED — {why}")
        raise SystemExit(2)
    me["registry_port"] = ports.get("registry", me["registry_port"]); me["es_port"] = ports.get("es", me["es_port"])
    record: Dict[str, Any] = {"frame": me["name"], "peers": {}, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    anchor_ccy = (getattr(args, "fx_anchor", "") or "").upper()
    try:
        fx_cap, fx_cap_given = fx_peer_cap(getattr(args, "fx_peer_cap", ""))
    except ValueError as exc:
        raise SystemExit(f"federate: {exc}")
    order = list(args.federate_with)
    # V0686 86-NW: each frame's licence facts once up front (licence_facts stops the step on a route that answers for
    # another trust domain), and one network's genesis at most among them
    peer_lics = [(d, licence_facts(frame_facts(d))) for d in order]
    first_lic = licence_facts(me)
    why = genesis_count_refusal([(me["name"], first_lic)] + [(frame_facts(d)["name"], lic) for d, lic in peer_lics])
    if why:
        _log(f"federate: REFUSED — {why}")
        raise SystemExit(2)
    if len(order) > 1:   # V0686 86-NW: a frame without a network licence federates with the genesis first
        given = order
        order = genesis_order(first_lic, peer_lics)
        if order != given:
            _log(f"federate: {me['name']} holds no network licence: the network's genesis {frame_facts(order[0])['name']} "
                 f"first (it issues that licence), then the others in the order given")
    for peer_dir in order:
        peer = frame_facts(peer_dir)
        _log(f"federate: {me['name']} ({me['td']}) with {peer['name']} ({peer['td']}) from {peer_dir}")
        # 0. preconditions — against the federated client-CA file OF THIS PAIR'S IDENTITY NET (one per net,
        # sidecars.federated_bundle_for_net), never the production pair's file
        pem = extras.FEDERATED_BUNDLE_PEM
        bundle_lines: List[Tuple[str, str]] = []
        try:
            _sc_spec = _ilu.spec_from_file_location("sidecars", os.path.join(_HERE, "sidecars.py"))
            _sc = _ilu.module_from_spec(_sc_spec); _sc_spec.loader.exec_module(_sc)   # type: ignore[union-attr]
            _m = _sc.load()
            if me.get("identity_net"):
                pem = _sc.federated_bundle_for_net(_m, me["identity_net"])[1]
            # V0686 86-NW: two frames whose store vhosts verify with different files get each other's root first
            bundle_lines = wire_bundle_lists(me, peer, _sc, _m, log_fn=_log)
        except SystemExit as exc:
            if exc.code == 2:
                raise
            _log("federate: no sidecar manifest — the precondition reads the default federated bundle")
        _log(f"federate: client-CA file for net {me.get('identity_net') or '(none)'}: {pem} ({host_pem_roots(pem)} root(s))")
        problems = classify_preconditions(me, peer, peer_health=_code(f"{base(peer)}/health"),
                                          my_svid_verifies=svid_verifies(me, pem), federated_pem_roots=host_pem_roots(pem))
        if problems:
            for p in problems:
                _log(f"federate: REFUSED — {p}")
            raise SystemExit(2)
        my_tok, peer_tok = login(me), login(peer)
        # 1. the dance, both directions, then resync both
        # §FEDLICENCE: each invitation carries the described frame's licence facts; the genesis issues an unlicensed
        # frame its licence (--federate-licence-plan), and admits it FIRST, so the frame holds its licence before it
        # approves the genesis; a licence the callback did not deliver is installed here.
        plan = (getattr(args, "federate_licence_plan", "") or "").strip().lower()
        my_lic, peer_lic = licence_facts(me), licence_facts(peer)
        # V0686 86-NW: a frame joining the genesis gets the network's licence settings (the genesis pinned) and its
        # licence-signing key here; a pair this step cannot federate in an enforcing network is refused with the order
        toks = {me["name"]: my_tok, peer["name"]: peer_tok}
        for j, g in ((me, peer), (peer, me)):
            lic_j, lic_g = licence_facts(j), licence_facts(g)
            if write_licence_env(j, licence_env_plan(j, lic_j, g, lic_g), g["name"], log_fn=_log):
                compose_recreate(j, "registry"); health_after_recreate(j, "registry")
                toks[j["name"]] = login(j)
                reinstall_held_licence(j, toks[j["name"]], licence_facts(j), lic_g, log_fn=_log)
        my_tok, peer_tok = toks[me["name"]], toks[peer["name"]]
        my_lic, peer_lic = licence_facts(me), licence_facts(peer)
        refusal = genesis_first_refusal(me, my_lic, peer, peer_lic, plan)
        if refusal:
            _log(f"federate: REFUSED — {refusal}")
            raise SystemExit(2)
        for x, xl, yl in ((me, my_lic, peer_lic), (peer, peer_lic, my_lic)):
            if is_joiner(xl) and (yl or {}).get("state") == "genesis":
                ensure_licence_key(x, toks[x["name"]], xl, log_fn=_log)
        my_lic, peer_lic = licence_facts(me), licence_facts(peer)
        if my_lic or peer_lic:
            _log(f"federate: licences: {me['name']} {my_lic.get('state') or '-'}, {peer['name']} {peer_lic.get('state') or '-'}"
                 f"{', plan ' + plan if plan else ''}")

        def _me_approves():
            out = ensure_approved(me, my_tok, peer, f"§ONESHOT federate {me['name']}<->{peer['name']}",
                                  described_lic=peer_lic, approver_lic=my_lic, plan=plan,
                                  bundle_url=invitation_bundle_url(me, peer))
            done = install_issued_licence(me, peer, peer_tok, out[3])
            if done:
                _log(f"federate: [{peer['name']}] network licence {done}")
            return out

        def _peer_approves():
            out = ensure_approved(peer, peer_tok, me, f"§ONESHOT federate {peer['name']}<->{me['name']}",
                                  described_lic=my_lic, approver_lic=peer_lic, plan=plan,
                                  bundle_url=invitation_bundle_url(peer, me))
            done = install_issued_licence(peer, me, my_tok, out[3])
            if done:
                _log(f"federate: [{me['name']}] network licence {done}")
            return out

        if genesis_first(my_lic, peer_lic):
            pid_on_peer, key_for_me, reused_b, _ = _peer_approves()
            pid_on_me, key_for_peer, reused_a, _ = _me_approves()
        else:
            pid_on_me, key_for_peer, reused_a, _ = _me_approves()
            pid_on_peer, key_for_me, reused_b, _ = _peer_approves()
        if pid_on_me: resync_es(me, my_tok, pid_on_me)
        if pid_on_peer: resync_es(peer, peer_tok, pid_on_peer)
        # V0686 86-NW: two SPIRE servers on one network fetch each other's bundle by container name, whatever address
        # an approve or its callback left in the relationship
        aligned = (align_relationships(me, peer, log_fn=_log)
                   if not production_pair(me, peer) and shares_network(f"{me['name']}-spire-server", f"{peer['name']}-spire-server") else {})
        # 2. the licences the callback never delivers
        if key_for_peer and not peer["has_license"]:
            seed_license(peer, key_for_peer, issuer=me["name"]); peer["has_license"] = True
        if key_for_me and not me["has_license"]:
            seed_license(me, key_for_me, issuer=peer["name"]); me["has_license"] = True
        # 3. the post-approve env on both, baks first (the peer on each FX-armed frame's TEG with it)
        changed = write_post_approve_envs(me, peer, fx_cap, replace=fx_cap_given, log_fn=_log)
        # 3b. the same-origin ledger lane on BOTH consoles (the first frame's vhost predates the peer)
        for f, other in ((me, peer), (peer, me)):
            if other.get("es_port"):
                add_peer_ledger_lane(f["name"], other["name"], other["es_port"], log_fn=_log)
        # 4. recreate --no-deps, both frames, ES then TEG then registry
        for f in (me, peer):
            for suffix in RECREATE_ORDER:
                compose_recreate(f, suffix); health_after_recreate(f, suffix)
        # 5. each proxy holds its PEER's own roots, by fingerprint (V0676 76-SR), THEN the reload; else clear the parked keys
        cleared = False
        r_me, r_peer = own_roots(me), own_roots(peer)
        if r_me and r_peer:
            want_fp = {f"{me['name']}-{p}": r_peer for p in PROXIES}
            want_fp.update({f"{peer['name']}-{p}": r_me for p in PROXIES})
            ok_fp, miss = wait_for_peer_roots(lambda: {**proxy_fingerprints(me), **proxy_fingerprints(peer)}, want_fp, bound=420)
            if ok_fp:
                _log(f"federate: each proxy holds its peer's own roots ({len(r_me)} of {me['name']}, {len(r_peer)} of {peer['name']}, "
                     f"by fingerprint): {proxy_roots(me) | proxy_roots(peer)}")
            else:
                n = clear_parked_pulls(me) + clear_parked_pulls(peer)
                _log(f"federate: after 420 s these proxies still lack their peer's root: "
                     f"{ {k: sorted(x[:12] for x in v) for k, v in miss.items()} } — cleared {n} parked pull key(s); continuing")
                cleared = True
        else:   # a SPIRE server that cannot be read: the older count rule, said so
            _log(f"federate: a frame's own roots could not be read from its SPIRE server ({me['name']}: {len(r_me)}, {peer['name']}: "
                 f"{len(r_peer)}); falling back to counting two roots per proxy")
            deadline = time.time() + 420
            while True:
                roots = {}; roots.update(proxy_roots(me)); roots.update(proxy_roots(peer))
                if all(v >= 2 for v in roots.values()):
                    _log(f"federate: proxies at 2+ roots: {roots}"); break
                if time.time() > deadline:
                    n = clear_parked_pulls(me) + clear_parked_pulls(peer)
                    _log(f"federate: proxies still at {roots} after 420 s — cleared {n} parked pull key(s); continuing")
                    cleared = True; break
                time.sleep(10)
        rel = {}; rel.update(reload_proxies(me)); rel.update(reload_proxies(peer))
        _log(f"federate: proxies reloaded AFTER they hold the peer's root, so they serve it now rather than at their next "
             f"scheduled reload (rc per proxy): {rel}")
        # 6. keepers on both, then the rates
        anchor = ""
        if peer.get("router_did", "").startswith("did:") and me.get("router_did", "").startswith("did:"):
            # --fx-anchor, else the network's anchor as the peer's keeper holds it (V0680 80-FX), else the peer's ticker (a fresh peer)
            anchor = anchor_ccy or network_anchor(peer, peer_tok) or peer["ticker"]
            for f, tok in ((me, my_tok), (peer, peer_tok)):
                st, r = http("PUT", f"{base(f)}/api/v1/teg/fx/reserve-keeper", keeper_body(f["ticker"], anchor), headers=hdr(tok), timeout=60)
                _log(f"federate: [{f['name']}] reserve keeper PUT (anchor {anchor}): HTTP {st}")
                if st >= 300:
                    raise SystemExit(f"federate: keeper PUT on {f['name']} refused HTTP {st}: {str(r)[:160]}")
            def rates(f):
                st, r = http("GET", f"{base(f)}/api/v1/teg/fx/rates", timeout=30)
                ok = isinstance(r, dict) and bool(r.get("available"))
                return ok, f"{f['name']} available={r.get('available') if isinstance(r, dict) else st} pairs={len(r.get('pairs') or []) if isinstance(r, dict) else 0}"
            toks = {me["name"]: my_tok, peer["name"]: peer_tok}

            def pull(f):
                st, _r = http("POST", f"{base(f)}/api/v1/federation/sync/trigger", {"cascade": False}, headers=hdr(toks[f["name"]]), timeout=30)
                _log(f"federate: [{f['name']}] card sync asked for: HTTP {st}")
            for f in (me, peer):
                if not wait(f"{f['name']} /fx/rates (its first read of the peer's card, then the rates; up to {RATES_WAIT_TRIES * RATES_WAIT_SLEEP // 60} minutes)",
                            rates_wait_fn(lambda f=f: rates(f), lambda f=f: pull(f)), RATES_WAIT_TRIES, RATES_WAIT_SLEEP):
                    raise SystemExit(f"federate: {f['name']} never answered /fx/rates available:true")
        else:
            _log("federate: FX pool not armed (a router DID is missing on one side) — the pair federates without FX")
        # 7. verify the three layers on both sides
        vm, vp = verify_layers(me, my_tok, peer), verify_layers(peer, peer_tok, me)
        for who, v in ((me["name"], vm), (peer["name"], vp)):
            _log(f"federate: [{who}] peer_row={v['peer_row']} {v['peer_row_detail']} federation_list={v['federation_list']} "
                 f"bundle_list={v['bundle_list']} entry_federates_with={v['entry_federates_with']} cached_card={v['cached_card']} delta={v['delta']}")
        missing = [f"{who}:{k}" for who, v in ((me["name"], vm), (peer["name"], vp))
                   for k in ("peer_row", "federation_list", "bundle_list", "entry_federates_with") if not v[k]]
        for who, v in ((me["name"], vm), (peer["name"], vp)):
            d = v["delta"]
            if not (d and str(d[1]).upper() == "OK" and float(d[0] or 0) == 0.0):
                missing.append(f"{who}:delta={d}")
        if missing:
            raise SystemExit(f"federate: the pair is NOT federated — missing: {missing}")
        # the cached card arrives with the next sync cycle; wait for it, it is what discovery renders from
        def cards():
            a = verify_layers(me, my_tok, peer)["cached_card"]; b = verify_layers(peer, peer_tok, me)["cached_card"]
            return (a and b, f"{me['name']}:{a} {peer['name']}:{b}")
        wait("cached registry cards both ways", cards, 24, 15)
        record["peers"][peer["name"]] = {"td": peer["td"], "stack_dir": peer["stack_dir"], "peer_row_on_me": pid_on_me,
                                         "peer_row_on_peer": pid_on_peer, "reused": [reused_a, reused_b],
                                         "env_changed": changed, "parked_keys_cleared": cleared,
                                         "fx_anchor": anchor or None, "verified": {me["name"]: vm, peer["name"]: vp},
                                         "bundle_lines_added": bundle_lines, "relationships_aligned": aligned}
        # 8. the record, on both stacks
        for f in (me, peer):
            p = os.path.join(f["stack_dir"], "federation.json")
            cur = json.load(open(p)) if os.path.exists(p) else {"frame": f["name"], "peers": {}}
            other = peer if f is me else me
            cur["peers"][other["name"]] = {"td": other["td"], "stack_dir": other["stack_dir"], "at": record["at"],
                                           "fx_anchor": anchor or None, "bundle_lines_added": bundle_lines}
            open(p, "w").write(json.dumps(cur, indent=1))
        _log(f"federate: {me['name']} <-> {peer['name']} FEDERATED (three layers both sides, Δ=0 both ledgers)")
    return record
