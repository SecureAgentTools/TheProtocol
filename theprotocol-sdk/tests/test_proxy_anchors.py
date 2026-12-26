"""V0683 83-PH: the proxy's clock against the registry's, and its evidence anchors.

The registry keeps the heads of the proxy's evidence chain (theprotocol-evidence-anchor/1); `tp-proxy verify --anchors`
then requires every anchored head in the chain. GOLDEN below is the anchor the registry's own tests pin too
(agentvault_registry tests/test_physical_mvp_v0683.py), so a change to the signed fields or their canonical form on
either side fails a test on that side.
"""
from __future__ import annotations

import asyncio
import email.utils
import json
import types
from pathlib import Path

import httpx
import pytest

import proxy_fake as F

GOLDEN = {
    "agent_did": "did:theprotocol:eu.theprotocol.cloud:0f5e2c1a-anchor-vector",
    "format": "theprotocol-evidence-anchor/1",
    "hash": "9" * 64,
    "key_id": "56475aa75463474c",
    "machine": {"read_at": "2026-12-07T16:59:58Z", "state": "working"},
    "manifest_sha256": "a" * 64,
    "offset_ms": -120,
    "park": {"at": "2026-12-07T16:59:30Z", "outcome": "requested"},
    "public_key": "A6EHv/POEL4dcN0Y50vAmWfk1jCbpQ1fHdyGZBJVMbg=",
    "seq": 42,
    "sig": "vbsxE+DXKZyBm9f1MxMPpkQGj4VfIhMqz4icoE5rAg9I961Lq++we6bVJrC55jpdRctDtlxrOI6ySEF+2MqfCw==",
    "written_at": "2026-12-07T17:00:00Z",
}
# the same anchor under a P-256 key, which is a chip's (its secret is the number 0x0102...1f20): it names its algorithm
GOLDEN_ES256 = {
    **GOLDEN,
    "alg": "ES256",
    "key_id": "d284f0626fd0836c",
    "public_key": "AlFcPW6545a5BNP+yn9U/c0MwemXvzddylFa0KbDtANf",
    "sig": "F9R90+T2PUeFpEA7t2HIgpG8B9Hv8DDsQalPbTW3M5C2tpi9duO1GlWdnr4G7YYL7npzL0gQi8rsTlZ1JABrpg==",
}
T0 = 1_765_000_000.5          # a time half-way through a second: the Date header's whole second is then exact


@pytest.fixture(autouse=True)
def fake_plugins(monkeypatch):
    from theprotocol.proxy import plugins
    monkeypatch.setitem(plugins.BUILTINS["source"], "list_source", "proxy_fake:ListSource")


def _vector_pem() -> str:
    """The golden vector's key: a fixed seed, made here (no private key is written in the repository)."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    key = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode()


class AnchorRegistry(F.FakeRegistry):
    """The fake registry, plus a Date header on every token answer (`skew_s` ahead of its clock), the status report
    (it keeps every report and answers an anchor taken), the token-less anchor route and the anchors' listing. It keeps
    what it was sent; the registry's own rules for anchors are tested in the registry's suite."""

    def __init__(self, *, skew_s: float = 0.0, **kw):
        super().__init__(**kw)
        self.skew_s = skew_s
        self.suspended = False            # admission refuses the agent (403), the token route issues none
        self.revoked = False              # the agent's tokens are no longer valid (401), the token route issues none
        self.report_anchor_answer = None  # what the report's answer says of its anchor (default: taken)
        self.reports: list = []
        self.signed: list = []
        self.signed_status = 200
        self.signed_body = None           # the body of a refusal, when the registry types it
        self.listing: dict = {"agent_did": F.DID, "keys": [], "anchors": []}

    def handle(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        if path == "/api/v1/auth/agent/token":
            if self.suspended or self.revoked:
                self.calls.append({"method": method, "path": path, "key": None, "auth": ""})
                r = httpx.Response(403, json={"detail": "This agent is suspended"})
            else:
                r = super().handle(request)
            if self.skew_s is not None:
                r.headers["Date"] = email.utils.formatdate(self.clock() + self.skew_s, usegmt=True)
            return r
        if path == "/api/v1/evidence-anchors" and method == "POST":
            self.calls.append({"method": method, "path": path, "key": request.headers.get("idempotency-key"),
                               "auth": request.headers.get("authorization", "")})
            anchor = json.loads(request.content)
            self.signed.append(anchor)
            if self.signed_status != 200 and self.signed_body is not None:
                return httpx.Response(self.signed_status, json=self.signed_body)
            if self.signed_status != 200:
                return httpx.Response(self.signed_status, json={"detail": "The anchor did not verify under an evidence "
                                                                          "key this registry holds for that agent."})
            return httpx.Response(200, json={"taken": True, "seq": anchor["seq"], "key_id": anchor["key_id"],
                                             "received_at": "2026-12-07T17:00:01Z",
                                             "state": {"status": "suspended", "park_required": True}})
        if path == "/api/v1/agents/me/proxy-status" and method == "POST":
            self.calls.append({"method": method, "path": path, "key": request.headers.get("idempotency-key"),
                               "auth": request.headers.get("authorization", "")})
            if self.revoked or not self._authorized(request):
                return httpx.Response(401, json={"detail": "Could not validate credentials"})
            if self.suspended:
                return httpx.Response(403, json={"type": "https://docs.theprotocol.cloud/errors/agent_suspended",
                                                 "detail": "This agent is suspended"})
            body = json.loads(request.content)
            self.reports.append(body)
            out = {"ok": True, "reported_at": "2026-12-07T17:00:01Z", "state": {"status": "active"}}
            if "anchor" in body:
                a = body["anchor"]
                out["anchor"] = self.report_anchor_answer or {"taken": True, "seq": a["seq"], "key_id": a["key_id"],
                                                              "received_at": "2026-12-07T17:00:01Z"}
            return httpx.Response(200, json=out)
        if path == "/api/v1/agents/me/evidence-anchors" and method == "GET":
            if not self._authorized(request):
                self.calls.append({"method": method, "path": path, "key": None, "auth": ""})
                return httpx.Response(401, json={"detail": "Could not validate credentials"})
            self.calls.append({"method": method, "path": path, "key": None, "auth": "Bearer"})
            return httpx.Response(200, json=self.listing)
        return super().handle(request)


def _spec(tmp_path, *, items=4, anchors=True, max_offset=None, **extra):
    from theprotocol.proxy.evidence import keygen
    from theprotocol.proxy.spec import parse
    if not (tmp_path / "evidence.pem").exists():
        keygen(str(tmp_path / "evidence.pem"))
    service = {"enabled": False}
    if anchors:
        service["anchors"] = {"sink": "export", "every_s": 3600}
    if max_offset is not None:
        service["clock_max_offset_ms"] = max_offset
    doc = F.spec_doc(tmp_path, items=[{"id": f"r{i}", "v": i} for i in range(1, items + 1)], actions={},
                     sinks={"export": {"type": "evidence", "config": {"dir": str(tmp_path / "export"),
                                                                      "signing_key": "file:evidence.pem"}}},
                     mappings=[{"name": "readings", "version": 1, "from": "feed", "to": "export",
                                "fields": {"value": "$.payload.v"}}],
                     service=service, **extra)
    return parse(doc, base=tmp_path)


def _lines(export: Path) -> list:
    return [json.loads(ln) for f in sorted(export.glob("evidence-*.jsonl")) for ln in f.read_text().splitlines()]


def _listing(anchors, pem, *, retired_at=None, retired_by=None) -> dict:
    from theprotocol.proxy.evidence import key_id_of, public_key_of
    pub = public_key_of(pem)
    return {"agent_did": F.DID,
            "keys": [{"key_id": key_id_of(pub), "public_key": pub, "pinned_at": "2026-12-07T16:00:00Z",
                      "retired_at": retired_at, "retired_by": retired_by}],
            "anchors": [{**{k: v for k, v in a.items() if k != "public_key"}, "received_at": "2026-12-07T17:00:01Z",
                         "via": "report", "agent_status": "active"} for a in anchors]}


def _anchor_at(export: Path, pem: str, seq: int) -> dict:
    import hashlib
    from theprotocol.proxy.evidence import MANIFEST, make_anchor
    line = next(e for e in _lines(export) if e["seq"] == seq)
    return make_anchor(pem, agent_did=F.DID, seq=seq, head_hash=line["hash"],
                       manifest_sha256=hashlib.sha256((export / MANIFEST).read_bytes()).hexdigest(),
                       written_at="2026-12-07T17:00:00Z", offset_ms=0)


def _rewrite(export: Path, pem: str, lines: list) -> None:
    """The chain written anew with the export's own key (hashes and links recomputed, a new manifest signed): on its
    own the export holds; only the anchors tell."""
    from theprotocol.proxy.evidence import EvidenceSink, canonical, entry_for
    for f in export.glob("evidence-*.jsonl"):
        f.unlink()
    prev = ""
    for i, e in enumerate(lines, 1):
        n = entry_for(i, e["key"], e["event"], e["received_at"], prev)
        with open(export / f"evidence-{e['received_at'][:10]}.jsonl", "a", encoding="utf-8") as fh:
            fh.write(canonical(n) + "\n")
        prev = n["hash"]
    ctx = types.SimpleNamespace(proxy_name="proxy-test", agent_did=F.DID, registry_url="https://registry.test")
    sink = EvidenceSink({"dir": str(export), "signing_key": "file:evidence.pem"}, ctx)
    sink._pem = pem
    sink._write_manifest()


async def _exported(tmp_path, **kw):
    """A proxy run that wrote four evidence lines (and anchored at shutdown, with anchors on); answers the registry."""
    from theprotocol.proxy.runtime import Proxy
    answer = kw.pop("report_answer", None)
    reg = AnchorRegistry(clock=lambda: T0, **{k: kw.pop(k) for k in ("skew_s",) if k in kw})
    reg.report_anchor_answer = answer
    p = Proxy(_spec(tmp_path, **kw), transport=reg.transport, service=False, poll_s=0.01, clock=lambda: T0)
    await p.run(until_idle=True)
    p.close()
    return reg, p


# ── the anchor's format ────────────────────────────────────────────────────────────────────────────────────────────

def test_an_anchor_is_the_registrys_format_signed_over_its_canonical_fields():
    from theprotocol.proxy.evidence import anchor_signature_ok, make_anchor
    a = make_anchor(_vector_pem(), agent_did=GOLDEN["agent_did"], seq=42, head_hash="9" * 64,
                    manifest_sha256="a" * 64, written_at="2026-12-07T17:00:00Z", offset_ms=-120,
                    machine={"state": "working", "read_at": "2026-12-07T16:59:58Z"},
                    park={"outcome": "requested", "at": "2026-12-07T16:59:30Z"})
    assert a == GOLDEN
    assert anchor_signature_ok(GOLDEN, GOLDEN["public_key"])
    # the registry's listing adds fields of its own: they are not signed, and do not disturb the check
    assert anchor_signature_ok({**GOLDEN, "received_at": "2026-12-07T17:00:01Z", "via": "signed",
                                "agent_status": "suspended"}, GOLDEN["public_key"])
    for changed in ({"seq": 43}, {"hash": "8" * 64}, {"offset_ms": None}, {"machine": {**GOLDEN["machine"],
                                                                                         "state": "idle"}}):
        assert not anchor_signature_ok({**GOLDEN, **changed}, GOLDEN["public_key"]), changed
    other = {k: v for k, v in GOLDEN.items() if k != "park"}
    assert not anchor_signature_ok(other, GOLDEN["public_key"])


def test_an_anchor_of_a_chips_key_is_the_same_format_with_its_algorithm_signed():
    from theprotocol.proxy.evidence import anchor_signature_ok, key_id_of
    assert anchor_signature_ok(GOLDEN_ES256, GOLDEN_ES256["public_key"])
    assert GOLDEN_ES256["key_id"] == key_id_of(GOLDEN_ES256["public_key"])
    assert not anchor_signature_ok({k: v for k, v in GOLDEN_ES256.items() if k != "alg"}, GOLDEN_ES256["public_key"])


async def test_a_registry_that_takes_no_chips_anchor_is_named_as_too_old(tmp_path, monkeypatch):
    """A registry before V0688 knows no `alg` in an anchor and calls the whole of it malformed."""
    import chips
    chip = chips.StandIn(monkeypatch)
    (tmp_path / "evidence.pem").write_text(chip.pem)
    reg, p = await _exported(tmp_path, report_answer={"taken": False, "why": "malformed"})
    assert reg.reports[-1]["anchor"]["alg"] == "ES256"
    last = p.anchor_state["last"]
    assert last["taken"] is False and last["why"] == "malformed" and "takes from V0688 on: this one is older" in last["because"]
    (tmp_path / "file").mkdir()
    _reg, p = await _exported(tmp_path / "file", report_answer={"taken": False, "why": "malformed"})
    assert p.anchor_state["last"]["why"] == "malformed" and "because" not in p.anchor_state["last"]


# ── the clock ──────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_every_token_answer_measures_the_registrys_clock_a_refusal_too():
    from theprotocol.proxy.identity import Identity, IdentityError
    t = [T0]
    reg = AnchorRegistry(clock=lambda: t[0], skew_s=3)
    ident = Identity("https://registry.test", F.DID, F.CLIENT_ID, F.CLIENT_SECRET, transport=reg.transport,
                     clock=lambda: t[0])
    heard = []
    ident.on_clock = heard.append
    await ident.token()
    assert ident.clock == {"offset_ms": 3000, "rtt_ms": 0, "measured_at": T0}
    assert heard == [ident.clock]
    reg.skew_s, reg.suspended = -1, True
    ident.invalidate()
    with pytest.raises(IdentityError):
        await ident.token()
    assert ident.clock["offset_ms"] == -1000 and len(heard) == 2
    reg.skew_s = None                     # an answer without a Date header measures nothing: the last one stays
    with pytest.raises(IdentityError):
        await ident.token()
    assert ident.clock["offset_ms"] == -1000 and len(heard) == 2


async def test_a_clock_off_by_more_than_the_limit_degrades_health_and_the_registry_clock_cannot_be_used(tmp_path):
    from theprotocol.proxy.runtime import Proxy
    from theprotocol.proxy.service import health, render_metrics
    reg = AnchorRegistry(clock=lambda: T0, skew_s=1)
    p = Proxy(_spec(tmp_path, anchors=False), transport=reg.transport, service=False, clock=lambda: T0)
    await p.start()
    try:
        assert p.clock["offset_ms"] == 1000 and p.clock_offset_ms == 1000.0
        code, body = health(p)
        assert (code, body["status"], body["clock"]["ok"]) == (200, "ok", True)
        reg.skew_s = 5
        p.identity.invalidate()
        await p.identity.token()
        assert p.clock["offset_ms"] == 5000 and p.clock_offset_ms is None
        code, body = health(p)
        assert (code, body["status"], body["clock"]["ok"], body["clock"]["max_offset_ms"]) == (200, "degraded", False,
                                                                                              2000)
        text = render_metrics(p)
        assert "tp_proxy_clock_offset_ms 5000" in text and "tp_proxy_clock_ok 0" in text
    finally:
        await p.stop()
        p.close()


async def test_the_clock_limit_is_the_specs(tmp_path):
    from theprotocol.proxy.runtime import Proxy
    from theprotocol.proxy.service import health
    reg = AnchorRegistry(clock=lambda: T0, skew_s=5)
    p = Proxy(_spec(tmp_path, anchors=False, max_offset=10000), transport=reg.transport, service=False,
              clock=lambda: T0)
    await p.start()
    try:
        assert p.clock_offset_ms == 5000.0 and health(p)[1]["status"] == "ok"
    finally:
        await p.stop()
        p.close()


# ── the anchors ────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_the_proxy_anchors_the_chains_head_in_its_status_report_at_shutdown(tmp_path):
    from theprotocol.proxy.evidence import anchor_signature_ok, public_key_of, verify
    reg, p = await _exported(tmp_path, skew_s=1)
    lines = _lines(tmp_path / "export")
    assert len(lines) == 4
    carried = [r for r in reg.reports if "anchor" in r]
    assert len(carried) == 1
    a = carried[0]["anchor"]
    pem = (tmp_path / "evidence.pem").read_text()
    assert (a["seq"], a["hash"], a["agent_did"]) == (4, lines[-1]["hash"], F.DID)
    assert a["public_key"] == public_key_of(pem) and anchor_signature_ok(a, a["public_key"])
    assert a["offset_ms"] == 1000 and carried[0]["clock"] == {"offset_ms": 1000}
    assert p.anchor_state["last"]["taken"] is True and p.anchor_state["last"]["via"] == "report"
    assert p.registry_state["state"] == {"status": "active"}
    assert p.counters[("tp_proxy_anchors_total", (("outcome", "taken"), ("via", "report")))] == 1
    assert not reg.signed
    problems, summary = verify(str(tmp_path / "export"), anchors=_listing([a], pem))
    assert problems == [] and summary["anchors"]["checked"] == 1 and summary["anchors"]["manifest_as_anchored"]


async def test_no_anchor_is_sent_without_the_setting_and_a_report_carries_no_clock(tmp_path):
    from theprotocol.proxy.runtime import Proxy
    reg = AnchorRegistry(clock=lambda: T0, skew_s=1)
    p = Proxy(_spec(tmp_path, anchors=False), transport=reg.transport, service=False, poll_s=0.01, clock=lambda: T0,
              report_every_s=3600)
    await p.run(until_idle=True)
    p.close()
    assert reg.reports and all("anchor" not in r and "clock" not in r for r in reg.reports)
    assert not reg.signed


async def _until_four_lines(tmp_path):
    for _ in range(250):
        if len(_lines(tmp_path / "export")) == 4:
            return
        await asyncio.sleep(0.02)


@pytest.mark.parametrize("how", ["suspended", "revoked"])
async def test_while_the_registry_refuses_the_agent_the_anchor_goes_signed_without_a_token(tmp_path, how):
    from theprotocol.proxy.evidence import anchor_signature_ok
    from theprotocol.proxy.runtime import Proxy
    reg = AnchorRegistry(clock=lambda: T0)
    p = Proxy(_spec(tmp_path), transport=reg.transport, service=False, poll_s=0.01, clock=lambda: T0)
    stop = asyncio.Event()
    task = asyncio.ensure_future(p.run(stop=stop))
    await _until_four_lines(tmp_path)
    # suspended: the token the proxy holds still reads, admission refuses the report (403); revoked: the token no
    # longer reads (401) and the token route issues none
    setattr(reg, how, True)
    stop.set()
    await task
    p.close()
    assert len(reg.signed) == 1
    a = reg.signed[0]
    assert a["seq"] == 4 and anchor_signature_ok(a, a["public_key"])
    sent = [c for c in reg.calls if c["path"] == "/api/v1/evidence-anchors"]
    assert sent and all(c["auth"] == "" for c in sent)          # no token rides the signed anchor
    last = p.anchor_state["last"]
    assert (last["via"], last["taken"]) == ("signed", True) and "because" in last
    assert p.registry_state == {"via": "signed", "state": {"status": "suspended", "park_required": True}, "at": T0}


@pytest.mark.parametrize("status,body,word", [
    (401, None, "not_verified"),
    (404, {"code": "anchors_off", "detail": "This registry takes no evidence anchor."}, "off"),
    (409, {"code": "anchor_with_report", "detail": "This agent can report."}, "agent_can_report"),
    (404, {"detail": "Not Found"}, "HTTP 404"),                 # a registry without the route: counted not_taken
])
async def test_a_signed_anchor_the_registry_refuses_is_recorded_as_not_taken(tmp_path, status, body, word):
    from theprotocol.proxy.runtime import Proxy
    reg = AnchorRegistry(clock=lambda: T0)
    reg.signed_status, reg.signed_body = status, body
    p = Proxy(_spec(tmp_path), transport=reg.transport, service=False, poll_s=0.01, clock=lambda: T0)
    stop = asyncio.Event()
    task = asyncio.ensure_future(p.run(stop=stop))
    await _until_four_lines(tmp_path)
    reg.suspended = True
    stop.set()
    await task
    p.close()
    last = p.anchor_state["last"]
    assert (last["via"], last["taken"], last["why"]) == ("signed", False, word)
    outcome = "not_taken" if word.startswith("HTTP") else word
    assert p.counters[("tp_proxy_anchors_total", (("outcome", outcome), ("via", "signed")))] == 1


async def test_a_head_the_registry_already_took_is_not_sent_again(tmp_path):
    from theprotocol.proxy.runtime import Proxy
    reg = AnchorRegistry(clock=lambda: T0)
    p = Proxy(_spec(tmp_path), transport=reg.transport, service=False, poll_s=0.01, clock=lambda: T0)
    stop = asyncio.Event()
    task = asyncio.ensure_future(p.run(stop=stop))
    await _until_four_lines(tmp_path)
    first = await p._send_anchor()
    again = await p._send_anchor()
    stop.set()
    await task
    p.close()
    assert first["taken"] is True and again is None
    assert len([r for r in reg.reports if "anchor" in r]) == 1      # the shutdown anchor had nothing new either


@pytest.mark.parametrize("why", ["rate", "key_in_force", "off"])
async def test_an_anchor_the_reports_answer_did_not_take_is_recorded_with_the_registrys_reason(tmp_path, why):
    reg, p = await _exported(tmp_path, report_answer={"taken": False, "why": why})
    last = p.anchor_state["last"]
    assert (last["via"], last["taken"], last["why"]) == ("report", False, why)
    assert p.anchor_state["taken_seq"] is None
    assert p.counters[("tp_proxy_anchors_total", (("outcome", why), ("via", "report")))] == 1
    assert not reg.signed


def test_an_anchor_setting_names_an_evidence_sink_of_the_spec_and_needs_the_agent(tmp_path):
    from theprotocol.proxy.spec import SpecError, parse
    from theprotocol.proxy.evidence import keygen
    keygen(str(tmp_path / "evidence.pem"))
    base = F.spec_doc(tmp_path, actions={},
                      sinks={"export": {"type": "evidence", "config": {"dir": str(tmp_path / "x"),
                                                                       "signing_key": "file:evidence.pem"}}},
                      mappings=[{"name": "m", "version": 1, "from": "feed", "to": "export", "fields": {}}])
    with pytest.raises(SpecError, match="not an evidence sink of this spec"):
        parse({**base, "service": {"enabled": False, "anchors": {"sink": "elsewhere"}}}, base=tmp_path)
    doc = {k: v for k, v in base.items() if k != "identity"}
    with pytest.raises(SpecError, match="anchor is sent as the proxy's own agent"):
        parse({**doc, "service": {"enabled": False, "anchors": {"sink": "export"}}}, base=tmp_path)
    with pytest.raises(SpecError):
        parse({**base, "service": {"enabled": False, "anchors": {"sink": "export", "every_s": 10}}}, base=tmp_path)
    assert parse({**base, "service": {"enabled": False, "anchors": {"sink": "export"}}}, base=tmp_path)


# ── verify with anchors ────────────────────────────────────────────────────────────────────────────────────────────

async def test_a_chain_rewritten_and_signed_again_holds_alone_and_fails_against_its_anchors(tmp_path):
    from theprotocol.proxy.evidence import verify
    await _exported(tmp_path, anchors=False)
    export, pem = tmp_path / "export", (tmp_path / "evidence.pem").read_text()
    listing = _listing([_anchor_at(export, pem, 3)], pem)
    assert verify(str(export), anchors=listing)[0] == []
    lines = _lines(export)
    lines[1]["event"]["data"]["value"] = 99                    # line 2 changed, before the anchored head
    _rewrite(export, pem, lines)
    assert verify(str(export))[0] == []                         # the key holder's rewrite holds on its own
    problems = verify(str(export), anchors=listing)[0]
    assert problems == [f"anchors: seq 3 under key {listing['keys'][0]['key_id']}: the chain's line at that seq is not "
                        f"the anchored one (it was rewritten)"]


async def test_a_chain_cut_short_after_an_anchor_fails_against_it(tmp_path):
    from theprotocol.proxy.evidence import verify
    await _exported(tmp_path, anchors=False)
    export, pem = tmp_path / "export", (tmp_path / "evidence.pem").read_text()
    listing = _listing([_anchor_at(export, pem, 4)], pem)
    _rewrite(export, pem, _lines(export)[:2])
    assert verify(str(export))[0] == []
    problems = verify(str(export), anchors=listing)[0]
    assert len(problems) == 1 and "the chain has no line at that seq (it was cut short after the anchor)" in problems[0]


async def test_with_anchors_the_manifest_must_be_signed_by_a_key_an_anchor_pinned(tmp_path):
    from theprotocol.proxy.evidence import keygen, verify
    await _exported(tmp_path, anchors=False)
    export, pem = tmp_path / "export", (tmp_path / "evidence.pem").read_text()
    listing = _listing([_anchor_at(export, pem, 4)], pem)
    keygen(str(tmp_path / "other.pem"))
    other = (tmp_path / "other.pem").read_text()
    _rewrite(export, other, _lines(export))                    # the same lines, signed by another key
    assert verify(str(export))[0] == []
    problems = verify(str(export), anchors=listing)[0]
    assert len(problems) == 1 and "which no anchor pinned" in problems[0]


@pytest.mark.parametrize("tail", ["changed", "added", "removed"])
async def test_a_manifest_that_names_the_pinned_key_must_be_signed_by_it(tmp_path, tail):
    """The lines after the last anchor are under the manifest's signature alone: it is the signer's key that counts, not its
    claim."""
    from theprotocol.proxy.evidence import MANIFEST, key_id_of, keygen, public_key_of, sign_manifest, verify
    await _exported(tmp_path, anchors=False)
    export, pem = tmp_path / "export", (tmp_path / "evidence.pem").read_text()
    listing = _listing([_anchor_at(export, pem, 2)], pem)
    keygen(str(tmp_path / "other.pem"))
    other, lines = (tmp_path / "other.pem").read_text(), _lines(export)
    if tail == "changed":
        lines[3]["event"]["data"]["value"] = 99
    lines = {"changed": lines, "added": [*lines, {**lines[3], "key": "one-more"}], "removed": lines[:3]}[tail]
    _rewrite(export, other, lines)
    manifest, pinned = json.loads((export / MANIFEST).read_text()), listing["keys"][0]["key_id"]
    (export / MANIFEST).write_text(json.dumps(sign_manifest({**manifest, "key_id": pinned}, other)))
    said = [f"{MANIFEST}: it names key {pinned} and is signed by {key_id_of(public_key_of(other))}"]
    assert verify(str(export), anchors=listing)[0] == said and verify(str(export))[0] == said


async def test_a_manifest_signed_after_its_key_was_retired_fails(tmp_path):
    from theprotocol.proxy.evidence import verify
    await _exported(tmp_path, anchors=False)
    export, pem = tmp_path / "export", (tmp_path / "evidence.pem").read_text()
    anchor = _anchor_at(export, pem, 2)
    assert verify(str(export), anchors=_listing([anchor], pem, retired_at="2099-01-01T00:00:00Z",
                                                retired_by="owner"))[0] == []
    problems = verify(str(export), anchors=_listing([anchor], pem, retired_at="2020-01-01T00:00:00Z",
                                                    retired_by="owner"))[0]
    assert len(problems) == 1 and "after it was retired (owner" in problems[0]
    assert verify(str(export), anchors=_listing([anchor], pem, retired_at="2020-01-01T00:00:00Z",
                                                retired_by="rotated"))[0] == []


async def test_an_anchor_whose_signature_does_not_verify_is_named(tmp_path):
    from theprotocol.proxy.evidence import verify
    await _exported(tmp_path, anchors=False)
    export, pem = tmp_path / "export", (tmp_path / "evidence.pem").read_text()
    anchor = {**_anchor_at(export, pem, 2), "offset_ms": 5}
    problems, summary = verify(str(export), anchors=_listing([anchor], pem))
    assert len(problems) == 1 and "its signature does not verify under that key" in problems[0]
    assert summary["anchors"]["checked"] == 0
    problems = verify(str(export), anchors={"anchors": "no"})[0]
    assert problems == ["anchors: not an anchor listing (agent_did, keys, anchors: what GET "
                        "/api/v1/agents/me/evidence-anchors answers)"]


async def test_tp_proxy_verify_reads_anchors_from_a_file_and_from_the_registry(tmp_path, capsys):
    from theprotocol.proxy.cli import main
    reg, _ = await _exported(tmp_path)
    export, pem = tmp_path / "export", (tmp_path / "evidence.pem").read_text()
    anchor = next(r["anchor"] for r in reg.reports if "anchor" in r)
    (tmp_path / "anchors.json").write_text(json.dumps(_listing([anchor], pem)))
    assert main(["verify", str(export), "--anchors", str(tmp_path / "anchors.json")]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["holds"] is True and out["anchors"]["checked"] == 1
    reg.listing = _listing([anchor], pem)
    spec_file = tmp_path / "proxy.json"
    spec_file.write_text(json.dumps(F.spec_doc(
        tmp_path, actions={}, sinks={"export": {"type": "evidence", "config": {"dir": str(export),
                                                                              "signing_key": "file:evidence.pem"}}},
        mappings=[{"name": "m", "version": 1, "from": "feed", "to": "export", "fields": {}}])))
    # the CLI runs its own event loop (asyncio.run), so it runs here in a thread, as from a shell
    assert await asyncio.to_thread(main, ["verify", str(export), "--anchors-from", str(spec_file)],
                                   transport=reg.transport) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["holds"] is True and out["anchors"]["checked"] == 1
    assert [c["path"] for c in reg.calls][-2:] == ["/api/v1/auth/agent/token", "/api/v1/agents/me/evidence-anchors"]
    lines = _lines(export)
    lines[0]["event"]["data"]["value"] = 7
    _rewrite(export, pem, lines)
    assert main(["verify", str(export), "--anchors", str(tmp_path / "anchors.json")]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["holds"] is False and "(it was rewritten)" in out["problems"][0]
    assert main(["verify", str(export), "--anchors", "a", "--anchors-from", "b"]) == 2
