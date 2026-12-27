"""89-MT5: the peers' write routes, knocked on the way a peer does, with a body nothing acts on.

These routes take only a peer registry's identity, which no MCP caller carries: their tools can only be refused, so no
tool row ever drives them. The suite asks each from sandbox-B's registry, with its own certificate and without one, at
the address sandbox-B's own peer row names for sandbox-A. The body is one JSON string, which no route reads as its body:
a peer is admitted and refused at the body (422), so nothing is written, and a caller with no certificate must not get
that far. It measures who may come in, not what the route does with a real body. It prints status codes and the first
words of a refusal, never a body.

The CLI audit route checks the licence inside its handler, after the body is read: an unreadable body would be refused
(422) before the licence is looked at. It gets a well-formed body and no licence, and must refuse.
"""
from __future__ import annotations

import json
import time
from typing import Any, Dict, Tuple

from agentvault_registry.api_tests.federation_suite.peer_feed_probe import (
    READER, _peer_base_url, _source_name, read_answers,
)
from agentvault_registry.api_tests.federation_suite.rig import (
    AssertionResult, FederationTestRig, PreconditionUnmet, SANDBOX_REGISTRIES,
)
from agentvault_registry.api_tests.multiframe_helpers import exec_in_container

NOT_A_BODY = '"peer-door probe: this is not a body"'
CLI_ACTION = ('{"action": "peer door probe", "cli_version": "0", "actor_host": "peer-door-probe", '
              '"actor_user": "tester", "dry_run": true}')
REFUSALS = (400, 401, 403, 495, 496)
TLS_REFUSALS = ("SSLError", "ConnectError", "ReadError", "RemoteProtocolError")

_PROBE = r'''
import glob, json, ssl, sys
import httpx
base, path, content = sys.argv[1].rstrip("/"), sys.argv[2], sys.argv[3]

def context(with_cert):
    c = ssl.create_default_context()
    c.check_hostname = False   # a SPIFFE certificate names a URI, not a host; the chain is what is verified
    for pem in ["/certs/bundle.0.pem"] + sorted(glob.glob("/certs/federated_bundle.*.pem")):
        c.load_verify_locations(pem)
    if with_cert:
        c.load_cert_chain("/certs/svid.0.pem", "/certs/svid.0.key")
    return c

for name, with_cert in (("peer", True), ("stranger", False)):
    try:
        with httpx.Client(verify=context(with_cert), timeout=20) as cl:
            r = cl.post(base + path, content=content, headers={"Content-Type": "application/json"})
        try:
            body = r.json()
        except ValueError:
            body = None
        detail = body.get("detail") if isinstance(body, dict) else None
        print(json.dumps({"name": name, "status": r.status_code,
                          "detail": str(detail)[:120] if isinstance(detail, str) else None}))
    except Exception as e:
        print(json.dumps({"name": name, "error": type(e).__name__, "msg": str(e)[:160]}))
'''


def _refused(answer: Dict[str, Any]) -> bool:
    return bool(answer.get("error") in TLS_REFUSALS or (answer.get("status") or 0) in REFUSALS)


def door_verdict(rows: Dict[str, Dict[str, Any]], route: str) -> Tuple[bool, str, Dict[str, Any]]:
    """(passed, sentence, evidence) of a route a peer's certificate opens. PreconditionUnmet where it cannot be decided."""
    peer, stranger = rows.get("peer") or {}, rows.get("stranger") or {}
    ev = {"peer": {k: peer.get(k) for k in ("status", "detail", "error")},
          "stranger": {k: stranger.get(k) for k in ("status", "detail", "error")}}
    if peer.get("error"):
        raise PreconditionUnmet(f"the peer's call of {route} got no answer ({peer.get('error')}: {peer.get('msg')})")
    if peer.get("status") in (404, 503):
        raise PreconditionUnmet(f"{route} is not served here (HTTP {peer['status']}: {peer.get('detail')})")
    st = stranger.get("status") or 0
    if 200 <= st < 300 or st == 422:
        return False, (f"BUG-FIND: {route} let a caller with no client certificate as far as the body (HTTP {st})"), ev
    if peer.get("status") in (401, 403):
        return False, (f"BUG-FIND: {route} refused a peer registry with its own certificate (HTTP {peer['status']}: "
                       f"{peer.get('detail')}): the peer it serves is locked out"), ev
    if 200 <= (peer.get("status") or 0) < 300:
        return False, f"BUG-FIND: {route} acted on a body that is no body (HTTP {peer['status']})", ev
    if peer.get("status") != 422 or not _refused(stranger):
        raise PreconditionUnmet(f"{route} answered neither way expected: {ev}")
    return True, (f"{route}: a peer's certificate is admitted and the body refused (422), a caller with no certificate "
                  "is turned away; nothing was written"), ev


def licence_verdict(rows: Dict[str, Dict[str, Any]], route: str) -> Tuple[bool, str, Dict[str, Any]]:
    """The same for a route only an operator's licence opens: a peer's certificate alone must not open it."""
    ev = {name: {k: (rows.get(name) or {}).get(k) for k in ("status", "detail", "error")} for name in ("peer", "stranger")}
    for name in ("peer", "stranger"):
        answer = rows.get(name) or {}
        st = answer.get("status") or 0
        if st == 503:
            raise PreconditionUnmet(f"{route} is switched off here (HTTP 503: {answer.get('detail')})")
        if st == 404:
            raise PreconditionUnmet(f"{route} is not served here (HTTP {st}: {answer.get('detail')})")
        if 200 <= st < 300 or st == 422:
            return False, f"BUG-FIND: {route} let a caller without a licence in (the {name}, HTTP {st})", ev
        if not _refused(answer):
            raise PreconditionUnmet(f"{route} answered neither way expected: {ev}")
    return True, f"{route}: refused without a licence, with a peer's certificate and with none", ev


async def peer_door_row(rig: FederationTestRig, path: str, route: str, *, licence_only: bool = False) -> AssertionResult:
    t0 = time.monotonic()
    name = await _source_name(rig)
    if not name:
        raise PreconditionUnmet("sandbox-A's registry card named no registry")
    base = await _peer_base_url(rig, name)
    if not base:
        raise PreconditionUnmet(f"sandbox-B has no ACTIVE peer row named {name!r} with an address")
    container = SANDBOX_REGISTRIES[READER].container
    sent = CLI_ACTION if licence_only else NOT_A_BODY
    rc, out = exec_in_container(container, ["python", "-c", _PROBE, base, path, sent], timeout=90)
    rows = read_answers(out)
    if "peer" not in rows or "stranger" not in rows:
        raise PreconditionUnmet(f"the probe ran nothing in {container!r} (rc={rc}): {(out or '')[:200]}")
    passed, sentence, ev = (licence_verdict if licence_only else door_verdict)(rows, route)
    ev["target"] = base
    return AssertionResult(passed=passed, description=sentence, budget_sec=0.0, elapsed_sec=time.monotonic() - t0,
                           polling_attempts=1, last_state=ev, failure_detail=None if passed else json.dumps(ev))
