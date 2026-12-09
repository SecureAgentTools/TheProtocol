"""V0677 77-S3: the seam's network step (src/auditor/seam_step.py) against fake stores, and its routes and series.

What these pin (CONTRACT_2026-11-25_SEAM_VERDICT.md):
- §1.4: the verdict the step builds cycle by cycle, and again after a restart (its window starts taken from its first stored
  verdict), equals a from-scratch run of the rules over the same events at the published starts and positions;
- §1.2: a frame's position is the head the previous cycle read, and the first cycle writes nothing;
- §1.5: the ties start is searched for in the whole stream before the first verdict, and the read start is one below it;
- §3.5: one chain per pair (chain_index from 0, prev_digest the previous row's digest), signed with the auditor's key, and
  no key or an unreadable frame writes no verdict (auditor_seam_unreadable reads 1 for the frame that failed);
- §1.3: the pairing and each unpaired reason;
- §4: the three routes above the page's catch-all, history's limit, /health's seam_mode, /api/auditor/frames' trust_domain,
  and the series from memory only (none under off, no verdict series for a pair without a verdict).
The SQL itself runs on a real Postgres in the part's proof (scratchpad/seam/s3_proof.py in the stack), not here.
"""
import asyncio
import importlib
import importlib.util
import json
import os
import sys
from datetime import datetime, timedelta, timezone

import httpx
import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TREE = os.getenv("AUDITOR_TREE") or HERE
RES = "did:theprotocol:teg_system_fx_reserve"


def _purge():
    for name in [n for n in sys.modules if n == "src" or n.startswith("src.")]:
        del sys.modules[name]


def _cases():
    spec = importlib.util.spec_from_file_location("seam_cases", os.path.join(HERE, "tests", "seam_cases.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def main(tmp_path, monkeypatch):
    _purge()
    for k in list(os.environ):
        if k.endswith("_EVENT_STORE_URL") or k.endswith("_ES_DSN") or (k.startswith("AUDITOR_") and k != "AUDITOR_TREE") \
                or k == "SEAM_CHECK_MODE":
            monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("FRONTEND_DIR", os.path.join(TREE, "frontend"))
    monkeypatch.setenv("AUDITOR_TRACK_RECORD_FILE", str(tmp_path / "track_record.json"))
    monkeypatch.setenv("SEAM_CHECK_MODE", "shadow")
    monkeypatch.syspath_prepend(TREE)
    module = importlib.import_module("src.auditor.main")
    asyncio.run(module.db.init_db())
    yield module
    _purge()


class FakePool:
    """The three statements the step sends to a store, answered from a list of events (the real SQL runs in the proof)."""

    def __init__(self, step, events):
        self.step, self.events, self.fail = step, events, False

    async def fetchval(self, sql, *args, timeout=None):
        if self.fail:
            raise OSError("store down")
        if sql == self.step.HEAD_SQL:
            return max((e["seq"] for e in self.events), default=0)
        if sql == self.step.TIES_SQL:
            lo, hi, _ = args
            return min((e["seq"] for e in self.events if lo < e["seq"] <= hi and e["event_type"] == "LedgerBalanceChanged"
                        and isinstance(e["data"].get("ref"), str) and e["data"]["ref"]
                        and any(x.get("agent_did") == RES for x in e["data"].get("entries") or [])), default=None)
        raise AssertionError(sql)

    async def fetch(self, sql, lo, hi, types, limit, timeout=None):
        assert sql == self.step.READ_SQL
        if self.fail:
            raise OSError("store down")
        rows = [e for e in self.events if lo < e["seq"] <= hi and e["event_type"] in types][:limit]
        return [{"seq": e["seq"], "event_type": e["event_type"],
                 "timestamp": datetime.fromisoformat(e["timestamp"]), "data": json.dumps(e["data"])} for e in rows]


class FakeCards:
    def __init__(self, tds):
        self.tds = tds

    async def get(self, url):
        td = self.tds.get(url.split("/.well-known")[0])
        if td is None:
            raise httpx.ConnectError("unreachable")
        return httpx.Response(200, json={"identity": {"trust_domain": td}})


def _frame(fid, td, mode="sandbox", **kw):
    return {"id": fid, "name": fid, "mode": mode, "dsn": "postgresql://x", "trust_domain": td,
            "registry_url": f"http://{fid}-registry:8000", "teg_dsn": "", "public_only": False, **kw}


def _key(main):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    return main.attest.AttestKey(Ed25519PrivateKey.from_private_bytes(bytes.fromhex("5eed" * 16)))


class World:
    """Two frames, their streams and a clock; one call runs one cycle of the step."""

    def __init__(self, main, monkeypatch):
        self.main, self.step = main, main.seam_step
        self.cases = _cases()
        self.a, self.b = self.cases.tied_pair()
        self.frames = [_frame("fa", self.a.frame), _frame("fb", self.b.frame)]
        self.pools = {"fa": FakePool(self.step, self.a.events), "fb": FakePool(self.step, self.b.events)}
        self.cards = FakeCards({"http://fa-registry:8000": self.a.frame, "http://fb-registry:8000": self.b.frame})
        self.clock = [self.cases.T0]
        monkeypatch.setattr(self.step, "_now", lambda: self.clock[0])
        self.key = _key(main)
        self.lock = asyncio.Lock()

    async def _pool(self, cfg):
        return self.pools[cfg["id"]]

    async def _teg(self, cfg):
        return None

    def cycle(self, at_s, key="default"):
        self.clock[0] = self.cases.T0 + timedelta(seconds=at_s)
        asyncio.run(self.step.cycle(self.frames, self._pool, self._teg, self.key if key == "default" else key, self.lock,
                                    "shadow", self.cards, 30.0))

    def rows(self):
        return asyncio.run(self.main.db.seam_history(self.pair(), limit=200))

    def pair(self):
        return self.step.seam.pair_name(self.a.frame, self.b.frame)

    def scratch(self, payload):
        """A from-scratch run of the rules over the same events, at the payload's own starts and positions."""
        seam = self.step.seam
        by = {f["frame"]: f for f in payload["frames"]}
        sides = []
        for s in (self.a, self.b):
            f = by[s.frame]
            acc = seam.accumulate(s.frame, s.events, f["from_seq"], f["position"])
            sides.append(seam.Side(acc, f["from_seq"], f["from_read_at"], f["position"], f["read_at"]))
        _, body = seam.compute(sides, payload["computed_at"])
        return body


def _body(payload):
    b = {k: v for k, v in payload.items() if k not in ("chain_index", "prev_digest", "mode")}
    b["invariants"] = {k: v for k, v in payload["invariants"].items() if k != "reserves_match_their_moves"}
    return b


def _swap(w, n, t):
    c, s = w.cases, w.cases.sid(900 + n)
    c.fx_send(w.a, w.b, s, t, **c.POOL)
    c.lock(w.a, s, t + 4, c.POOL["amount_in"])
    c.credit(w.b, s, t + 6, c.POOL["amount_out"])
    return s


@pytest.fixture()
def world(main, monkeypatch):
    main.seam_step.STATE.update({"verdicts": {}, "unreadable": {}, "unpaired": [], "pairs": {}})
    main.seam_step._pairs.clear(); main.seam_step._frame_reads.clear(); main.seam_step._card_td.clear()
    return World(main, monkeypatch)


def test_the_cycle_by_cycle_verdict_equals_a_from_scratch_run_and_survives_a_restart(world):
    w = world
    w.cycle(0)
    assert w.rows() == [], "the first cycle reads the heads only"
    w.cycle(60)
    rows = w.rows()
    assert len(rows) == 1
    p0 = json.loads(rows[0]["payload"])
    assert p0["chain_index"] == 0 and p0["prev_digest"] is None and p0["mode"] == "shadow"
    starts = {f["frame"]: (f["from_seq"], f["from_read_at"]) for f in p0["frames"]}
    assert all(f["from_seq"] == f["position"] == 1 and f["ties_from_seq"] == 1 for f in p0["frames"])
    assert _body(p0) == w.scratch(p0)

    s1 = _swap(w, 1, 1000)
    w.cycle(1100)                                  # the swap is above the position this cycle reads (the previous head)
    p1 = json.loads(w.rows()[0]["payload"])
    assert p1["counts"]["matched"] == 0 and p1["chain_index"] == 1 and p1["prev_digest"] == w.rows()[1]["digest"]
    w.cycle(3000)
    p2 = json.loads(w.rows()[0]["payload"])
    assert p2["counts"]["matched"] == 1, p2["counts"]
    assert {f["frame"]: (f["from_seq"], f["from_read_at"]) for f in p2["frames"]} == starts, "the starts never move"
    assert _body(p2) == w.scratch(p2)

    # a credit with no send lands; then the process restarts: the starts come from the first verdict, the window is read again
    w.cases.credit(w.b, w.cases.sid(999), 3100, "5.000000000000000000")
    w.cycle(4500)
    w.step._pairs.clear(); w.step._frame_reads.clear()
    w.step.STATE.update({"verdicts": {}, "unreadable": {}, "unpaired": [], "pairs": {}})
    w.cycle(6000)
    w.cycle(6060)
    p3 = json.loads(w.rows()[0]["payload"])
    assert {f["frame"]: (f["from_seq"], f["from_read_at"]) for f in p3["frames"]} == starts
    assert p3["counts"]["orphan"] == 1 and p3["verdict"] == "breach" and p3["counts"]["matched"] == 1
    assert _body(p3) == w.scratch(p3)
    chain = [json.loads(r["payload"])["chain_index"] for r in reversed(w.rows())]
    assert chain == list(range(len(chain))), "one chain, no gap, across the restart"
    assert s1


def test_a_ties_start_after_the_first_verdict_starts_the_fx_window_there(world):
    w = world
    w.a.events.clear(); w.b.events.clear()
    w.a.plain(-100); w.b.plain(-100)                # neither frame tied before the first verdict
    w.cycle(0); w.cycle(60)
    p0 = json.loads(w.rows()[0]["payload"])
    assert all(f["ties_from_seq"] is None for f in p0["frames"]) and p0["verdict"] == "not_measured"
    w.a.tie(200); w.b.tie(200)
    _swap(w, 2, 1500)
    w.cycle(1600); w.cycle(3000)
    p = json.loads(w.rows()[0]["payload"])
    assert p["counts"]["matched"] == 1 and all(f["ties_from_seq"] == 2 for f in p["frames"])
    assert _body(p) == w.scratch(p)


def test_an_unreadable_frame_or_no_key_writes_no_verdict(world):
    w = world
    w.cycle(0); w.cycle(60)
    n = len(w.rows())
    w.pools["fb"].fail = True
    w.cycle(120)
    assert len(w.rows()) == n
    u = w.step.STATE["unreadable"]
    assert u[("sandbox", w.pair(), w.b.frame)] == 1 and u[("sandbox", w.pair(), w.a.frame)] == 0
    w.pools["fb"].fail = False
    w.cycle(180, key=None)
    assert len(w.rows()) == n, "no key loaded: no verdict"
    w.cycle(240)
    assert len(w.rows()) == n + 1 and u[("sandbox", w.pair(), w.b.frame)] == 0


def test_the_pairing_and_each_unpaired_reason(main):
    step = main.seam_step
    step._card_td.clear()
    cards = FakeCards({"http://p1-registry:8000": "p1.test", "http://p2-registry:8000": "p2.test",
                       "http://mm-registry:8000": "other.test", "http://s1-registry:8000": "s.test",
                       "http://s2-registry:8000": "s.test", "http://al-registry:8000": "al.test"})
    frames = [_frame("p1", "p1.test", "prod"), _frame("p2", "p2.test", "prod"),
              _frame("ns", "ns.test", "prod", dsn=""), _frame("nt", "", "prod"),
              _frame("cu", "cu.test", "prod"), _frame("mm", "mm.test", "prod"),
              _frame("s1", "s.test", "sandbox"), _frame("s2", "s.test", "sandbox"), _frame("al", "al.test", "sandbox"),
              _frame("x1", "x1.test", "legacy"), _frame("x2", "x2.test", "legacy"), _frame("x3", "x3.test", "legacy")]
    for x in ("x1", "x2", "x3"):
        cards.tds[f"http://{x}-registry:8000"] = f"{x}.test"
    pairs, unpaired = asyncio.run(step.form_pairs(frames, cards))
    assert [(p, t) for p, t, _ in pairs] == [("p1.test~p2.test", "prod")]
    got = {u["id"]: u["reason"] for u in unpaired}
    assert got == {"ns": "no_stream", "nt": "no_trust_domain", "cu": "card_unreadable", "mm": "trust_domain_mismatch",
                   "s1": "same_trust_domain", "s2": "same_trust_domain", "al": "alone_in_tier",
                   "x1": "tier_over_two", "x2": "tier_over_two", "x3": "tier_over_two"}
    assert set(got.values()) <= set(step.UNPAIRED_REASONS)
    # a card that was read keeps its value when a later read fails
    cards.tds.pop("http://p1-registry:8000")
    pairs, _ = asyncio.run(step.form_pairs(frames, cards))
    assert [p for p, _, _ in pairs] == ["p1.test~p2.test"]


def test_off_computes_and_publishes_nothing(main):
    step = main.seam_step
    assert step.metrics_lines("off") == []
    assert asyncio.run(step.run_forever([], None, None, lambda: None, asyncio.Lock(), "off", 60)) is None


def test_the_routes_the_health_field_the_frames_field_and_the_series(world, monkeypatch):
    from fastapi.testclient import TestClient
    w = world

    async def _idle(*a, **k):
        return None
    monkeypatch.setattr(w.step, "run_forever", _idle)      # the app's own step task must not run beside this one
    w.cycle(0); w.cycle(60)
    _swap(w, 3, 1000)
    w.cycle(1100); w.cycle(3000)
    pair = w.pair()
    with TestClient(w.main.app) as c:
        listing = c.get("/api/auditor/seam").json()
        assert listing["standard"] == "TPSA-SEAM-1.0" and listing["mode"] == "shadow"
        assert [r["pair"] for r in listing["pairs"]] == [pair]
        newest = c.get(f"/api/auditor/seam/{pair}").json()
        assert newest == listing["pairs"][0] and set(newest) == {"id", "pair", "ts", "payload", "digest", "prev_digest",
                                                                 "signature", "kid"}
        swapped = "~".join(reversed(pair.split("~")))
        r = c.get(f"/api/auditor/seam/{swapped}")
        assert r.status_code == 404 and r.json() == {"error": f"no seam verdict for '{swapped}'"}
        h = c.get(f"/api/auditor/seam/{pair}/history", params={"limit": 2}).json()
        assert h["pair"] == pair and [v["id"] for v in h["verdicts"]] == sorted([v["id"] for v in h["verdicts"]], reverse=True)
        assert len(h["verdicts"]) == 2
        older = c.get(f"/api/auditor/seam/{pair}/history", params={"before_id": h["verdicts"][-1]["id"]}).json()
        assert all(v["id"] < h["verdicts"][-1]["id"] for v in older["verdicts"]) and older["verdicts"]
        assert c.get(f"/api/auditor/seam/{pair}/history", params={"limit": 0}).status_code == 422
        assert c.get(f"/api/auditor/seam/{pair}/history", params={"limit": 201}).status_code == 422
        assert c.get("/health").json()["seam_mode"] == "shadow"
        assert all("trust_domain" in f for f in c.get("/api/auditor/frames").json())
    lines = "\n".join(w.step.metrics_lines("shadow"))
    assert f'auditor_seam_moves{{tier="sandbox",pair="{pair}",class="matched"}} 1' in lines
    assert f'auditor_seam_breach{{tier="sandbox",pair="{pair}"}} 0' in lines
    assert f'auditor_seam_unreadable{{tier="sandbox",pair="{pair}",frame="{w.a.frame}"}} 0' in lines
    assert "auditor_seam_reserves_match{" not in lines, "no series while the value is null"
    w.step.STATE["verdicts"][pair]["mode"] = "on"; w.step.STATE["verdicts"][pair]["verdict"] = "breach"
    assert f'auditor_seam_breach{{tier="sandbox",pair="{pair}"}} 1' in "\n".join(w.step.metrics_lines("on"))
    w.step.STATE["verdicts"].clear()
    assert "auditor_seam_moves{" not in "\n".join(w.step.metrics_lines("shadow")), "no verdict: no verdict series"


def test_the_signed_row_verifies_under_the_auditor_key(world):
    import base64
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    w = world
    w.cycle(0); w.cycle(60)
    row = w.rows()[0]
    def b64(x):
        return base64.urlsafe_b64decode(x + "=" * (-len(x) % 4))
    Ed25519PublicKey.from_public_bytes(b64(w.key.jwk["x"])).verify(b64(row["signature"]), row["payload"].encode())
    assert row["kid"] == w.key.kid and row["ts"] == json.loads(row["payload"])["computed_at"]


def test_the_reserve_invariant_reads_one_teg_statement(main):
    step = main.seam_step

    class Teg:
        def __init__(self, row):
            self.row = row

        async def fetchrow(self, sql, did, timeout=None):
            assert sql == step.RESERVE_SQL and did == RES
            return self.row

    assert asyncio.run(step.reserves_match(Teg(("10", "10", "0", "10")))) is True
    assert asyncio.run(step.reserves_match(Teg(("10", "9", "0", "10")))) is False
    assert asyncio.run(step.reserves_match(Teg(("10", "10", "1", "10")))) is False
    assert asyncio.run(step.reserves_match(Teg(None))) is None
    assert asyncio.run(step.reserves_match(None)) is None
