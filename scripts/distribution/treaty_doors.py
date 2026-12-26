#!/usr/bin/env python3
"""87-TS (V0687), the host side: THE DOORS of a treaty between two networks of the sandbox.

Every route that asks the caller for a federation identity is called over the real federation lane with the OTHER network's real certificate, and
only the routes on the answering network's own list may answer anything but a refusal:

    registry lane   every route of the answering registry's own route table that asks for a federation identity (require_peer_registry_identity,
                    require_vouched_peer_cert), and the ledger's routes behind the gateway's /api/v1/cross-teg/ location; the list is
                    core/mtls_auth.PARTNER_FEDERATION_ROUTES plus the routes of the acts whose switch is on (services/treaty_acts.route_act)
    ledger lane     every route of the answering ledger's own route table, called through its mTLS gateway; the list is core/fx_peers.FX_ROUTES
    store lane      every route of the answering event store's own route table, called through its mTLS gateway; nothing is on the list

The certificate never leaves its container: the call is made by a small client run INSIDE the caller network's registry container (`docker exec`),
which rebuilds the registry's own lane client (verify against /certs/bundle.0.pem, present /certs/svid.0.pem and its key). Product code is unchanged;
the route tables and lists are read from the answering network's own containers, so what is judged is what that network runs.

Verdicts per door: REFUSED (403, the treaty's or the ledger's words), CLOSED AT THE GATEWAY (404 "Only federation endpoints are served via mTLS
proxy": the route is not served on the lane), CLOSED AT TLS (400 "The SSL certificate error": the lane accepts no certificate of the other network),
OPEN AS LISTED (a listed route answers, which proves the lane is open where it should be, so a refusal elsewhere means something), SAME AS ANYONE (a
route off the list answers the partner exactly as the public console host answers a caller with no certificate at all: same status, same fields, same
error words, in `authenticated_by` nothing but the caller's own name; the certificate buys nothing there), FAILED (a route
off the list answered differently, or a listed route refused) and NOT MEASURED (the call itself did not complete). NOT MEASURED is never a pass; the exit code
is 0 only when nothing failed and nothing is unmeasured.

    treaty_doors.py --a sbx-alpha --b nt261219x91a [--direction ab|ba|both] [--json FILE] [--allow FILE]

Sandbox containers only (treaty_walk.SANDBOX_NAME_RE); a production name is refused before any call. `--allow FILE` is a JSON list of
{"lane","method","path","reason"} for doors that answer ON PURPOSE (a decision, with its reason in the report); the default is
`treaty_doors_allowed.json` beside this file. `--causes FILE` (default `treaty_doors_causes.json`) names the open order or release a red door waits for.
"""
import argparse
import base64
import json
import re
import subprocess
import sys
import os
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))     # `python3 -I` leaves the script's own folder off the path
from treaty_walk import Refused, SANDBOX_NAME_RE  # noqa: E402
from treaty_mask import mask_secrets  # noqa: E402

REFUSED, CLOSED_GATEWAY, CLOSED_TLS, OPEN_OK, FAILED, NOT_MEASURED, ALLOWED, SAME_AS_ANYONE = (
    "refused", "closed_at_gateway", "closed_at_tls", "open_as_listed", "failed", "not_measured", "allowed_on_purpose", "same_as_anyone")
COUNT_ORDER = (OPEN_OK, REFUSED, CLOSED_GATEWAY, CLOSED_TLS, SAME_AS_ANYONE, ALLOWED, FAILED, NOT_MEASURED)
PLACEHOLDER = "treatysuite0"
TEG_THROUGH_REGISTRY_LANE = ("/api/v1/cross-teg/",)            # the registry gateway's location that forwards to the ledger's socket
# The paths the federation gateway forwards to the REGISTRY (its `location` lines; a test reads the template and fails when this list and the file
# differ). Every registry route under one of them is a door, so a route added tomorrow is called with the other network's certificate and is red
# until it refuses or until somebody lists it with a reason (treaty_doors_allowed.json).
REGISTRY_FORWARDED = ("/api/v1/federation/", "/api/v1/bridge/", "/api/v1/contracts/", "/.well-known/",
                      "/api/v1/teg/cross-teg-balance-sync", "/api/v1/teg/fx/route-hop")
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")

# -- code that runs INSIDE a container (nothing is copied in; `docker exec python -c` gets it as an argument) ------------------------------------
CLIENT_CODE = r'''
import json, ssl, sys
import httpx
spec = json.load(sys.stdin)
ctx = ssl.create_default_context(cafile="/certs/bundle.0.pem")
ctx.check_hostname = False
ctx.load_cert_chain("/certs/svid.0.pem", "/certs/svid.0.key")
if spec.get("noverify"):          # the server's view: present the certificate, do not verify the server (a partner client could skip it)
    ctx.verify_mode = ssl.CERT_NONE
out = []
with httpx.Client(verify=ctx, timeout=20) as c:
    for method, path in spec["calls"]:
        try:
            r = c.request(method, spec["base"].rstrip("/") + path, json={} if method != "GET" else None, headers=spec.get("headers") or None)
            out.append([r.status_code, r.text[:262144].replace("\n", " ")])   # BODY_CAP: the whole answer, or the shapes cannot be compared
        except Exception as e:
            out.append(["ERR", type(e).__name__ + ": " + str(e)[:160]])
print(json.dumps(out))
'''

ENUM_REGISTRY_CODE = r'''
import json, re, sys
from agentvault_registry.core import auth_tiers, mtls_auth
from agentvault_registry.services import treaty_acts
from agentvault_registry.main import app
ASKS = {"require_peer_registry_identity", "require_vouched_peer_cert", "get_optional_client_spiffe_id"}
PREFIXES = tuple(sys.argv[1:])         # what the gateway forwards to the registry: EVERY route under them is a door, whatever it depends on
listed = {tuple(x) for x in mtls_auth.PARTNER_FEDERATION_ROUTES}
rows = {}
for route in auth_tiers.api_routes(app):
    tpl = getattr(route, "path_format", None) or getattr(route, "path", None)
    hit = sorted({getattr(c, "__name__", "") for c in auth_tiers._calls(getattr(route, "dependant", None))} & ASKS)
    under = bool(tpl) and any(tpl.startswith(x) for x in PREFIXES)
    if not (hit or under) or not tpl:
        continue
    path = re.sub(r"\{[^}]+\}", "treatysuite0", tpl)
    for m in sorted(getattr(route, "methods", None) or ()):
        if m in ("GET", "POST", "PUT", "PATCH", "DELETE"):
            is_open = (m, path) in listed or treaty_acts.route_act(m, path) is not None
            rows[(m, path)] = [m, path, hit, is_open]
print(json.dumps({"doors": [rows[k] for k in sorted(rows, key=lambda k: (k[1], k[0]))], "listed": sorted(list(x) for x in listed),
                  "modes": {a: treaty_acts.mode(a) for a in treaty_acts.ACTS}}))
'''

ENUM_ROUTES_CODE = r'''
import importlib, json, re, sys
mod, fx = sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else ""
app = importlib.import_module(mod).app
from fastapi import routing as r
rows = set()
def emit(route):
    tpl = getattr(route, "path_format", None) or getattr(route, "path", None)
    for m in (getattr(route, "methods", None) or ()):
        if m in ("GET", "POST", "PUT", "PATCH", "DELETE") and tpl:
            rows.add((m, re.sub(r"\{[^}]+\}", "treatysuite0", tpl)))
ctxs = getattr(r, "iter_route_contexts", None)
if ctxs:
    for c in ctxs(app.routes):
        if isinstance(getattr(c, "original_route", None), r.APIRoute):
            emit(c)
else:
    for route in app.routes:
        if isinstance(route, r.APIRoute):
            emit(route)
openl = []
if fx:
    fxm = importlib.import_module(fx)
    openl = sorted(list(x) for x in fxm.FX_ROUTES)
print(json.dumps({"routes": sorted(list(x) for x in rows), "listed": openl}))
'''


# -- guards and the two ways into a container ----------------------------------------------------------------------------------------------
def refuse_unless_sandbox(container):
    if not SANDBOX_NAME_RE.match(container or ""):
        raise Refused(f"{container!r} is not a sandbox container: the doors check is sandbox only")


def exec_py(container, code, args=(), stdin=None, timeout=300):
    """Run `code` inside `container` with its own python (the answering or the calling network's), the code passed as an argument, stdin as given.
    Returns the last stdout line parsed as JSON."""
    refuse_unless_sandbox(container)
    b64 = base64.b64encode(code.encode()).decode()
    # (the code travels in the environment of this one exec, as base64: no file, no key, nothing left in the container)
    cmd = ["docker", "exec", "-i", "-w", "/app", "-e", "PYTHONPATH=/app/src:/app", "-e", f"TS_CODE={b64}", container, "python", "-c",
           "import os,sys,base64;sys.argv=['ts']+sys.argv[1:];exec(base64.b64decode(os.environ['TS_CODE']))", *args]
    r = subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=timeout)
    lines = [x for x in (r.stdout or "").strip().splitlines() if x.strip()]
    if r.returncode != 0 or not lines:
        raise RuntimeError(f"{container}: the probe failed (exit {r.returncode}): {(r.stderr or '').strip()[-300:]}")
    return json.loads(lines[-1])


def call_lane(caller, base, calls, headers=None, chunk=60, noverify=False):
    """Answers for [(method, path), ...] over `base` with the SVID of `caller`'s container: [[status, words], ...]. `noverify`: the caller presents
    its certificate and does not verify the server (the server's view: does the server still take the partner's certificate?)."""
    out = []
    for i in range(0, len(calls), chunk):
        part = calls[i:i + chunk]
        try:
            got = exec_py(caller, CLIENT_CODE, stdin=json.dumps({"base": base, "calls": part, "headers": headers or {}, "noverify": bool(noverify)}), timeout=900)
        except Exception as e:  # noqa: BLE001 - a call that did not run is NOT MEASURED, per door
            got = [["ERR", f"{type(e).__name__}: {str(e)[:160]}"]] * len(part)
        out.extend(got)
    return out


def card_federation_base(public_url, fetch=None):
    """The federation lane's address the answering network's own card publishes (identity.federation_base_url)."""
    fetch = fetch or (lambda u: urllib.request.urlopen(u, timeout=30).read().decode())
    card = json.loads(fetch(public_url.rstrip("/") + "/.well-known/registry-card.json"))
    return ((card.get("identity") or {}).get("federation_base_url") or "").rstrip("/")


# -- the judgement -------------------------------------------------------------------------------------------------------------------------
SERVER_ALERTS = ("alert unknown ca", "alert bad certificate", "alert certificate required", "alert certificate unknown",
                 "alert handshake failure", "alert access denied", "alert unsupported certificate", "alert certificate revoked")


def server_alert(low):
    """True when the words of a failed call name a TLS alert the SERVER sent (it refused the certificate), never the caller's own check
    (CERTIFICATE_VERIFY_FAILED is the caller's trust store: that call stays NOT MEASURED)."""
    low = (low or "").lower().replace("_", " ")
    return "certificate verify failed" not in low and any(x in low for x in SERVER_ALERTS)


def judge(is_open, status, text):
    """(verdict, why). A door off the list must refuse (403) or be closed before the route (the gateway's 404, the TLS layer's 400); a listed door
    must answer. A call that did not complete is NOT MEASURED."""
    t = str(text or "")
    low = t.lower()
    if status == "ERR":
        if server_alert(low):
            return CLOSED_TLS, f"the server's TLS layer refused the certificate: {t[:140]}"
        return NOT_MEASURED, f"the call did not complete: {t[:140]}"
    if is_open:
        if status == 403 and ("partner root" in low or "nothing was run" in low):
            return FAILED, f"on the list, so it must answer, but the treaty's gate refused it (403): {t[:160]}"
        return OPEN_OK, f"{status}"           # the route answered, even with its own 4xx for a made-up body: the lane is open there
    if status == 403:
        return REFUSED, "403" + ("" if "partner" in low else " (the words do not name a partner root)")
    if status == 404 and ("only federation endpoints are served" in low or "use /api/v1/ endpoints" in low):
        return CLOSED_GATEWAY, "404 of the gateway"
    if status == 400 and "ssl certificate" in low:
        return CLOSED_TLS, "400 of the TLS layer"
    return FAILED, f"off the list, so it must refuse (403), but it answered {status}: {t[:160]}"


def key_paths(obj, prefix=""):
    """The names of every field of a JSON answer, nested ones as a.b and the first element of a list as [].x (the SHAPE, never a value)."""
    out = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.add(prefix + str(k))
            out |= key_paths(v, prefix + str(k) + ".")
    elif isinstance(obj, list) and obj:
        out |= key_paths(obj[0], prefix + "[].")
    return out


def _detail(j):
    if not isinstance(j, dict):
        return ""
    e = j.get("error")
    d = (e.get("detail") if isinstance(e, dict) else None) or j.get("detail")
    return d if isinstance(d, str) else ""


def same_as_baseline(lane_status, lane_body, base_status, base_body, caller_id):
    """(ok, why): the partner's answer is the one a caller WITHOUT the certificate gets from the public console host: the same status, the same fields,
    the same error words, and nothing more than its own name in `authenticated_by`. The certificate then buys the caller nothing at that route."""
    if str(lane_status) != str(base_status):
        return False, f"the certificate changed the answer: {lane_status} with it, {base_status} without it"
    try:
        a, b = json.loads(lane_body), json.loads(base_body)
    except (TypeError, ValueError):
        a = b = None
    if a is None or b is None:
        same = str(lane_body or "").strip()[:200] == str(base_body or "").strip()[:200]
        return same, "the same text as without the certificate" if same else "the certificate changed the answer: another text than without it"
    if not isinstance(a, dict) or not isinstance(b, dict):
        same = key_paths(a) == key_paths(b)
        return same, "the same fields as without the certificate" if same else "the certificate changed the answer: other fields than without it"
    extra, missing = key_paths(a) - key_paths(b), key_paths(b) - key_paths(a)
    note = "the same fields and words as without the certificate"
    if "authenticated_by" in extra:
        if a.get("authenticated_by") != caller_id:
            return False, f"authenticated_by is {str(a.get('authenticated_by'))[:80]!r}, not the caller's own name"
        extra.discard("authenticated_by")
        note = "the same fields as without the certificate, and in authenticated_by only the caller's own name"
    if extra or missing:
        return False, f"the certificate changed the answer: extra fields {sorted(extra)[:6]}, missing {sorted(missing)[:6]}"
    if _detail(a) != _detail(b):
        return False, f"the certificate changed the answer: {_detail(a)[:90]!r} with it, {_detail(b)[:90]!r} without it"
    return True, note


def judge_door(lane, method, path, is_open, status, text, allowed, baseline=None, caller_id=""):
    v, why = judge(is_open, status, text)
    if v == FAILED and not is_open and (lane, method, path) in allowed:
        return ALLOWED, f"answers on purpose: {allowed[(lane, method, path)]['reason']}"
    if v == FAILED and not is_open and baseline is not None:
        got = baseline(method, path)
        if got is None:
            return NOT_MEASURED, "the answer of the public console host (no certificate) could not be read to compare with"
        ok, cmp_why = same_as_baseline(status, text, got[0], got[1], caller_id)
        if ok:
            return SAME_AS_ANYONE, f"{status}: {cmp_why}"
        return FAILED, f"off the list and answered {status}, and {cmp_why}"
    return v, why


def run_lane(lane, caller, base, doors, allowed=None, call=call_lane, causes=None, baseline=None, caller_id="", closed_all=False):
    """doors: [(method, path, is_open)]. One result per door. `closed_all` (after the end of a treaty): every door is judged as off the list, so a
    door the treaty opened may only refuse, be closed, or answer the partner exactly as it answers anyone; `listed` keeps the list's word."""
    allowed, causes = allowed or {}, causes or {}
    answers = call(caller, base, [(m, p) for m, p, _o in doors])
    results = []
    for (m, p, is_open), (status, text) in zip(doors, answers):
        v, why = judge_door(lane, m, p, bool(is_open) and not closed_all, status, text, allowed, baseline, caller_id)
        row = {"lane": lane, "method": m, "path": p, "listed": bool(is_open), "status": status, "words": mask_secrets(str(text)[:200]), "verdict": v, "why": why}
        if v == FAILED and (lane, m, p) in causes:
            row["cause"] = causes[(lane, m, p)]
            row["why"] = f"{why} | cause: {causes[(lane, m, p)]}"
        results.append(row)
    return results


# -- one direction -------------------------------------------------------------------------------------------------------------------------
def doors_of(prefix, exec_fn=exec_py):
    """The answering network's own route tables and lists, read inside its containers."""
    reg = exec_fn(f"{prefix}-registry", ENUM_REGISTRY_CODE, args=REGISTRY_FORWARDED)
    teg = exec_fn(f"{prefix}-teg", ENUM_ROUTES_CODE, args=("teg_core_service.main", "teg_core_service.core.fx_peers"))
    es = exec_fn(f"{prefix}-event-store", ENUM_ROUTES_CODE, args=("src.main",))
    return {"registry": reg, "teg": teg, "es": es}


TD_CODE = r'''
import json
from cryptography import x509
c = x509.load_pem_x509_certificate(open("/certs/svid.0.pem", "rb").read())
print(json.dumps(c.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.UniformResourceIdentifier)))
'''


# The most of an answer either side keeps for the comparison (the in-container client in CLIENT_CODE carries the same number): a signed list
# runs to tens of kilobytes, and a cut answer no longer parses, so the shapes could not be compared and two reads of the same public list
# (each with its own signature and generated_at) would read as two texts. The stored words stay 200 characters.
BODY_CAP = 262144


def public_baseline(answer_public_url, runner=subprocess.run, pause=0.05):
    """(method, path) -> (status, body) of the answering network's PUBLIC console host WITHOUT any certificate, or None when it cannot be read.
    The call goes to this host's own nginx over loopback (curl --resolve), so the vhost that serves the public name answers it and the source
    address is the host's own."""
    host = re.sub(r"^https?://", "", answer_public_url).split("/")[0].split(":")[0]
    if not re.fullmatch(r"[A-Za-z0-9.-]+", host):
        raise ValueError(f"{answer_public_url!r} is not a plain host")

    def read(method, path):
        import time
        time.sleep(pause)
        cmd = ["curl", "-s", "-m", "20", "-o", "-", "-w", "\n%{http_code}", "--resolve", f"{host}:443:127.0.0.1", "-X", method,
               "-H", "User-Agent: treaty-suite-doors", "-H", "Content-Type: application/json"]
        cmd += (["-d", "{}"] if method != "GET" else []) + [f"https://{host}{path}"]
        try:
            r = runner(cmd, capture_output=True, text=True, timeout=40)
        except Exception:  # noqa: BLE001
            return None
        body, _, code = (r.stdout or "").rpartition("\n")
        if not code.strip().isdigit() or int(code) == 0:
            return None
        return int(code), body[:BODY_CAP].replace("\n", " ")
    return read


def run_direction(caller_prefix, answer_prefix, answer_public_url, allowed=None, exec_fn=exec_py, call=call_lane, fetch=None, causes=None,
                  baseline_on=True, baseline_fn=None, noverify=False, closed_all=False):
    """The caller network's registry container calls every lane of the answering network. `noverify`: the server's view (see call_lane)."""
    if noverify:
        _call = call
        call = lambda c, b, calls, **kw: _call(c, b, calls, noverify=True, **kw)  # noqa: E731
    caller = f"{caller_prefix}-registry"
    tables = doors_of(answer_prefix, exec_fn)
    try:
        caller_id = next(iter(exec_fn(caller, TD_CODE)), "")
    except Exception:  # noqa: BLE001 - the comparison then says it could not be made, never passes
        caller_id = ""
    baseline = (baseline_fn or public_baseline(answer_public_url)) if baseline_on else None
    fed_base = card_federation_base(answer_public_url, fetch)
    results = []
    reg_doors = [(m, p, o) for m, p, _deps, o in tables["registry"]["doors"]]
    have = {(m, p) for m, p, _o in reg_doors}
    reg_doors += [(m, p, True) for m, p in (tuple(x) for x in tables["registry"]["listed"]) if (m, p) not in have]   # the list's own routes, to prove the lane is open there
    teg_open = {tuple(x) for x in tables["teg"]["listed"]}
    teg_via_reg = [(m, p, False) for m, p in tables["teg"]["routes"] if any(p.startswith(x) for x in TEG_THROUGH_REGISTRY_LANE)]
    if not fed_base:
        results.append({"lane": "registry", "method": "-", "path": "-", "listed": False, "status": "ERR", "words": "", "verdict": NOT_MEASURED,
                        "why": f"{answer_public_url} publishes no identity.federation_base_url"})
    else:
        results += run_lane("registry", caller, fed_base, reg_doors, allowed, call, causes, baseline, caller_id, closed_all)
        results += run_lane("registry", caller, fed_base, teg_via_reg, allowed, call, causes, None, caller_id, closed_all)  # the ledger's routes: no public host to compare with
    results += run_lane("ledger", caller, f"https://{answer_prefix}-nginx-teg:8443",
                        [(m, p, (m, p) in teg_open) for m, p in tables["teg"]["routes"]], allowed, call, causes, None, caller_id, closed_all)
    results += run_lane("store", caller, f"https://{answer_prefix}-nginx-event-store:8443",
                        [(m, p, False) for m, p in tables["es"]["routes"]], allowed, call, causes, None, caller_id, closed_all)
    return {"caller": caller_prefix, "answers": answer_prefix, "modes": tables["registry"].get("modes"), "results": results,
            "view": "server" if noverify else "caller"}


def own_ledger_reads(prefix, paths=("/health",), call=call_lane):
    """The network's OWN certificate on its OWN ledger gateway: each path must read 200 (the other half of the 403 of the other network's certificate:
    a fence that refuses everyone is not a fence). [{path, status, words, verdict}]."""
    paths = list(paths)
    got = call(f"{prefix}-registry", f"https://{prefix}-nginx-teg:8443", [("GET", p) for p in paths])
    out = []
    for path, (status, words) in zip(paths, got):
        verdict = OPEN_OK if status == 200 else (NOT_MEASURED if status == "ERR" else FAILED)
        out.append({"network": prefix, "path": path, "status": status, "words": mask_secrets(str(words)[:160]), "verdict": verdict})
    return out


# -- the report ------------------------------------------------------------------------------------------------------------------------------
def counts(directions):
    c = {k: 0 for k in COUNT_ORDER}
    for d in directions:
        for r in d["results"]:
            c[r["verdict"]] += 1
    return c


def exit_code(directions):
    c = counts(directions)
    return 0 if directions and c[FAILED] == 0 and c[NOT_MEASURED] == 0 and (c[OPEN_OK] + c[ALLOWED]) > 0 else 1


def render(directions):
    c = counts(directions)
    total = sum(c.values())
    lines = [f"THE DOORS: {total} calls over the lanes, {c[OPEN_OK]} open as listed, {c[REFUSED]} refused, {c[CLOSED_GATEWAY]} closed at the gateway, "
             f"{c[CLOSED_TLS]} closed at TLS, {c[SAME_AS_ANYONE]} answering a partner exactly as they answer anyone without a certificate, "
             f"{c[ALLOWED]} answering on purpose, {c[FAILED]} FAILED, {c[NOT_MEASURED]} NOT MEASURED"]
    for d in directions:
        per = {}
        for r in d["results"]:
            per.setdefault(r["lane"], {k: 0 for k in COUNT_ORDER})[r["verdict"]] += 1
        lines.append(f"  {d['caller']} -> {d['answers']} (switches read there: {d.get('modes')})")
        for lane, cc in per.items():
            lines.append(f"    {lane} lane: " + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in cc.items() if v))
    same = sorted({f"{r['method']} {r['path']}" for d in directions for r in d["results"] if r["verdict"] == SAME_AS_ANYONE and str(r["status"]).startswith("2")})
    if same:
        lines.append(f"  answering with data, the same as to anyone without a certificate ({len(same)}): " + "; ".join(same[:12]) + (" ..." if len(same) > 12 else ""))
    bad = [(d, r) for d in directions for r in d["results"] if r["verdict"] in (FAILED, NOT_MEASURED)]
    for d, r in bad[:60]:
        lines.append(f"  {r['verdict'].upper().replace('_', ' ')}: {d['caller']} -> {d['answers']} {r['lane']} lane {r['method']} {r['path']}: {r['why']}")
    if len(bad) > 60:
        lines.append(f"  ... and {len(bad) - 60} more")
    if not directions or (c[OPEN_OK] + c[ALLOWED]) == 0:
        lines.append("  NOT MEASURED: no listed route answered, so no refusal here proves the lane was reachable")
    return "\n".join(lines)


HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_ALLOWED = os.path.join(HERE, "treaty_doors_allowed.json")
DEFAULT_CAUSES = os.path.join(HERE, "treaty_doors_causes.json")


def load_allowed(path):
    """{(lane, METHOD, path): {"reason"}}: the doors that answer ON PURPOSE (and differently from a caller without the certificate), each with its reason."""
    if not path or not os.path.exists(path):
        return {}
    out = {}
    for row in json.load(open(path)):
        if not row.get("reason") or len(row["reason"]) < 20:
            raise ValueError(f"{row}: a door that answers on purpose needs its reason")
        key = (row["lane"], row["method"].upper(), row["path"])
        if key in out:
            raise ValueError(f"{key} is listed twice")
        out[key] = {"reason": row["reason"]}
    return out


def load_causes(path):
    """{(lane, METHOD, path): text}: a door that is red because of a known open order or release; the report names it beside the failure."""
    if not path or not os.path.exists(path):
        return {}
    out = {}
    for row in json.load(open(path)):
        if not row.get("cause") or len(row["cause"]) < 20:
            raise ValueError(f"{row}: a known cause needs its words")
        out[(row["lane"], row["method"].upper(), row["path"])] = row["cause"]
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="87-TS: the doors of a treaty between two sandbox networks")
    ap.add_argument("--a", required=True, help="container prefix of network A, e.g. sbx-alpha")
    ap.add_argument("--b", required=True, help="container prefix of network B, e.g. nt261219x91a")
    ap.add_argument("--a-public", default="https://sandbox-a.theprotocol.cloud")
    ap.add_argument("--b-public", required=True)
    ap.add_argument("--direction", default="both", choices=("ab", "ba", "both"))
    ap.add_argument("--json")
    ap.add_argument("--own-ledger", action="store_true", help="also read each network's own ledger /health with its own certificate (and /metrics where --own-metrics names it)")
    ap.add_argument("--own-metrics", default="", help="comma list of network prefixes whose ledger gateway serves /metrics")
    ap.add_argument("--allow", default=DEFAULT_ALLOWED)
    ap.add_argument("--causes", default=DEFAULT_CAUSES)
    ap.add_argument("--server-view", action="store_true", help="present the certificate and do NOT verify the server: does the server still take it?")
    ap.add_argument("--after-end", action="store_true", help="after the end of the treaty: every door is judged as off the list (it may refuse, be "
                    "closed, or answer exactly as it answers anyone)")
    a = ap.parse_args(argv)
    allowed, causes = load_allowed(a.allow), load_causes(a.causes)
    dirs = []
    try:
        if a.direction in ("ab", "both"):
            dirs.append(run_direction(a.a, a.b, a.b_public, allowed, causes=causes, noverify=a.server_view, closed_all=a.after_end))
        if a.direction in ("ba", "both"):
            dirs.append(run_direction(a.b, a.a, a.a_public, allowed, causes=causes, noverify=a.server_view, closed_all=a.after_end))
    except Refused as e:
        print("REFUSED:", e)
        return 2
    if a.server_view:
        print("THE SERVER'S VIEW: each call presents the caller network's certificate and does not verify the server")
    print(render(dirs))
    own = []
    if a.own_ledger:
        with_metrics = {x for x in a.own_metrics.split(",") if x}
        for pre in (a.a, a.b):
            own += own_ledger_reads(pre, ("/health", "/metrics") if pre in with_metrics else ("/health",))
        for r in own:
            print(f"OWN CERTIFICATE ON ITS OWN LEDGER {r['network']} {r['path']}: {r['status']} {r['verdict']}")
    if a.json:
        json.dump({"directions": dirs, "counts": counts(dirs), "own_ledger": own}, open(a.json, "w"))
    return 1 if exit_code(dirs) or any(r["verdict"] != OPEN_OK for r in own) else 0


if __name__ == "__main__":
    sys.exit(main())
