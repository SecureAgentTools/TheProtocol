"""V0680 80-FX (order gwo_19ae23e15b1d5bddd23590d1): a frame that joins a network takes the NETWORK's FX anchor, not its peer's ticker.

The reserve keepers peg every frame's @fx_reserve to one anchor frame (background_tasks/fx_reserve_keeper: the anchor floats, the
others track it). The federate step chose the anchor per pair: "the peer stood first: it is the anchor". With a third frame that is
wrong: Sandbox R federated with Sandbox Beta after Beta tracked Sandbox Alpha, and the step PUT Beta's keeper with anchor SBXB, so the
sandbox read two anchors (measured 2026-11-29: Alpha SBXA, Beta SBXB, R SBXB).

  * network_anchor reads the peer's keeper: its anchor when the keeper is on, "" when it is off, absent or unreadable;
  * the step takes --fx-anchor, else that, else the peer's ticker: a first federation (a fresh peer, its keeper off) is unchanged.
RED before: network_anchor did not exist and the step took the peer's ticker.
"""
import importlib.util
import inspect
import os

HERE = os.path.dirname(os.path.abspath(__file__))
DRIVER_DIR = os.path.dirname(HERE)


def _load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(DRIVER_DIR, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


fed = _load("standup_federate")
PEER = {"name": "sbx-beta", "ticker": "SBXB", "registry_port": 8250}


def _answer(monkeypatch, status, body):
    seen = []

    def _http(method, url, *a, **k):
        seen.append((method, url))
        return status, body
    monkeypatch.setattr(fed, "http", _http)
    return seen


def test_the_peers_keeper_names_the_networks_anchor(monkeypatch):
    seen = _answer(monkeypatch, 200, {"enabled": True, "anchor_currency": "sbxa", "ratio_vs_anchor": "1"})
    assert fed.network_anchor(PEER, "tok") == "SBXA"
    assert seen == [("GET", f"{fed.base(PEER)}/api/v1/teg/fx/reserve-keeper")]
    _answer(monkeypatch, 200, {"config": {"enabled": True, "anchor_currency": "SBXA"}})
    assert fed.network_anchor(PEER, "tok") == "SBXA"


def test_a_peer_whose_keeper_is_off_or_unread_names_no_anchor(monkeypatch):
    for status, body in ((200, {"enabled": False, "anchor_currency": "AVT"}), (200, {"enabled": True, "anchor_currency": ""}),
                         (404, {"detail": "not found"}), (0, None), (200, ["odd"])):
        _answer(monkeypatch, status, body)
        assert fed.network_anchor(PEER, "tok") == "", (status, body)


def test_the_step_takes_the_flag_then_the_network_then_the_peers_ticker():
    src = inspect.getsource(fed)
    line = next(l for l in src.splitlines() if l.strip().startswith("anchor = anchor_ccy"))
    assert line.strip() == 'anchor = anchor_ccy or network_anchor(peer, peer_tok) or peer["ticker"]', line


# ── the verify reads every page of the peer table (the proof's first run stopped on it) ──────────────────────────────────────────

def _peer_table(monkeypatch, n, default_limit=100):
    rows = [{"id": i, "name": f"peer-{i}", "trust_domain": f"t{i}.test", "peer_type": "discovered", "status": "INACTIVE"}
            for i in range(1, n)]
    rows.append({"id": 129, "name": "sandbox-g", "trust_domain": "sandbox-g.theprotocol.cloud", "peer_type": "frame",
                 "status": "ACTIVE", "base_url": "https://sandbox-g.theprotocol.cloud:8443"})
    asked = []

    def _http(method, url, *a, **k):
        from urllib.parse import parse_qs, urlsplit
        q = parse_qs(urlsplit(url).query)
        limit, skip = int(q.get("limit", [default_limit])[0]), int(q.get("skip", [0])[0])
        asked.append((limit, skip))
        return 200, {"items": rows[skip:skip + limit], "pagination": {}}
    monkeypatch.setattr(fed, "http", _http)
    return rows, asked


def test_the_verify_finds_a_frame_row_past_the_first_hundred(monkeypatch):
    _peer_table(monkeypatch, 113)                                  # sbx-alpha's count; Gallery's row the last of them
    row = fed.peer_row({"name": "sbx-alpha", "registry_port": 8150}, "tok", "sandbox-g.theprotocol.cloud")
    assert row.get("id") == 129 and row.get("status") == "ACTIVE", row


def test_every_page_is_read_when_the_table_is_larger_than_one(monkeypatch):
    rows, asked = _peer_table(monkeypatch, 2500)
    assert len(fed.all_peer_rows({"name": "x", "registry_port": 1}, "tok")) == len(rows)
    assert asked == [(1000, 0), (1000, 1000), (1000, 2000)], asked


# ── an approve the approver could not verify YET is asked again; any other refusal is final ─────────────────────────────────────

UNVERIFIED = {"error": {"detail": "federation licence required: sandbox-b.theprotocol.cloud holds no network licence this frame "
                                  "can verify (presented licence: unverified (no verified licence list from sandbox-a.theprotocol.cloud)). "
                                  "The network's genesis issues one (approve there with network_licence_plan)."}}
STALE = {"error": {"detail": "federation licence required: x.test holds no network licence this frame can verify (presented licence: "
                             "unverified (the licence list from sandbox-a.theprotocol.cloud is 90000 s old (max 86400)))."}}
REVOKED = {"error": {"detail": "federation licence required: x.test holds no network licence this frame can verify (presented licence: "
                               "revoked (the issuer's list says revoked))."}}
NONE_PRESENTED = {"error": {"detail": "federation licence required: x.test holds no network licence this frame can verify "
                                      "(no network licence presented)."}}


def test_only_the_not_yet_verified_refusal_is_asked_again():
    assert fed.approve_could_not_verify(403, UNVERIFIED) and fed.approve_could_not_verify(403, STALE)
    for st, r in ((403, REVOKED), (403, NONE_PRESENTED), (409, UNVERIFIED), (200, {"status": "approved"}), (403, None)):
        assert not fed.approve_could_not_verify(st, r), (st, r)


def _approve_run(monkeypatch, answers):
    calls = []

    def _http(method, url, *a, **k):
        calls.append((method, url))
        if url.endswith("frame-invitations?status=completed"):
            return 200, {"invitations": []}
        if "frame-invitations?status=pending" in url:   # the step lists what is pending before it sends (V0686 86-NW)
            return 200, {"invitations": []}
        if url.endswith("/api/v1/federation/frame-invitations"):
            return 200, {"id": "inv-1"}
        return answers.pop(0)
    monkeypatch.setattr(fed, "http", _http)
    monkeypatch.setattr(fed.time, "sleep", lambda s: None)
    monkeypatch.setattr(fed, "log", lambda *a, **k: None)
    peer = {"name": "sbx-beta", "td": "sandbox-b.theprotocol.cloud", "bundle_url": "b", "fed_url": "f", "es_public_url": "e",
            "admin_email": "a@x.test"}
    return calls, peer


def test_the_approve_is_asked_again_on_the_same_invitation_until_it_verifies(monkeypatch):
    calls, peer = _approve_run(monkeypatch, [(403, UNVERIFIED), (403, UNVERIFIED),
                                             (200, {"status": "approved", "peer_registry_id": 7})])
    pid, _key, reused, _lic = fed.ensure_approved({"name": "sandbox-g", "registry_port": 8800}, "tok", peer, "n")
    assert pid == 7 and reused is False
    approves = [u for m, u in calls if u.endswith("/approve")]
    assert len(approves) == 3 and set(approves) == {approves[0]} and "/inv-1/approve" in approves[0], approves
    assert sum(1 for m, u in calls if u.endswith("/api/v1/federation/frame-invitations")) == 1   # one invitation, never two


def test_a_bad_licence_is_refused_at_once(monkeypatch):
    import pytest
    calls, peer = _approve_run(monkeypatch, [(403, REVOKED), (200, {"status": "approved"})])
    with pytest.raises(SystemExit) as e:
        fed.ensure_approved({"name": "sandbox-g", "registry_port": 8800}, "tok", peer, "n")
    assert "refused HTTP 403" in str(e.value)
    assert sum(1 for m, u in calls if u.endswith("/approve")) == 1
