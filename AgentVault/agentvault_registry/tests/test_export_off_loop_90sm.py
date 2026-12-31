"""V0691 90-SM C8: the plain work over a whole export runs beside the worker's event loop, and what a reader recomputes
from the body it received is still the digest the read log holds (theprotocol-sdk's audit evidence check)."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import threading
from types import SimpleNamespace

from agentvault_registry.routers import audit_grants as routes
from agentvault_registry.routers import developers
from agentvault_registry.services import audit_grants as ag

NOW = dt.datetime.now(dt.timezone.utc)
DATA = {"profile": {"id": 1, "display_name": "Jürgen ☃ 東京", "email": "a@b.example", "contact": "a@b.example", "balance": 0.1 + 0.2, "password_hash": "x"},
        "agents": [{"did": f"did:theprotocol:a{i}", "note": None, "ok": True} for i in range(300)]}


def _serving(monkeypatch, logged):
    monkeypatch.setenv("AUDIT_GRANTS_MODE", "on")
    grant_row = SimpleNamespace(id="agr_test", scope_kind="developer", scope_ref="1", grantee_developer_id=9,
                                grantee_remote_identity=None, grantee_remote_registry=None, expires_at=NOW + dt.timedelta(days=5),
                                revoked_at=None, created_at=NOW, rate_per_hour=60, last_read_at=None, reads_version=2)

    async def grant(db, grant_id):
        return grant_row

    async def issuer(db, g):
        return SimpleNamespace(id=1)

    async def nobody(db, g):
        return []

    async def none_this_hour(db, grant_id):
        return 0

    async def log_read(db, g, read_name, endpoint, question, rows, reader_id, reader_remote, *, answer_sha256, now):
        logged.append((rows, answer_sha256))

    async def account(db, g, i):
        return DATA
    for name, fn in (("_grant", grant), ("_issuer_still_holds", issuer), ("_audited_people", nobody),
                     ("_reads_last_hour", none_this_hour), ("_log_read", log_read)):
        monkeypatch.setattr(ag, name, fn)
    monkeypatch.setattr(ag, "_notice", lambda *a, **k: None)
    monkeypatch.setitem(ag.READS["developer"], "account", (account, "the account"))


def _serve():
    return ag.serve_read(object(), SimpleNamespace(id=9), "agr_test", "account", endpoint="/x", params={})


async def test_the_digest_in_the_log_is_the_one_a_reader_recomputes_from_the_body(monkeypatch):
    logged = []
    _serving(monkeypatch, logged)
    response = await routes._run(_serve())
    body = json.loads(response.body)
    recomputed = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    assert logged == [(300, recomputed)]
    assert body["data"]["profile"]["display_name"] == "Jürgen ☃ 東京" and "password_hash" not in body["data"]["profile"]
    assert "email" not in body["data"]["profile"] and body["data"]["profile"]["contact"] == ag.WITHHELD


async def test_the_whole_answer_is_worked_on_beside_the_loop(monkeypatch):
    logged, where = [], {}
    _serving(monkeypatch, logged)
    finished, loop_thread = ag._finished, threading.get_ident()

    def seen(*args):
        where["answer"] = threading.get_ident()
        return finished(*args)

    class _Response(routes.JSONResponse):
        def render(self, content):
            where["bytes"] = threading.get_ident()
            return super().render(content)

    monkeypatch.setattr(ag, "_finished", seen)
    monkeypatch.setattr(routes, "JSONResponse", _Response)
    await routes._run(_serve())
    assert where["answer"] != loop_thread and where["bytes"] != loop_thread
    where.clear()
    await routes._passport_answer((200, {"data": []}))
    assert where["bytes"] != loop_thread


async def test_the_account_export_is_encoded_beside_the_loop(monkeypatch):
    where, loop_thread = {}, threading.get_ident()

    class _Nothing:
        def scalars(self):
            return self

        def all(self):
            return []

        def fetchall(self):
            return []

        def scalar_one_or_none(self):
            return None

        def mappings(self):
            return self

        def __iter__(self):
            return iter(())

    class _Db:
        async def execute(self, *a, **k):
            return _Nothing()

    def dumps(*args, **kwargs):
        where["export"] = threading.get_ident()
        return json.dumps(*args, **kwargs)

    monkeypatch.setattr(developers, "json", SimpleNamespace(dumps=dumps, loads=json.loads))
    class _Account(SimpleNamespace):
        def __getattr__(self, name):
            return None

    response = await developers.export_my_account(current_developer=_Account(id=7, name="F", email="f@b.example"), db=_Db())
    assert where["export"] != loop_thread
    assert json.loads(response.body)["profile"]["id"] == 7 and response.body.startswith(b'{\n  "export_version"')
