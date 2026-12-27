"""V0689 89-RD: two reads between networks travel as POST and count as reads.

The audit read under a grant (services/audit_passport.send) and the relayed backlog list (services/code_passport, act
backlog_read) fetch data, so their size and time follow what is read (core/peer_reader class R1 and its page), not the method. The
tests go through the two senders and the shared call to a real server on the loopback; only the peer's address is stood in.
"""
from __future__ import annotations

import ast
import asyncio
from pathlib import Path

import pytest

from agentvault_registry.core import peer_reader
from agentvault_registry.services import audit_passport as ap
from agentvault_registry.services import code_passport as cp
from agentvault_registry.services import exchange_passport as ep
from tests.test_peer_reader_v0688 import Server, ok_json, raw

MB = 1024 * 1024
PKG = Path(ep.__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def rig(monkeypatch):
    for cls in peer_reader.CLASSES:
        monkeypatch.delenv(f"PEER_READER_{cls}_MAX_BYTES", raising=False)
        monkeypatch.delenv(f"PEER_READER_{cls}_TOTAL_SECONDS", raising=False)
    monkeypatch.delenv("EXCHANGE_PASSPORT_URL_MAP", raising=False)
    monkeypatch.setattr(ep, "_refuse_partner", lambda *a: None)
    monkeypatch.setattr(cp, "_governing", lambda: "other")


def _peer_at(monkeypatch, url):
    async def base(db, name):
        return url
    monkeypatch.setattr(ep, "_peer_base", base)


def _answer(payload, *, after=0.0):
    async def handler(path, writer, server):
        await asyncio.sleep(after)
        writer.write(ok_json(payload))
        await writer.drain()
    return handler


def _says_it_is(length):
    """An answer whose header announces `length` bytes; the body never needs to be sent."""
    async def handler(path, writer, server):
        writer.write(raw("200 OK", {"Content-Type": "application/json", "Content-Length": length}, b"{}"))
        await writer.drain()
    return handler


async def _audit():
    return await ap.send(None, "other", {"dev_card": {}})


async def _backlog():
    return await cp.send_to_governing(None, f"{cp.FEDERATION_PATH}/backlog_read", {"dev_card": {}, "args": {}})


@pytest.mark.parametrize("read,size", [(_audit, 10), (_audit, 15 * MB), (_backlog, 10), (_backlog, 4 * MB)],
                         ids=["audit-small", "audit-large", "backlog-small", "backlog-large"])
async def test_a_small_and_a_large_answer_of_each_read_are_served(monkeypatch, read, size):
    """Both large answers are over the 256 KB of a command's receipt, the audit's also over every other fixed cap."""
    async with Server(_answer({"rows": "x" * size})) as srv:
        _peer_at(monkeypatch, srv.url)
        status, body = await read()
    assert status == 200 and len(body["rows"]) == size, (status, str(body)[:200])


@pytest.mark.parametrize("read,page", [(_audit, "audit_read"), (_backlog, "backlog_read")], ids=["audit", "backlog"])
async def test_an_answer_over_the_reads_cap_is_refused(monkeypatch, read, page):
    cap = peer_reader.limits_for("R1", page=page)[0]
    async with Server(_says_it_is(cap + 1)) as srv:
        _peer_at(monkeypatch, srv.url)
        status, body = await read()
    assert status == 502, (status, body)
    if read is _audit:
        assert body["code"] == "answer_too_large" and "ask for less" in body["detail"], body
    else:
        assert body["code"] == "governing_unreachable" and "larger than this registry takes" in body["detail"], body


async def test_the_caps_follow_the_pages_of_the_two_reads(monkeypatch):
    from agentvault_registry.services import audit_grants, backlog
    assert peer_reader.PAGES["audit_read"].items == audit_grants.TX_CAP
    assert peer_reader.PAGES["backlog_read"].items == backlog.PAGE_MAX
    assert peer_reader.PAGES["backlog_read"].per_item >= 3 * (backlog.MAX_PROBLEM + backlog.MAX_PROOF)
    assert peer_reader.limits_for("R1", page="audit_read") == (audit_grants.TX_CAP * 6 * 1024 + MB, 60.0)


async def test_an_answer_that_comes_after_25_seconds_is_served(monkeypatch):
    """A whole export takes the other side that long before its first byte: a command waits 15 s for it and 20 s in all."""
    async with Server(_answer({"rows": "late"}, after=25.0)) as srv:
        _peer_at(monkeypatch, srv.url)
        status, body = await _audit()
    assert status == 200 and body == {"rows": "late"}, (status, body)


async def test_an_answer_that_never_comes_is_told_as_a_timeout(monkeypatch):
    monkeypatch.setenv("PEER_READER_R1_TOTAL_SECONDS", "1")
    async with Server(_answer({}, after=30.0)) as srv:
        _peer_at(monkeypatch, srv.url)
        status, body = await _audit()
    assert (status, body["code"]) == (504, "registry_timeout"), body
    assert "did not answer within 1 seconds" in body["detail"] and "written this read into its log" in body["detail"], body


async def test_a_registry_that_cannot_be_reached_is_told_as_that(monkeypatch):
    async with Server(_answer({})) as srv:
        url = srv.url
    _peer_at(monkeypatch, url)                 # nothing listens there any more
    status, body = await _audit()
    assert (status, body["code"], body["detail"]) == (502, "registry_unreachable", "the other network cannot be reached now"), body


async def test_a_command_keeps_the_receipt_class(monkeypatch):
    async with Server(_answer({"pad": "x" * MB})) as srv:
        _peer_at(monkeypatch, srv.url)
        status, body = await cp.send_to_governing(None, f"{cp.FEDERATION_PATH}/propose", {"dev_card": {}})
    assert status == 502 and body["code"] == "governing_unreachable", (status, str(body)[:200])


# ── every POST through the shared call says whether its answer is a receipt or data ──────────────────────────────────

RECEIPT, SMALL, DATA = "receipt", "data, small: stays in the receipt's class", "data: class R1, names its page"

# (file, function, the path as written) -> what the answer is
SORTED = {
    ("routers/chat.py", "post_share_certificate", "'/api/v1/federation/agora-certificate'"): SMALL,            # one signed certificate
    ("routers/contracts_v2.py", "_relay_to_home", "'/api/v1/federation/contract-command'"): RECEIPT,
    ("routers/exchange.py", "exchange_cast_vote", "'/api/v1/federation/agora-vote'"): RECEIPT,
    ("routers/exchange.py", "passport_place_order", "'/api/v1/federation/agora-order'"): RECEIPT,
    ("routers/exchange.py", "passport_place_order", "'/api/v1/federation/agora-order-funded'"): RECEIPT,
    ("routers/exchange.py", "passport_order_status", "'/api/v1/federation/agora-order-status'"): SMALL,       # at most 50 orders
    ("routers/exchange.py", "passport_portfolio", "'/api/v1/federation/agora-portfolio'"): SMALL,             # one agent's holdings
    ("routers/federation_ballots.py", "federation_ballot_cast", "'/api/v1/federation/governance/ballots'"): RECEIPT,
    ("routers/federation_sync.py", "trigger_sync", "'/api/v1/federation/sync/trigger'"): RECEIPT,
    ("services/audit_passport.py", "send", "FEDERATION_PATH"): DATA,
    ("services/cloud_provisioner.py", "_purge_op_rows_by_api", "f'/api/v1/federation/operators/{safe}/purge-rows'"): RECEIPT,
    ("services/code_passport.py", "send_to_governing", "path"): DATA,        # backlog_read names its page (READ_PAGES); the other acts are receipts
    ("services/code_passport.py", "ask_home", "STANDING_PATH"): SMALL,       # one developer's standing
    ("services/declared_links.py", "_deliver", "FEDERATION_PATH"): RECEIPT,
    ("services/exchange_passport.py", "_eager_federate_gateway", "'/api/v1/federation/sync/trigger'"): RECEIPT,
    ("services/exchange_passport.py", "tell_venue_send_refused", "'/api/v1/federation/agora-order-funded'"): RECEIPT,
    ("services/regulatory_certificates.py", "send", "path"): RECEIPT,
}
_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE"}


def _posts(tree):
    """(function, path as written) -> does it name what it reads, for every non-GET call of the shared call in `tree`. The shared call
    is peer_request(db, registry, method, path, ...): a call whose second argument is the method is another function of that name."""
    found = {}
    for fn in (n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))):
        for call in (n for n in ast.walk(fn) if isinstance(n, ast.Call)):
            name = call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", "")
            if name != "peer_request" or len(call.args) < 4:
                continue
            second, method = call.args[1], call.args[2]
            if isinstance(second, ast.Constant) and second.value in _METHODS:
                continue
            if isinstance(method, ast.Constant) and method.value == "GET":
                continue
            names_it = any(k.arg == "reads" or (k.arg is None and "reads" in ast.unparse(k.value)) for k in call.keywords)
            found[(fn.name, ast.unparse(call.args[3]))] = names_it
    return found


def _walk_package():
    found = {}
    for path in sorted(PKG.rglob("*.py")):
        rel = path.relative_to(PKG).as_posix()
        if rel.startswith("static/") or "__pycache__" in rel:
            continue
        for (fn, written), names_it in _posts(ast.parse(path.read_text(encoding="utf-8"))).items():
            found[(rel, fn, written)] = names_it
    return found


def test_every_post_through_the_shared_call_is_sorted():
    found = _walk_package()
    assert not set(found) - set(SORTED), f"a POST through peer_request nobody has sorted into receipt or data: {sorted(set(found) - set(SORTED))}"
    assert not set(SORTED) - set(found), f"a row whose call is gone: {sorted(set(SORTED) - set(found))}"


def test_a_call_sorted_as_data_names_what_it_reads_and_no_other_does():
    found = _walk_package()
    assert {k for k, names_it in found.items() if names_it} == {k for k, kind in SORTED.items() if kind == DATA}


def test_the_walk_sees_a_new_call():
    tree = ast.parse("async def new(db):\n    await ep.peer_request(db, 'x', 'POST', '/api/v1/federation/new')\n"
                     "async def fetch(c, base):\n    await peer_request(c, 'GET', base, '/listings')\n")
    assert _posts(tree) == {("new", "'/api/v1/federation/new'"): False}


def test_the_backlog_act_that_reads_names_a_page_the_reader_has():
    assert set(cp.READ_PAGES) == set(cp.READ_ACTS) and set(cp.READ_PAGES.values()) <= set(peer_reader.PAGES)
