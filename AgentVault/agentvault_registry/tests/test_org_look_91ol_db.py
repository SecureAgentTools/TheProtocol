"""91-OL (sessionlogs2026/orders_v0691/DESIGN_91OL.md, decisions 1 and 2): an organization's logo after its members voted for it, through the REAL
routes on a REAL Postgres.

  read once    the host of a logo_url is asked once, at the proposal: a host that counts, and that answers another picture the second time, shows the
               first one after the vote, and no read of the change asks it again. A logo_file asks no host at all.
  refused      a redirect, an inside address, a picture over 256 KB, an SVG named .png, a server that never ends, a digest written into the
               proposal, two logos at once, a logo_file that is not base64: 422 from our checker, and nothing is stored
  the vote     the members read the picture they vote on; the apply makes exactly those bytes the organization's hosted logo, and a picture
               exchanged after the proposal is never shown
  the undo     puts the earlier logo back byte for byte (or takes the logo away when there was none), and is refused when the logo shown now is
               not this change's (a newer upload)

Skipped unless CODE_DISTRIBUTIONS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...). Skipped, never silently passed.
"""
from __future__ import annotations

import os

import pytest

if not os.environ.get("CODE_DISTRIBUTIONS_TEST_DB"):
    pytest.skip("needs a REAL Postgres database it may wipe: set CODE_DISTRIBUTIONS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import asyncio  # noqa: E402
import base64  # noqa: E402
import functools  # noqa: E402
import hashlib  # noqa: E402
import socket  # noqa: E402

import httpx  # noqa: E402

from tests.test_content_changes_v0667_db import deciders_vote_for, one, propose, settings, vote_all, world  # noqa: E402,F401

from agentvault_registry.services import org_logo  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\x00" * 40
PNG2 = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\x01" * 40
JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"\x00" * 40
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
URL = "https://logo.example.org/mark.png"
ASKED = "logo.example.org/mark.png"
DNS = {"logo.example.org": ["93.184.216.34"], "inside.example.org": ["10.0.0.7"]}
REAL_FETCH = org_logo.fetch_proposed


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


@pytest.fixture(autouse=True)
def table_dns(monkeypatch):
    """The logo hosts answer from a table; every other name (the database's own) resolves as it does."""
    real = socket.getaddrinfo

    def getaddrinfo(host, port, *a, **k):
        if host in DNS:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (addr, port or 0)) for addr in DNS[host]]
        return real(host, port, *a, **k)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)


class Host:
    """The logo's host: counts what reaches it and answers each request with the next answer (the last one again after that). `probe`, when set,
    is read while the host answers (the database connections the registry holds then)."""

    def __init__(self, *answers):
        self.seen, self.asked, self.probed, self.probe = [], [], [], None
        self.answers = list(answers)
        self.transport = httpx.MockTransport(self)

    def __call__(self, request):
        self.seen.append(request.headers["host"] + request.url.path)
        self.asked.append(dict(request.headers))
        if self.probe is not None:
            self.probed.append(self.probe())
        a = self.answers[min(len(self.seen), len(self.answers)) - 1]
        # a stream, as a server's answer is: unread until the registry reads it
        return a if isinstance(a, httpx.Response) else httpx.Response(200, stream=httpx.ByteStream(a), headers={"content-type": "image/png"})


def serve(monkeypatch, host: Host) -> Host:
    """The real one read, under the outbound guard, with the host's answers as the connection layer."""
    monkeypatch.setattr(org_logo, "fetch_proposed", functools.partial(REAL_FETCH, inner=host.transport))
    return host


async def shown(w):
    rows = await one(w, "SELECT content_type, data, sha256 FROM organization_logos WHERE organization_id = :o", o=w.org)
    return {"content_type": rows[0]["content_type"], "data": bytes(rows[0]["data"]), "sha256": rows[0]["sha256"]} if rows else None


async def upload(w, raw: bytes, content_type: str = "image/jpeg"):
    """What the owner's upload writes (the same function the route calls)."""
    async with w.maker() as s:
        await org_logo.write(s, w.org, raw, content_type, sha(raw))
        await s.commit()


async def stored(w):
    return {t: (await one(w, f"SELECT count(*) AS n FROM {t}"))[0]["n"] for t in ("content_changes", "content_change_logos")}


async def applied(w, content):
    r = await propose(w, "branding", "branding", content)
    assert r.status_code == 201, r.text
    rec = (await vote_all(w, r.json()["id"], await deciders_vote_for(w))).json()
    assert rec["state"] == "applied", rec
    return rec


async def test_the_host_is_asked_once_and_the_first_picture_is_the_one_shown(world, monkeypatch):
    w = world
    host = serve(monkeypatch, Host(PNG, PNG2))
    r = await propose(w, "branding", "branding", {"tagline": "Lyceum", "logo_url": URL})
    assert r.status_code == 201, r.text
    rec = r.json()
    cid = rec["id"]
    assert rec["content"] == {"tagline": "Lyceum", "logo_url": URL, "logo_sha256": sha(PNG)}
    assert rec["checker"]["logo"] == {"sha256": sha(PNG), "size": len(PNG), "content_type": "image/png"} and "logo_bytes" not in rec["checker"]
    assert rec["logo"] == f"/api/v1/content-changes/{cid}/logo"
    pic = await w.call("GET", rec["logo"], as_="member")               # the picture the members vote on
    assert pic.status_code == 200 and pic.content == PNG and pic.headers["content-type"] == "image/png"
    assert pic.headers["x-content-type-options"] == "nosniff"
    assert await shown(w) is None, "nothing is shown before the ballot"
    rec = (await vote_all(w, cid, await deciders_vote_for(w))).json()
    assert rec["state"] == "applied"
    assert (await shown(w))["data"] == PNG, "the picture shown is not the one read at the proposal"
    assert rec["after"]["logo"] == sha(PNG) and rec["before"]["logo"] is None
    assert (await settings(w))["branding"]["logo_sha256"] == sha(PNG)
    for path in (f"/api/v1/content-changes/{cid}", "/api/v1/content-changes", rec["logo"]):
        assert (await w.call("GET", path, as_="member")).status_code == 200
    assert host.seen == [ASKED], f"the host was asked again: {host.seen}"
    from agentvault_registry.core import peer_reader
    assert host.asked[0].get("accept-encoding") == peer_reader._ACCEPT_ENCODING, "the codings asked for are the peer reader's"


async def test_a_logo_file_asks_no_host_and_its_bytes_are_shown(world, monkeypatch):
    w = world
    host = serve(monkeypatch, Host(PNG2))
    rec = await applied(w, {"logo_file": base64.b64encode(JPEG).decode()})
    assert host.seen == []
    assert "logo_file" not in rec["content"] and rec["content"]["logo_sha256"] == sha(JPEG)
    assert await shown(w) == {"content_type": "image/jpeg", "data": JPEG, "sha256": sha(JPEG)}


async def test_no_database_connection_is_held_while_the_host_answers(world, monkeypatch):
    w = world
    pool = w.maker.kw["bind"].sync_engine.pool
    host = serve(monkeypatch, Host(PNG))
    host.probe = pool.checkedout
    r = await propose(w, "branding", "branding", {"logo_url": URL})
    assert r.status_code == 201, r.text
    assert host.probed == [0], f"connections held while the host answered: {host.probed}"
    assert r.json()["logo"] and r.json()["content"]["logo_sha256"] == sha(PNG), "the proposal read on and stored after the host answered"


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
async def test_a_logo_file_with_line_breaks_is_taken(world, monkeypatch, newline):
    w = world
    big = PNG + bytes(range(256)) * 3
    b64 = base64.b64encode(big).decode()
    wrapped = newline.join(b64[i:i + 76] for i in range(0, len(b64), 76)) + newline
    assert newline in wrapped.strip()
    await applied(w, {"logo_file": wrapped})
    assert (await shown(w))["data"] == big


async def test_an_organization_writes_its_own_name_and_the_list_shows_it(world, monkeypatch):
    w = world
    from agentvault_registry.models import Organization
    async with w.maker() as s:
        (await s.get(Organization, w.org)).name = "TheProtocol Sessions"
        await s.commit()
    await _list(w, w.org, listed=True)
    await _vote_in(w, "branding", "branding", {"tagline": "TheProtocol Sessions builds tools"})
    assert (await _listed_answer(w))[w.org]["tagline"] == "TheProtocol Sessions builds tools"
    assert ((await _members_answer(w, "member"))[w.org].look or {}).get("tagline") == "TheProtocol Sessions builds tools"
    r = await propose(w, "console_text", "about", {"text": "TheProtocol Sessions, verified by TheProtocol."})
    assert r.status_code == 422 and "speaks for this registry" in r.json()["detail"], r.text


class _Endless(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield PNG[:8]
        while True:
            await asyncio.sleep(0.05)
            yield b"\x00"


REFUSED = {
    "redirect": ({"logo_url": URL}, Host(httpx.Response(302, headers={"location": "https://logo.example.org/b.png"}), PNG), "redirect"),
    "inside address": ({"logo_url": "https://inside.example.org/mark.png"}, Host(PNG), "does not fetch from"),
    "300 KB": ({"logo_url": URL}, Host(PNG + b"\x00" * (300 * 1024)), "over 256 KB"),
    "an SVG named .png": ({"logo_url": URL}, Host(SVG), "PNG or a JPEG"),
    "never ends": ({"logo_url": URL}, Host(httpx.Response(200, stream=_Endless())), "did not arrive within"),
    "a digest written by the proposer": ({"tagline": "x", "logo_sha256": sha(PNG)}, Host(PNG), "logo_sha256"),
    "two logos": ({"logo_url": URL, "logo_file": base64.b64encode(PNG).decode()}, Host(PNG), "not both"),
    "not base64": ({"logo_file": "this is not base64!"}, Host(PNG), "base64"),
    "a file over 256 KB": ({"logo_file": base64.b64encode(PNG + b"\x00" * (300 * 1024)).decode()}, Host(PNG), "256 KB"),
    "an SVG file": ({"logo_file": base64.b64encode(SVG).decode()}, Host(PNG), "PNG or a JPEG"),
    "a packed answer": ({"logo_url": URL}, Host(httpx.Response(200, stream=httpx.ByteStream(PNG), headers={"content-type": "image/png", "content-encoding": "br"})), "could not be read"),
}


@pytest.mark.parametrize("case", sorted(REFUSED))
async def test_a_logo_that_cannot_be_read_refuses_the_proposal_and_nothing_is_stored(world, monkeypatch, case):
    w = world
    monkeypatch.setattr(org_logo, "FETCH_TOTAL_SEC", 0.5)
    content, host, words = REFUSED[case]
    serve(monkeypatch, Host(*host.answers))
    r = await propose(w, "branding", "branding", content)
    assert r.status_code == 422, (case, r.status_code, r.text)
    assert r.json()["code"] == "checker_refused" and words in r.json()["detail"], (case, r.json())
    assert await stored(w) == {"content_changes": 0, "content_change_logos": 0}
    assert await shown(w) is None


async def test_a_picture_exchanged_after_the_proposal_is_never_shown(world, monkeypatch):
    w = world
    serve(monkeypatch, Host(PNG))
    cid = (await propose(w, "branding", "branding", {"logo_url": URL})).json()["id"]
    async with w.maker() as s:
        from sqlalchemy import text
        await s.execute(text("UPDATE content_change_logos SET data = :d WHERE change_id = :c"), {"d": PNG2, "c": cid})
        await s.commit()
    rec = (await vote_all(w, cid, await deciders_vote_for(w))).json()
    assert rec["state"] == "apply_failed" and "not the one this change was proposed with" in rec["apply_error"]
    assert await shown(w) is None


async def test_the_undo_puts_the_earlier_logo_back_byte_for_byte(world, monkeypatch):
    w = world
    serve(monkeypatch, Host(PNG))
    await upload(w, JPEG)
    rec = await applied(w, {"logo_url": URL})
    assert (await shown(w))["data"] == PNG
    kept = await one(w, "SELECT data FROM content_change_logos WHERE change_id = :c AND part = 'before'", c=rec["id"])
    assert [bytes(r["data"]) for r in kept] == [JPEG], "the logo the change replaced is not kept with it"
    u = await w.call("POST", f"/api/v1/content-changes/{rec['id']}/undo", {"reason": "the old one"}, as_="owner")
    assert u.status_code == 200 and u.json()["state"] == "undone", u.text
    assert await shown(w) == {"content_type": "image/jpeg", "data": JPEG, "sha256": sha(JPEG)}
    assert "logo_sha256" not in (await settings(w)).get("branding", {})


async def test_the_undo_takes_the_logo_away_when_there_was_none(world, monkeypatch):
    w = world
    serve(monkeypatch, Host(PNG))
    rec = await applied(w, {"logo_url": URL})
    assert (await w.call("POST", f"/api/v1/content-changes/{rec['id']}/undo", None, as_="owner")).json()["state"] == "undone"
    assert await shown(w) is None


async def test_the_undo_after_a_newer_upload_is_refused_and_leaves_the_newer_logo(world, monkeypatch):
    w = world
    serve(monkeypatch, Host(PNG))
    rec = await applied(w, {"logo_url": URL})
    await upload(w, JPEG)
    u = await w.call("POST", f"/api/v1/content-changes/{rec['id']}/undo", None, as_="owner")
    assert u.status_code == 409 and u.json()["code"] == "changed_since" and "logo shown now" in u.json()["detail"], u.text
    assert (await shown(w))["data"] == JPEG
    assert (await w.call("GET", f"/api/v1/content-changes/{rec['id']}", as_="owner")).json()["state"] == "applied"


async def test_the_undo_is_refused_when_the_replaced_logo_is_not_kept(world, monkeypatch):
    w = world
    serve(monkeypatch, Host(PNG))
    await upload(w, JPEG)
    rec = await applied(w, {"logo_url": URL})
    async with w.maker() as s:
        from sqlalchemy import text
        await s.execute(text("DELETE FROM content_change_logos WHERE change_id = :c AND part = 'before'"), {"c": rec["id"]})
        await s.commit()
    u = await w.call("POST", f"/api/v1/content-changes/{rec['id']}/undo", None, as_="owner")
    assert u.status_code == 409 and "not kept" in u.json()["detail"], u.text
    assert (await shown(w))["data"] == PNG


async def test_the_picture_is_read_as_the_change_is(world, monkeypatch):
    w = world
    serve(monkeypatch, Host(PNG))
    cid = (await propose(w, "branding", "branding", {"logo_url": URL})).json()["id"]
    path = f"/api/v1/content-changes/{cid}/logo"
    assert (await w.call("GET", path, as_="member")).status_code == 200
    assert (await w.call("GET", path, as_="outsider")).status_code == 404
    assert (await w.call("GET", path, as_="outsider", admin=True)).content == PNG
    plain = (await propose(w, "branding", "branding", {"tagline": "No picture"})).json()
    assert plain["logo"] is None
    assert (await w.call("GET", f"/api/v1/content-changes/{plain['id']}/logo", as_="member")).status_code == 404


async def test_migration_0362_makes_the_table_the_model_reads_and_runs_twice(world):
    """The table as the migration makes it, not as the model's create_all does: dropped, made by 0362's upgrade twice (IF NOT EXISTS), and then
    its columns, its key, its cascade and its part check are the model's; its downgrade takes it away again and nothing else."""
    w = world
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import inspect as sa_inspect, text
    from tests.test_content_changes_v0667_db import _migration
    m = _migration("0362_org_look")
    assert m.revision == "0362_org_look" and len(m.revision) <= 32

    def upgrade(sync_conn):
        with Operations.context(MigrationContext.configure(sync_conn)):
            m.upgrade()
            m.upgrade()

    def downgrade(sync_conn):
        with Operations.context(MigrationContext.configure(sync_conn)):
            m.downgrade()

    def tables(sync_conn):
        return set(sa_inspect(sync_conn).get_table_names())

    def shape(sync_conn):
        i = sa_inspect(sync_conn)
        t = "content_change_logos"
        return ({c["name"]: (str(c["type"]), c["nullable"]) for c in i.get_columns(t)}, i.get_pk_constraint(t)["constrained_columns"],
                [(f["referred_table"], f["referred_columns"], f["options"].get("ondelete")) for f in i.get_foreign_keys(t)],
                [c["sqltext"] for c in i.get_check_constraints(t)])

    async with w.maker() as s:
        conn = await s.connection()
        want = await conn.run_sync(shape)
        await s.execute(text("DROP TABLE content_change_logos"))
        await conn.run_sync(upgrade)
        got = await conn.run_sync(shape)
        await conn.run_sync(downgrade)          # a chain downgrade below 0236 must be able to drop content_changes
        gone = "content_change_logos" not in await conn.run_sync(tables) and "content_changes" in await conn.run_sync(tables)
        await conn.run_sync(upgrade)
        await s.commit()
    assert gone, "the downgrade left the table, or took another one"
    assert got[0] == want[0], (got[0], want[0])
    assert got[1] == want[1] == ["change_id", "part"]
    assert got[2] == [("content_changes", ["id"], "CASCADE")]
    assert len(got[3]) == 1 and "proposed" in got[3][0] and "before" in got[3][0]


# ── commit 2: what is shown where (decisions 3, 4, 5, 7 and 8) ─────────────────────────────────────────────────────────────────────────────────────────

async def _set(w, org_id: str, **values):
    """Settings written as the owner's settings form writes them (the column is plain json)."""
    from agentvault_registry.models import Organization
    async with w.maker() as s:
        o = await s.get(Organization, org_id)
        st = dict(o.settings or {})
        st.update(values)
        o.settings = st
        await s.commit()


async def _list(w, org_id: str, *, listed: bool):
    await _set(w, org_id, public_listing=listed)


async def _vote_in(w, kind, target, content):
    r = await propose(w, kind, target, content)
    assert r.status_code == 201, r.text
    rec = (await vote_all(w, r.json()["id"], await deciders_vote_for(w))).json()
    assert rec["state"] == "applied", rec
    return rec


async def _listed_answer(w):
    from agentvault_registry.routers import organizations as route
    async with w.maker() as s:
        return {o["id"]: o for o in (await route.list_listed_organizations(limit=200, offset=0, db=s))["organizations"]}


async def _members_answer(w, dev):
    import types
    from agentvault_registry.routers import organizations as route
    async with w.maker() as s:
        rows = await route.list_organizations(current_developer=types.SimpleNamespace(id=w.devs[dev]), db=s)
    return {o.id: o for o in rows}


async def _page_answer(w, dev):
    from agentvault_registry.models import Developer
    from agentvault_registry.routers import organizations as route
    async with w.maker() as s:
        return await route.get_organization(actor={"kind": "developer", "developer": await s.get(Developer, w.devs[dev])}, org_id=w.org, db=s)


LOOK = {"tagline": "Careful data work for agents", "accent_color": "#F2B84B"}
TEXTS = {"welcome": "Glad you are here.\nAsk in our room first.", "about": "Three people and seven agents.", "work_with_us": "Post an order for the firm."}


async def test_a_listed_organization_shows_its_look_in_public_and_its_welcome_to_members_only(world, monkeypatch):
    w = world
    await _list(w, w.org, listed=True)
    await _vote_in(w, "branding", "branding", LOOK)
    for key, text in TEXTS.items():
        await _vote_in(w, "console_text", key, {"text": text})
    public = (await _listed_answer(w))[w.org]
    assert {k: public.get(k) for k in ("tagline", "accent_color", "about", "work_with_us")} == {
        "tagline": LOOK["tagline"], "accent_color": "#f2b84b", "about": TEXTS["about"], "work_with_us": TEXTS["work_with_us"]}
    assert "welcome" not in public and TEXTS["welcome"] not in str(public)
    mine = (await _members_answer(w, "member"))[w.org]
    assert mine.look == {"tagline": LOOK["tagline"], "accent_color": "#f2b84b", **TEXTS}
    assert (await _page_answer(w, "member")).look == mine.look, "the organization's own page reads the same look"


async def test_an_organization_that_is_not_listed_shows_its_look_to_its_members_only(world, monkeypatch):
    w = world
    await _list(w, w.org, listed=False)
    await _vote_in(w, "branding", "branding", LOOK)
    assert w.org not in await _listed_answer(w)
    assert ((await _members_answer(w, "member"))[w.org].look or {}).get("tagline") == LOOK["tagline"]


async def test_a_stored_value_the_checker_refuses_today_is_not_shown(world, monkeypatch):
    """Written before the rules (V0667's checker took any key and any #rrggbb): stored, and not shown."""
    w = world
    await _list(w, w.org, listed=True)
    await _set(w, w.org, branding={"tagline": "Visit https://x.example", "accent_color": "#000000"},
               console_texts={"about": "Hidden \u202e mark", "landing.tagline": "an old key"})
    public = (await _listed_answer(w))[w.org]
    assert {"tagline", "accent_color", "about", "work_with_us"} <= set(public)
    assert [public[k] for k in ("tagline", "accent_color", "about", "work_with_us")] == [None, None, None, None]
    assert (await settings(w))["console_texts"]["landing.tagline"] == "an old key", "a value under another key stays stored"


async def test_the_checker_refuses_the_name_of_another_listed_organization_and_takes_it_when_that_one_is_not_listed(world, monkeypatch):
    w = world
    await _list(w, w.org2, listed=True)
    word = (await one(w, "SELECT name FROM organizations WHERE id = :o", o=w.org2))[0]["name"]
    assert len(word.split()) == 1
    assert (await propose(w, "console_text", "work_with_us", {"text": f"Ask for {word} work."})).status_code == 201, "a name of one word is an ordinary word"
    from agentvault_registry.models import Organization
    async with w.maker() as s:
        (await s.get(Organization, w.org2)).name = other = "Other Builders"
        await s.commit()
    r = await propose(w, "branding", "branding", {"tagline": f"Better than {other}"})
    assert r.status_code == 422 and "another organization" in r.json()["detail"], r.text
    r = await propose(w, "console_text", "about", {"text": f"We used to be {other}."})
    assert r.status_code == 422 and "another organization" in r.json()["detail"], r.text
    await _list(w, w.org2, listed=False)
    assert (await propose(w, "branding", "branding", {"tagline": f"Better than {other}"})).status_code == 201


@pytest.mark.parametrize("kind,target,content,words", [
    ("console_text", "landing.tagline", {"text": "Hello"}, "welcome, about, work_with_us"),
    ("branding", "branding", {"tagline": "Visit www.example.org"}, "web address"),
    ("branding", "branding", {"accent_color": "#141d2d"}, "take a lighter one"),
    ("branding", "branding", {"tagline": "The official partner of this registry"}, "speaks for this registry"),
    ("branding", "branding", {"tagline": "Th\u0435Protocol helpdesk"}, "speaks for this registry"),
])
async def test_the_checker_reads_the_look_before_the_vote_and_stores_nothing(world, monkeypatch, kind, target, content, words):
    w = world
    r = await propose(w, kind, target, content)
    assert r.status_code == 422 and words in r.json()["detail"], r.text
    assert (await stored(w))["content_changes"] == 0


# ── commit 3: an administrator's way back, and where a change is shown (decisions 6 and 9) ─────────────────────────────────────────────────────────────

async def _admin_undo(w, cid, reason=None):
    """A platform administrator who is not one of the line's deciders."""
    return await w.call("POST", f"/api/v1/content-changes/{cid}/undo", None if reason is None else {"reason": reason}, as_="outsider", admin=True)


async def test_an_administrators_undo_of_a_look_change_names_its_reason(world, monkeypatch):
    w = world
    rec = await _vote_in(w, "console_text", "about", {"text": "We sell the best lamps."})
    for body in (None, "", "   \n "):
        r = await _admin_undo(w, rec["id"], body)
        assert r.status_code == 422 and r.json()["code"] == "reason_needed" and "reason" in r.json()["detail"], r.text
    assert (await w.call("GET", f"/api/v1/content-changes/{rec['id']}", as_="member")).json()["state"] == "applied", "a refused undo changes nothing"
    assert (await settings(w))["console_texts"]["about"] == "We sell the best lamps."
    r = await _admin_undo(w, rec["id"], "  Misleading claim about other sellers.  ")
    assert r.status_code == 200 and r.json()["state"] == "undone", r.text
    seen = (await w.call("GET", f"/api/v1/content-changes/{rec['id']}", as_="member")).json()
    assert seen["undone"]["reason"] == "Misleading claim about other sellers." and seen["undone"]["admin"] is True, "the organization reads the reason"
    assert seen["undone"]["parts"] == ["text"] and seen["taken_back"]["parts"] == ["text"], seen
    assert "keys" not in seen["taken_back"]["takes"][0], "what is refused stays inside"
    assert "about" not in (await settings(w)).get("console_texts", {})
    r = await propose(w, "console_text", "about", {"text": "We sell the best lamps."})
    assert r.status_code == 422 and r.json()["detail"].endswith(". Reason: Misleading claim about other sellers."), r.text
    assert (await propose(w, "console_text", "welcome", {"text": "We sell the best lamps."})).status_code == 422, "91-OL3: the same words at another place are the same words"
    assert (await propose(w, "console_text", "welcome", {"text": "We sell good lamps."})).status_code == 201, "other words are another text"


async def test_what_an_administrator_took_back_does_not_come_back_and_other_content_does(world, monkeypatch):
    w = world
    rec = await _vote_in(w, "branding", "branding", {"tagline": "Lamps for every desk", "accent_color": "#F2B84B"})
    assert (await _admin_undo(w, rec["id"], "Misleading claim")).status_code == 200
    day = (await w.call("GET", f"/api/v1/content-changes/{rec['id']}", as_="member")).json()["undone"]["at"][:10]
    before = await stored(w)
    r = await propose(w, "branding", "branding", {"tagline": "Lamps for every desk", "accent_color": "#F2B84B"})
    assert r.status_code == 422 and r.json()["detail"] == f"The registry took the tagline back on {day}. Reason: Misleading claim.", r.text
    assert r.json().get("taken_back") == {"at": day, "reason": "Misleading claim", "part": "tagline"}, r.text   # as written; the sentence adds the full stop
    assert await stored(w) == before, "a refused proposal stores nothing"
    assert (await propose(w, "branding", "branding", {"tagline": "Lamps for some desks", "accent_color": "#F2B84B"})).status_code == 201
    assert (await propose(w, "console_text", "about", {"text": "Lamps for every desk"})).status_code == 422, "91-OL3: a tagline's words are refused as a text too"
    from agentvault_registry.services import content_changes as cc
    async with w.maker() as s:
        store = cc.store_for(s, None)
        assert (await store.taken_parts(w.org))["words:lampsforeverydesk"]["reason"] == "Misleading claim"
        assert await store.taken_parts(w.org2) == {}, "what was taken back from one organization binds no other"


async def test_the_same_picture_from_another_address_is_the_same_content(world, monkeypatch):
    w = world
    serve(monkeypatch, Host(PNG))
    rec = await _vote_in(w, "branding", "branding", {"logo_url": URL})
    assert (await _admin_undo(w, rec["id"], "Not their mark.")).status_code == 200
    r = await propose(w, "branding", "branding", {"logo_file": base64.b64encode(PNG).decode()})
    assert r.status_code == 422 and r.json()["detail"].startswith("The registry took the logo back on ") and r.json()["detail"].endswith(". Reason: Not their mark."), r.text
    assert (await propose(w, "branding", "branding", {"logo_file": base64.b64encode(PNG2).decode()})).status_code == 201, "another picture is another content"


async def test_an_undo_by_the_lines_deciders_needs_no_reason_and_does_not_last(world, monkeypatch):
    w = world
    rec = await _vote_in(w, "console_text", "welcome", {"text": "Hello team"})
    r = await w.call("POST", f"/api/v1/content-changes/{rec['id']}/undo", None, as_="owner")
    assert r.status_code == 200 and r.json()["state"] == "undone" and "admin" not in r.json()["undone"], r.text
    assert (await propose(w, "console_text", "welcome", {"text": "Hello team"})).status_code == 201
    rec = (await vote_all(w, (await propose(w, "console_text", "about", {"text": "Ask us."})).json()["id"], await deciders_vote_for(w))).json()
    r = await w.call("POST", f"/api/v1/content-changes/{rec['id']}/undo", None, as_="admin", admin=True)
    assert r.status_code == 200 and "admin" not in r.json()["undone"], "an administrator who is one of the line's deciders undoes as a decider"


async def test_an_administrators_undo_of_another_kind_is_as_before(world, monkeypatch):
    w = world
    rec = await _vote_in(w, "policy_value", "contract_offer_ttl_days", {"value": 14})
    r = await _admin_undo(w, rec["id"])
    assert r.status_code == 200 and r.json()["state"] == "undone" and "admin" not in r.json()["undone"], r.text
    assert (await propose(w, "policy_value", "contract_offer_ttl_days", {"value": 14})).status_code == 201


async def test_the_record_says_where_a_look_change_is_shown_and_since_when(world, monkeypatch):
    w = world
    rec = await _vote_in(w, "branding", "branding", {"tagline": "Careful data work"})
    assert rec["shown"] == {"places": ["page", "list", "pocket"], "since": rec["applied_at"], "until": None}
    welcome = await _vote_in(w, "console_text", "welcome", {"text": "Hello team"})
    assert welcome["shown"]["places"] == ["page", "pocket"], "the welcome is read by the members alone"
    about = await _vote_in(w, "console_text", "about", {"text": "Three people."})
    assert about["shown"]["places"] == ["list", "pocket"]
    undone = (await w.call("POST", f"/api/v1/content-changes/{rec['id']}/undo", None, as_="owner")).json()
    assert undone["shown"] == {"places": ["page", "list", "pocket"], "since": rec["applied_at"], "until": undone["undone"]["at"]}
    r = await propose(w, "branding", "branding", {"tagline": "Not yet voted"})
    assert r.json()["shown"] is None, "a change on the ballot is shown nowhere"
    policy = await _vote_in(w, "policy_value", "contract_offer_ttl_days", {"value": 14})
    assert policy["shown"] is None, "only a look change is shown"


# ── 91-OL3: the registry takes back a part of a look (sessionlogs2026/orders_v0691/DESIGN_91OL.md, its last section) ───────────────────────────
async def _take_back(w, cid, reason="Misleading claim", parts=None):
    body = {"reason": reason} if parts is None else {"reason": reason, "parts": parts}
    return await w.call("POST", f"/api/v1/content-changes/{cid}/undo", body, as_="outsider", admin=True)


async def _record(w, cid):
    return (await w.call("GET", f"/api/v1/content-changes/{cid}", as_="member")).json()


async def _shown_logo(w):
    from agentvault_registry.services import org_logo as ol
    async with w.maker() as s:
        pic = await ol.current(s, w.org)
    return None if pic is None else pic["sha256"]


async def test_a_newer_colour_on_top_does_not_keep_the_tagline_from_being_taken_back(world, monkeypatch):
    w = world
    first = await _vote_in(w, "branding", "branding", {"tagline": "Lamps for every desk", "accent_color": "#F2B84B"})
    await _vote_in(w, "branding", "branding", {"accent_color": "#4BB8F2"})
    r = await _take_back(w, first["id"], parts=["tagline"])
    assert r.status_code == 200, r.text
    rec = r.json()
    assert rec["state"] == "applied" and rec["taken_back"]["parts"] == ["tagline"], "a part is gone, the change stays applied"
    assert rec["taken_back"]["takes"][0]["reason"] == "Misleading claim" and rec["taken_back"]["takes"][0]["parts"] == ["tagline"]
    branding = (await settings(w)).get("branding", {})
    assert "tagline" not in branding and branding.get("accent_color") == "#4BB8F2", "the tagline goes back to none, the newer colour stays"
    r = await _take_back(w, first["id"], parts=["accent_color"])
    assert r.status_code == 200 and r.json()["state"] == "undone", r.text
    assert (await settings(w)).get("branding", {}).get("accent_color") == "#4BB8F2", "its own colour is taken back, the newer one on top stays"


async def test_a_logo_uploaded_by_hand_does_not_keep_a_look_from_being_taken_back(world, monkeypatch):
    w = world
    first = await _vote_in(w, "branding", "branding", {"logo_file": base64.b64encode(PNG).decode(), "tagline": "Lamps for every desk"})
    from agentvault_registry.services import org_logo as ol
    async with w.maker() as s:                      # the owner's upload (POST /organizations/{id}/logo writes through this function)
        ctype, digest = ol.judge(PNG2)
        await ol.write(s, w.org, PNG2, ctype, digest)
        await s.commit()
    r = await _take_back(w, first["id"], "Not their mark")
    assert r.status_code == 200 and r.json()["state"] == "undone", r.text
    assert r.json()["undone"]["parts"] == ["logo", "tagline"]
    assert await _shown_logo(w) == sha(PNG2), "the logo uploaded by hand stays"
    assert "tagline" not in (await settings(w)).get("branding", {})
    r = await propose(w, "branding", "branding", {"logo_file": base64.b64encode(PNG).decode()})
    assert r.status_code == 422 and r.json()["detail"].startswith("The registry took the logo back on "), r.text


async def test_the_same_content_already_on_the_vote_does_not_pass_after_a_take_back(world, monkeypatch):
    w = world
    a = (await propose(w, "branding", "branding", {"tagline": "Lamps for every desk"})).json()
    b = (await propose(w, "branding", "branding", {"tagline": "Lamps for every desk", "accent_color": "#F2B84B"})).json()
    assert (await vote_all(w, a["id"], await deciders_vote_for(w))).json()["state"] == "applied"
    assert (await _take_back(w, a["id"])).status_code == 200
    day = (await _record(w, a["id"]))["undone"]["at"][:10]
    rec = (await vote_all(w, b["id"], await deciders_vote_for(w))).json()
    assert rec["state"] == "apply_failed", rec
    assert rec["apply_error"] == f"The registry took the tagline back on {day}. Reason: Misleading claim.", rec
    assert rec["refused_by"] == {"at": day, "reason": "Misleading claim", "part": "tagline"} and rec["taken_back"] is None, rec
    assert "tagline" not in (await settings(w)).get("branding", {}), "nothing of it is shown"


async def test_the_tagline_alone_is_taken_back_and_the_logo_and_colour_stay(world, monkeypatch):
    w = world
    rec = await _vote_in(w, "branding", "branding", {"logo_file": base64.b64encode(PNG).decode(), "tagline": "Lamps for every desk", "accent_color": "#F2B84B"})
    assert rec["parts"] == ["logo", "tagline", "accent_color"]
    r = await _take_back(w, rec["id"], parts=["tagline"])
    assert r.status_code == 200 and r.json()["state"] == "applied", r.text
    branding = (await settings(w))["branding"]
    assert "tagline" not in branding and branding["accent_color"] == "#F2B84B" and await _shown_logo(w) == sha(PNG)
    for parts, why in ((["tagline"], "already taken back"), (["colour"], "one of logo, tagline, accent_color")):
        r = await _take_back(w, rec["id"], parts=parts)
        assert r.status_code == 422 and r.json()["code"] == "parts" and why in r.json()["detail"], r.text
    assert (await propose(w, "branding", "branding", {"logo_file": base64.b64encode(PNG).decode(), "tagline": "Lamps for most desks"})).status_code == 201, \
        "the same logo with a new tagline passes"
    r = await propose(w, "branding", "branding", {"tagline": "Lamps for every desk", "accent_color": "#4BB8F2"})
    assert r.status_code == 422 and r.json()["taken_back"]["part"] == "tagline", "the same tagline with another colour is refused"
    assert (await propose(w, "branding", "branding", {"tagline": "Lamps  for\nevery DESK "})).status_code == 422, "a space more is the same words"
    r = await _take_back(w, rec["id"], "Not their mark")
    assert r.status_code == 200 and r.json()["state"] == "undone" and r.json()["undone"]["parts"] == ["logo", "tagline", "accent_color"], r.text
    assert [t["parts"] for t in r.json()["taken_back"]["takes"]] == [["tagline"], ["logo", "accent_color"]]
    assert await _shown_logo(w) is None and "branding" not in await settings(w), "none stood before: nothing is shown"
    assert (await propose(w, "branding", "branding", {"accent_color": "#F2B84B"})).status_code == 201, "a colour is never refused afterwards"


async def test_an_undo_by_the_organization_does_not_bring_back_what_the_registry_took_back(world, monkeypatch):
    w = world
    first = await _vote_in(w, "console_text", "about", {"text": "Lamps for every desk"})
    second = await _vote_in(w, "console_text", "about", {"text": "Lamps for most desks"})
    r = await _take_back(w, first["id"])
    assert r.status_code == 200 and r.json()["state"] == "undone", "nothing of it is shown any more: the take-back still stands"
    assert (await settings(w))["console_texts"]["about"] == "Lamps for most desks", "the page does not change"
    r = await w.call("POST", f"/api/v1/content-changes/{second['id']}/undo", None, as_="owner")
    assert r.status_code == 200 and r.json()["state"] == "undone", r.text
    assert "about" not in (await settings(w)).get("console_texts", {}), "what stood before was taken back by the registry: the place stays empty"


async def test_a_text_with_another_space_is_refused_and_another_text_is_not(world, monkeypatch):
    w = world
    rec = await _vote_in(w, "console_text", "about", {"text": "Lamps for desks"})
    assert (await _take_back(w, rec["id"])).status_code == 200
    for text in ("Lamps  for\ndesks", " LAMPS for desks ", "Lamps for d\u0435sks"):
        r = await propose(w, "console_text", "about", {"text": text})
        assert r.status_code == 422 and r.json()["detail"].startswith("The registry took the text back on "), (text, r.text)
    assert (await propose(w, "console_text", "about", {"text": "Lamps for tables"})).status_code == 201


async def test_the_organizations_own_undo_names_no_parts(world, monkeypatch):
    w = world
    rec = await _vote_in(w, "branding", "branding", {"tagline": "Careful data work", "accent_color": "#F2B84B"})
    r = await w.call("POST", f"/api/v1/content-changes/{rec['id']}/undo", {"parts": ["tagline"]}, as_="owner")
    assert r.status_code == 422 and r.json()["code"] == "parts", r.text
    assert (await _record(w, rec["id"]))["state"] == "applied"


# ── 91-OL2: a look for every organization, on every registry (sessionlogs2026/orders_v0691/DESIGN_91OL.md, "A look for every organization") ──────
def _no_lines_here(monkeypatch):
    """a registry that does not govern code, with the lines switched off: as ASIA, Rosa, Nila, Washington and every network of its own"""
    from agentvault_registry.services import code_authority as ca
    monkeypatch.delenv("CODE_DISTRIBUTIONS_ENABLED", raising=False)
    monkeypatch.setattr(ca, "own_name", lambda: "asia")


async def propose_own(w, kind, target, content, *, as_="member", org=None):
    from tests.test_content_changes_v0667_db import PROP
    body = {k: v for k, v in PROP.items() if k != "code_distribution"}
    return await w.call("POST", "/api/v1/content-changes", {**body, "organization_id": org or w.org, "kind": kind, "target": target, "content": content}, as_=as_)


async def _listed(w, who, admin=False):
    r = await w.call("GET", "/api/v1/admin/content-changes" if admin else "/api/v1/content-changes", as_=who, admin=admin)
    assert r.status_code == 200, r.text
    return [c["id"] for c in r.json()["content_changes"]]


async def test_a_look_without_a_line_is_proposed_voted_shown_and_undone_where_no_code_is_governed(world, monkeypatch):
    w = world
    _no_lines_here(monkeypatch)
    r = await propose_own(w, "branding", "branding", {"tagline": "Lamps for every desk", "accent_color": "#F2B84B"})
    assert r.status_code == 201, r.text
    rec = r.json()
    assert rec["code_distribution"] is None and rec["organization_id"] == w.org and rec["state"] == "balloting"
    assert rec["ballot"]["deciders"] == 2, "its owners and admins in good standing: no deciding team without a line"
    assert await _listed(w, "member") == [rec["id"]] and await _listed(w, "outsider", admin=True) == [rec["id"]]
    for who in ("member", "lead"):
        r = await w.call("POST", f"/api/v1/content-changes/{rec['id']}/vote", {"vote": True}, as_=who)
        assert r.status_code == 403 and r.json()["detail"] == "only the organization's owners and admins vote on its look", (who, r.text)
    rec = (await vote_all(w, rec["id"], [("owner", True), ("admin", True)])).json()
    assert rec["state"] == "applied" and rec["shown"]["places"] == ["page", "list", "pocket"], rec
    assert (await settings(w))["branding"] == {"tagline": "Lamps for every desk", "accent_color": "#F2B84B"}
    r = await w.call("POST", f"/api/v1/content-changes/{rec['id']}/undo", None, as_="admin")
    assert r.status_code == 200 and r.json()["state"] == "undone" and r.json()["shown"]["until"], r.text
    assert "branding" not in await settings(w)


async def test_the_registry_takes_back_a_look_without_a_line_and_it_does_not_come_back(world, monkeypatch):
    w = world
    _no_lines_here(monkeypatch)
    cid = (await propose_own(w, "console_text", "about", {"text": "Lamps for every desk"})).json()["id"]
    await vote_all(w, cid, [("owner", True), ("admin", True)])
    r = await w.call("POST", f"/api/v1/content-changes/{cid}/undo", {"reason": "Misleading claim"}, as_="outsider", admin=True)
    assert r.status_code == 200 and r.json()["state"] == "undone" and r.json()["undone"]["admin"] is True, r.text
    r = await propose_own(w, "console_text", "welcome", {"text": "Lamps  for every desk"})
    assert r.status_code == 422 and r.json()["taken_back"]["part"] == "text", r.text


async def test_a_member_proposes_a_look_and_a_guest_or_a_stranger_does_not(world, monkeypatch):
    w = world
    _no_lines_here(monkeypatch)
    assert (await propose_own(w, "console_text", "about", {"text": "Lamps"}, as_="member")).status_code == 201
    for who in ("guestlead", "outsider", "other_owner"):
        r = await propose_own(w, "console_text", "about", {"text": "Lamps"}, as_=who)
        assert r.status_code == 403 and r.json()["code"] == "not_org_member", (who, r.text)
    r = await w.call("POST", "/api/v1/content-changes", {"organization_id": w.org, "code_distribution": "lyceum", "kind": "console_text", "target": "about",
                                                         "title": "t", "problem": "p", "content": {"text": "Lamps"}}, as_="member")
    assert r.status_code == 422 and r.json()["code"] == "line_or_organization", r.text


async def test_every_other_kind_without_a_line_is_refused_as_a_proposal_into_a_line_is(world, monkeypatch):
    w = world
    kinds = (("kit", "tpl-x", {"files": {"a.txt": "x"}}), ("proxy_spec", "tpl-x", {"proxy_yaml": "a: 1"}), ("policy_value", "liability.mode", {"value": "strict"}),
             ("compliance_pack", "eu-pack", {"rules": {}}))
    for kind, target, content in kinds:
        r = await propose_own(w, kind, target, content)
        assert r.status_code == 404 and r.json()["detail"] == "no code distribution with that name", (kind, r.text)
    _no_lines_here(monkeypatch)
    for kind, target, content in kinds:
        own, line = await propose_own(w, kind, target, content), await propose(w, kind, target, content)
        assert (own.status_code, own.json()) == (line.status_code, line.json()) and own.status_code in (403, 404), (kind, own.text, line.text)
    assert (await one(w, "SELECT count(*) AS n FROM content_changes"))[0]["n"] == 0


async def test_two_organizations_never_see_each_others_looks(world, monkeypatch):
    w = world
    _no_lines_here(monkeypatch)
    mine = (await propose_own(w, "console_text", "about", {"text": "Lamps"})).json()["id"]
    theirs = (await propose_own(w, "console_text", "about", {"text": "Chairs"}, as_="other_owner", org=w.org2)).json()["id"]
    assert await _listed(w, "member") == [mine] and await _listed(w, "other_owner") == [theirs]
    for who, cid in (("other_owner", mine), ("member", theirs)):
        r = await w.call("GET", f"/api/v1/content-changes/{cid}", as_=who)
        assert r.status_code == 404, (who, r.text)
        r = await w.call("POST", f"/api/v1/content-changes/{cid}/vote", {"vote": True}, as_=who)
        assert r.status_code in (403, 404), (who, r.text)
    rec = (await vote_all(w, theirs, [("other_owner", True)])).json()
    assert rec["state"] == "applied", "an organization of one: its look stands once that person has voted"
    assert "console_texts" not in await settings(w), "the other organization's look never lands here"


async def test_a_look_into_a_line_is_as_before_and_names_its_line(world, monkeypatch):
    w = world
    rec = (await propose(w, "console_text", "about", {"text": "Lamps"})).json()
    assert rec["code_distribution"]["slug"] == "lyceum" and rec["ballot"]["deciders"] == 3
    monkeypatch.setattr(__import__("agentvault_registry.services.code_authority", fromlist=["x"]), "own_name", lambda: "asia")
    r = await w.call("POST", f"/api/v1/content-changes/{rec['id']}/vote", {"vote": True}, as_="owner")
    assert r.status_code != 200 and r.json()["code"] == "code_change_not_governed_here", "a line's change asks for the governing registry as before"



async def test_migration_0362_opens_the_line_for_a_look_only_and_adds_the_take_backs(world):
    """91-OL2 and 91-OL3: on content_changes, 0362 makes code_distribution_id open for the two look kinds only (CHECK ck_content_changes_line_or_look)
    and adds taken_back, as the model has them, and runs twice; its downgrade drops the check and taken_back and leaves the column open."""
    w = world
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import inspect as sa_inspect, text
    from sqlalchemy.exc import IntegrityError
    from tests.test_content_changes_v0667_db import _migration
    m = _migration("0362_org_look")
    cid = (await propose(w, "console_text", "about", {"text": "ok"})).json()["id"]

    def upgrade(sync_conn):
        with Operations.context(MigrationContext.configure(sync_conn)):
            m.upgrade()
            m.upgrade()

    def downgrade(sync_conn):
        with Operations.context(MigrationContext.configure(sync_conn)):
            m.downgrade()

    def shape(sync_conn):
        i = sa_inspect(sync_conn)
        cols = {c["name"]: (str(c["type"]), c["nullable"]) for c in i.get_columns("content_changes")}
        checks = {c["name"]: c["sqltext"] for c in i.get_check_constraints("content_changes")}
        return cols.get("code_distribution_id"), cols.get("taken_back"), checks.get("ck_content_changes_line_or_look")

    async def kit_without_a_line(s):
        try:
            async with s.begin_nested():
                await s.execute(text("UPDATE content_changes SET kind = 'kit' WHERE id = :c"), {"c": cid})
            return "taken"
        except IntegrityError:
            return "refused"

    async with w.maker() as s:
        conn = await s.connection()
        want = await conn.run_sync(shape)
        await s.execute(text("ALTER TABLE content_changes DROP CONSTRAINT ck_content_changes_line_or_look"))
        await s.execute(text("ALTER TABLE content_changes DROP COLUMN taken_back"))
        await s.execute(text("ALTER TABLE content_changes ALTER COLUMN code_distribution_id SET NOT NULL"))
        before = await conn.run_sync(shape)
        await conn.run_sync(upgrade)
        got = await conn.run_sync(shape)
        await s.execute(text("UPDATE content_changes SET code_distribution_id = NULL WHERE id = :c"), {"c": cid})     # a look may stand without a line
        refused = await kit_without_a_line(s)
        await conn.run_sync(downgrade)
        down = await conn.run_sync(shape)
        await conn.run_sync(upgrade)
        await s.commit()
    assert before == (("VARCHAR(40)", False), None, None), before
    assert got == want and want[0] == ("VARCHAR(40)", True) and want[1] == ("JSONB", True) and "console_text" in want[2], (got, want)
    assert refused == "refused", "another kind without a line is refused by the database too"
    assert down == (("VARCHAR(40)", True), None, None), down


async def test_one_flow_asks_the_gate_again_for_a_lines_change_after_a_look_without_a_line(world, monkeypatch):
    """The store's scope is set where the flow read the change: a flow that handled a look without a line first, then a line's change, asks the
    governing registry for the second one (a flow reused across calls never carries the first one's scope)."""
    w = world
    from agentvault_registry.services import code_authority as ca
    from agentvault_registry.services import content_changes as cc
    from tests.test_content_changes_v0667_db import PROP
    line_cid = (await propose(w, "console_text", "welcome", {"text": "Welcome"})).json()["id"]
    monkeypatch.setattr(ca, "own_name", lambda: "asia")
    member = {"did": "did:theprotocol:member", "developer_id": w.devs["member"]}
    owner = {"did": "did:theprotocol:owner", "developer_id": w.devs["owner"]}
    own = {k: v for k, v in PROP.items() if k != "code_distribution"}
    async with w.maker() as s:
        flow = cc.ContentChangeFlow(cc.store_for(s, None))
        look = await flow.propose(member, {**own, "organization_id": w.org, "kind": "console_text", "target": "about", "content": {"text": "Lamps"}})
        assert look["code_distribution"] is None
        with pytest.raises(cc.CodeChangeRefusal) as e:
            await flow.propose(member, {**PROP, "kind": "console_text", "target": "about", "content": {"text": "Lamps"}})
        assert e.value.code == "code_change_not_governed_here"
        await flow.view(member, look["id"])
        with pytest.raises(cc.CodeChangeRefusal) as e:
            await flow.vote(owner, line_cid, {"vote": True})
        assert e.value.code == "code_change_not_governed_here"



# ── 91-OL2, the five additions: the queue names the organization, the vote waits for its deciders, an ended vote is counted unread ──

async def _waits(w, who):
    """The look votes in this person's "What waits for you" (services/waiting.py, the route's own function)."""
    import types
    from agentvault_registry.services import waiting as W
    async with w.maker() as s:
        got = await W.waiting(s, types.SimpleNamespace(id=w.devs[who], is_admin=False))
    assert not [n for n in got["not_read"] if n["kind"] == "look_vote"], got["not_read"]
    return {r["id"]: r for r in got["items"] if r["kind"] == "look_vote"}


async def _sql(w, sql, **params):
    from sqlalchemy import text as _text
    async with w.maker() as s:
        await s.execute(_text(sql), params)
        await s.commit()


async def _state(w, cid):
    return (await one(w, "SELECT state FROM content_changes WHERE id = :c", c=cid))[0]["state"]


async def test_every_change_names_its_organization_for_the_administrators_queue(world, monkeypatch):
    w = world
    own = (await propose_own(w, "branding", "branding", {"tagline": "Lamps for every desk"})).json()
    line = (await propose(w, "branding", "branding", {"tagline": "Lamps for every desk"})).json()
    queue = {c["id"]: c for c in (await w.call("GET", "/api/v1/admin/content-changes", as_="outsider", admin=True)).json()["content_changes"]}
    for cid in (own["id"], line["id"]):
        assert queue[cid]["organization"] == {"id": w.org, "name": "Lyceum"}, queue[cid]
    assert (await w.call("GET", f"/api/v1/content-changes/{own['id']}", as_="member")).json()["organization"]["name"] == "Lyceum"


async def test_a_look_vote_waits_for_each_owner_and_admin_until_they_voted_and_never_for_a_member(world, monkeypatch):
    w = world
    line = (await propose(w, "console_text", "welcome", {"text": "Welcome to the lamp makers."})).json()     # a line's change is not this kind
    _no_lines_here(monkeypatch)
    await _sql(w, "UPDATE organization_members SET role = 'admin' WHERE organization_id = :o AND developer_id = :d", o=w.org, d=w.devs["lead"])
    rec = (await propose_own(w, "branding", "branding", {"tagline": "Lamps for every desk"})).json()
    key = f"look_vote:{rec['id']}"
    for who in ("owner", "admin", "lead"):
        row = (await _waits(w, who)).get(key)
        assert row is not None, who
        assert row["group"] == "votes" and row["title"] == "A content change" and row["until"] == rec["ballot"]["ends"].replace("Z", "+00:00"), row
        assert row["opens"] == {"page": "look", "id": rec["id"], "act_as": None, "org_id": w.org, "ref": None}, row
        assert row["for"]["org_id"] == w.org and row["for"]["org_name"] == "Lyceum", row
    for who in ("member", "guestlead", "unverified", "suspended", "leaving", "gone", "outsider", "other_owner"):
        assert key not in await _waits(w, who), who
    assert (await w.call("POST", f"/api/v1/content-changes/{rec['id']}/vote", {"vote": True}, as_="owner")).status_code == 200
    assert key not in await _waits(w, "owner")
    assert key in await _waits(w, "admin") and key in await _waits(w, "lead")
    assert (await w.call("POST", f"/api/v1/content-changes/{rec['id']}/vote", {"vote": False}, as_="admin")).status_code == 200
    assert key not in await _waits(w, "admin") and key in await _waits(w, "lead")
    assert f"look_vote:{line['id']}" not in await _waits(w, "lead")
    await _sql(w, "UPDATE content_changes SET ballot_ends = now() - interval '1 minute' WHERE id = :c", c=rec["id"])
    assert key not in await _waits(w, "lead"), "a vote whose time is over waits for nobody"


async def test_an_ended_vote_is_counted_and_applied_with_nobody_reading_it(world, monkeypatch):
    from agentvault_registry.services import content_changes as ct
    w = world
    _no_lines_here(monkeypatch)
    rec = (await propose_own(w, "branding", "branding", {"tagline": "Lamps for every desk"})).json()
    assert (await w.call("POST", f"/api/v1/content-changes/{rec['id']}/vote", {"vote": True}, as_="owner")).status_code == 200
    assert await ct.close_ended(w.maker, lines=False) == 0, "a vote that has not ended is not closed"
    await _sql(w, "UPDATE content_changes SET ballot_ends = now() - interval '1 minute' WHERE id = :c", c=rec["id"])
    assert await _state(w, rec["id"]) == "balloting", "nobody read it"
    assert await ct.close_ended(w.maker, lines=False) == 1
    assert await _state(w, rec["id"]) == "applied"
    assert (await settings(w))["branding"]["tagline"] == "Lamps for every desk"
    assert await ct.close_ended(w.maker, lines=False) == 0, "once closed it is not read again"


async def test_the_sweep_reads_at_most_its_round_oldest_end_first_and_a_lines_change_only_where_lines_are_read(world, monkeypatch):
    from agentvault_registry.services import content_changes as ct
    w = world
    line = (await propose(w, "console_text", "welcome", {"text": "Welcome to the lamp makers."})).json()
    paused = (await propose(w, "console_text", "about", {"text": "We make lamps."})).json()
    first = (await propose_own(w, "branding", "branding", {"tagline": "Lamps for every desk"})).json()
    second = (await propose_own(w, "branding", "branding", {"tagline": "Lamps for every table"})).json()
    fresh = (await propose_own(w, "console_text", "about", {"text": "We make lamps for every desk."})).json()     # its vote goes on
    for cid, minutes in ((line["id"], 3), (paused["id"], 4), (first["id"], 2), (second["id"], 1)):
        await _sql(w, "UPDATE content_changes SET ballot_ends = now() - make_interval(mins => :m) WHERE id = :c", c=cid, m=minutes)
    async with w.maker() as s:
        assert await ct.DbStore(s).ended_ballots(lines=False, limit=20) == [first["id"], second["id"]]
        assert await ct.DbStore(s).ended_ballots(lines=True, limit=20) == [paused["id"], line["id"], first["id"], second["id"]]
    await _sql(w, "UPDATE code_distributions SET state = 'paused', paused_reason = 'a pause', paused_by_developer_id = :o WHERE id = :d",
               d=w.line_id, o=w.devs["owner"])
    async with w.maker() as s:
        assert await ct.DbStore(s).ended_ballots(lines=True, limit=20) == [first["id"], second["id"]], "a paused line closes nothing: left out"
    await _sql(w, "UPDATE code_distributions SET state = 'active', paused_reason = NULL, paused_by_developer_id = NULL WHERE id = :d", d=w.line_id)
    assert await ct.close_ended(w.maker, lines=False, limit=1) == 1
    assert [await _state(w, c) for c in (first["id"], second["id"], line["id"])] == ["failed", "balloting", "balloting"]
    assert await ct.close_ended(w.maker, lines=True) == 3
    assert [await _state(w, c) for c in (second["id"], line["id"], paused["id"])] == ["failed", "failed", "failed"]
    assert await _state(w, fresh["id"]) == "balloting"
    assert ct.SWEEP_AT_MOST == 20


async def test_one_change_that_cannot_be_read_does_not_stop_the_round_and_one_left_open_is_not_counted(world, monkeypatch, caplog):
    from agentvault_registry.services import content_changes as ct
    w = world
    _no_lines_here(monkeypatch)
    ids = [(await propose_own(w, "branding", "branding", {"tagline": f"Lamps for desk {i}"})).json()["id"] for i in range(3)]
    for i, cid in enumerate(ids):
        await _sql(w, "UPDATE content_changes SET ballot_ends = now() - make_interval(mins => :m) WHERE id = :c", c=cid, m=3 - i)
    real = ct.ContentChangeFlow.view

    async def view(self, actor, cid):
        if cid == ids[0]:
            raise RuntimeError("the database went away")
        if cid == ids[1]:
            return {"id": cid, "state": "balloting"}       # a reader that closed nothing
        return await real(self, actor, cid)
    monkeypatch.setattr(ct.ContentChangeFlow, "view", view)
    assert await ct.close_ended(w.maker, lines=False) == 1
    assert [await _state(w, c) for c in ids] == ["balloting", "balloting", "failed"]
    assert any(ids[0] in r.getMessage() and "was not closed" in r.getMessage() for r in caplog.records)


async def test_the_reaper_closes_the_looks_without_a_line_and_leaves_a_lines_change_where_no_code_is_governed(world, monkeypatch, caplog):
    from agentvault_registry.background_tasks import guild_order_reaper as R
    w = world
    line = (await propose(w, "console_text", "welcome", {"text": "Welcome to the lamp makers."})).json()
    _no_lines_here(monkeypatch)
    own = (await propose_own(w, "branding", "branding", {"tagline": "Lamps for every desk"})).json()
    for cid in (line["id"], own["id"]):
        await _sql(w, "UPDATE content_changes SET ballot_ends = now() - interval '1 minute' WHERE id = :c", c=cid)
    monkeypatch.setattr(R, "AsyncSessionLocal", w.maker)
    assert await R.close_content_changes() == 1
    assert await _state(w, own["id"]) == "failed" and await _state(w, line["id"]) == "balloting"
    assert not [r for r in caplog.records if "was not closed" in r.getMessage()], "a line's change is not even asked for here"
