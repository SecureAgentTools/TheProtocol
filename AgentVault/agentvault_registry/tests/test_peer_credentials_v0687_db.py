"""V0687 87-TG on a REAL PostgreSQL: what this registry sends to a registry of a partner network, and what stays at home.

  - a treaty names the routes a partner's registry serves. Every other call to it is refused here, before it leaves, and before anything is signed,
    recorded or set aside for it;
  - what this registry sends on its own (a notice about an agent or an operator, a ruling, a poll) goes to the registries of this network;
  - a call a partner's registry does serve carries this registry's client certificate and nothing else, and so does a call to an address no peer row
    names; a call to a registry of this network carries what it always carried.

`Wire` stands in for the HTTP clients and records every call as it would leave. Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import json
import logging
import os
import uuid
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from sqlalchemy import func, select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import database, models  # noqa: E402
from agentvault_registry.core import mtls_auth, peer_reader  # noqa: E402
from agentvault_registry.identity import svid_client  # noqa: E402
from agentvault_registry.routers import teg_integration as ti  # noqa: E402
from agentvault_registry.services import exchange_passport as xp  # noqa: E402
from tests._doubles import StrictEmitter  # noqa: E402

P = models.PeerRegistry
ELDER, SISTER, PARTNER = "elder-frame", "sister-frame", "partner-frame"
HOSTS = {ELDER: "elder.our.test", SISTER: "sister.our.test", PARTNER: "frame.partner.test"}
OURS = [HOSTS[ELDER], HOSTS[SISTER]]
THEIRS = f"https://{HOSTS[PARTNER]}:8443"

KEY = {"x-federation-license": "the-licence-key"}
PAIR = {"x-federation-secret": "the-internal-secret", "x-federation-spiffe-id": "spiffe://registry.our.test/service/registry"}
BOTH = {**KEY, **PAIR}      # every internal header there is: what a fake peer records of a call
# V0691 90-SM: the internal secret and its paired id go to no registry of the list, so a sister gets the licence where a caller asks for
# it and else the certificate alone


def _did(frame: str, name: str = "agent") -> str:
    return f"did:theprotocol:{HOSTS.get(frame, frame)}:{name}"


class Wire:
    """Every call this registry would make. `answer` is what any registry answers: a body with status 200, or (status, body)."""

    def __init__(self):
        self.calls, self.answer = [], {}

    def take(self, method, url, headers, body, cert):
        u = httpx.URL(str(url))
        low = {str(k).lower(): v for k, v in dict(headers or {}).items()}
        self.calls.append(SimpleNamespace(method=method, host=u.host, path=u.path, body=body, cert=cert, carried={k: low[k] for k in BOTH if k in low}))
        return self.answer if isinstance(self.answer, tuple) else (200, self.answer)

    def hosts(self):
        return sorted({c.host for c in self.calls})

    def fresh(self, answer=None):
        self.calls, self.answer = [], ({} if answer is None else answer)
        return self


def _httpx_client(wire):
    real = httpx.AsyncClient

    class Client(real):
        def __init__(self, *args, **kw):
            cert = kw.pop("cert", None)
            kw.pop("verify", None)

            def handler(request):
                status, body = wire.take(request.method, request.url, request.headers, request.content.decode() or None, cert)
                return httpx.Response(status, json=body)
            super().__init__(*args, transport=httpx.MockTransport(handler), **kw)
    return Client


class _Session:
    """aiohttp's client session: the two ways this registry uses one."""

    def __init__(self, wire, cert="svid"):
        self.wire, self.cert = wire, cert

    def _call(self, method, url, headers=None, json=None, **_):
        status, body = self.wire.take(method, url, headers, None if json is None else _dump(json), self.cert)

        class Answer:
            def __init__(self):
                self.status = status

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def json(self):
                return body

            async def text(self):
                return _dump(body)
        return Answer()

    def post(self, url, **kw):
        return self._call("POST", url, **kw)

    def get(self, url, **kw):
        return self._call("GET", url, **kw)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


def _dump(value) -> str:
    return json.dumps(value)


@pytest.fixture
async def net(monkeypatch):
    """A registry with two sister frames and one frame of a partner network, all ACTIVE; no act of the treaty is switched on."""
    monkeypatch.setenv("FEDERATION_LICENSE_KEY", KEY["x-federation-license"])
    monkeypatch.setenv("FEDERATION_INTERNAL_SECRET", PAIR["x-federation-secret"])
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", "registry.our.test")
    for name in ("TREATY_GUILD_MODE", "TREATY_CONTRACTS_MODE", "TREATY_A2A_MODE", "TREATY_AUDIT_GRANTS_MODE", "EXCHANGE_PASSPORT_URL_MAP"):
        monkeypatch.delenv(name, raising=False)
    wire = Wire()
    monkeypatch.setattr(httpx, "AsyncClient", _httpx_client(wire))
    monkeypatch.setattr(peer_reader, "client", lambda site, *, cls, mode, page=None, items=None, total_seconds=None, **kw: httpx.AsyncClient(**kw))
    monkeypatch.setattr(ti, "_teg_http_client", None)
    monkeypatch.setattr(svid_client, "get_client_cert_config", lambda *a, **k: {"cert": "svid", "verify": "bundle"})
    monkeypatch.setattr(svid_client, "get_spiffe_id", lambda: PAIR["x-federation-spiffe-id"])
    xp._JWKS_CACHE.clear()
    engine = create_async_engine(URL)
    async with engine.begin() as c:
        await c.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
        await c.run_sync(models.Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(database, "AsyncSessionLocal", mk)
    async with mk() as db:
        owner = models.Developer(name="owner", email="owner@example.org", hashed_password="x", is_verified=True)
        db.add(owner)
        await db.flush()
        for name, host in HOSTS.items():
            partner = name == PARTNER
            db.add(P(name=name, base_url=f"https://{host}:8443", admin_contact_email="ops@example.org", status="ACTIVE", discovery_auth_info={},
                     peer_type="partner" if partner else "frame", trust_domain=host, owner_developer_id=owner.id,
                     licence_state="partner" if partner else "licensed", partner_root="root.partner.test" if partner else None))
            await db.flush()                        # in this order: the elder frame's row is the first
        agent = models.Agent(did=_did("registry.our.test"), client_id="agent", hashed_client_secret="x", creator_developer_id=owner.id)
        db.add(agent)
        await db.commit()
        await mtls_auth.refresh_peer_trust_domains(force=True)
        yield SimpleNamespace(db=db, mk=mk, wire=wire, agent=agent, owner=owner)
    await engine.dispose()
    monkeypatch.setattr(mtls_auth, "_PEER_TRUST_READ_AT", 0.0)


async def _row(net, name):
    return (await net.db.execute(select(P).where(P.name == name))).scalar_one()


async def _beside_the_partner(net) -> str:
    """One more registry of this network, at the partner's host on another port."""
    net.db.add(P(name="beside-it", base_url=f"https://{HOSTS[PARTNER]}:9443", admin_contact_email="ops@example.org", status="ACTIVE", discovery_auth_info={},
                 peer_type="frame", trust_domain="beside.our.test", owner_developer_id=net.owner.id, licence_state="licensed"))
    await net.db.commit()
    return "beside-it"


async def _count(net, model) -> int:
    return (await net.db.execute(select(func.count()).select_from(model))).scalar_one()


def _refused(caught, what: str = "") -> None:
    """This registry's own refusal: 403, in words that name the other network's registry and say that nothing went out."""
    assert caught.value.status_code == 403
    sentence = str(caught.value.detail)
    assert sentence.startswith(f"{PARTNER} is a registry of another network, and the treaty with it does not carry {what}"), sentence
    assert sentence.endswith("Nothing was sent.")


# --- the Guild and a signed delegation -------------------------------------------------------------------------------------------------------


async def test_the_board_of_the_network_asks_the_registries_of_this_network(net, monkeypatch):
    from agentvault_registry.routers import guild
    monkeypatch.setattr(guild, "_require_enabled", lambda: None)
    guild._net_cache.update(at=None, data=None)
    net.wire.fresh({"orders": []})
    await guild.network_board(net.db)
    guild._net_cache.update(at=None, data=None)
    assert net.wire.hosts() == OURS
    assert all(c.carried == {} and c.cert == "svid" for c in net.wire.calls)


@pytest.mark.parametrize("named", [THEIRS, f"https://{HOSTS[PARTNER]}", PARTNER])
@pytest.mark.parametrize("action", ["bid", "submit"])
async def test_a_bid_or_a_delivery_for_a_partner_registry_stays_here(net, monkeypatch, named, action):
    from agentvault_registry.routers import guild
    monkeypatch.setattr(guild, "_require_enabled", lambda: None)
    net.wire.fresh({"stake_required": 5})
    body = guild.GuildCrossRegistryProxyIn(target_registry_url=named, order_id="gwo_" + "0" * 24, action=action, price=3, deliverable={"text": "done"})
    with pytest.raises(HTTPException) as caught:
        await guild.guild_cross_registry_proxy(body, net.agent, net.db)
    _refused(caught)
    assert net.wire.calls == [], "not even the order is read"


async def test_a_bid_for_a_sister_registry_goes_out_as_before(net, monkeypatch):
    from agentvault_registry.routers import guild
    monkeypatch.setattr(guild, "_require_enabled", lambda: None)
    net.wire.fresh({"stake_required": 0, "status": "bid_placed"})
    body = guild.GuildCrossRegistryProxyIn(target_registry_url=f"https://{HOSTS[SISTER]}", order_id="gwo_" + "0" * 24, action="bid", price=3)
    await guild.guild_cross_registry_proxy(body, net.agent, net.db)
    assert [(c.method, c.host) for c in net.wire.calls] == [("GET", HOSTS[SISTER]), ("POST", HOSTS[SISTER])]
    assert all(c.carried == {} and c.cert == "svid" for c in net.wire.calls)


async def test_a_target_is_the_row_it_names_and_at_a_shared_host_the_partners(net):
    from agentvault_registry.routers import guild
    name = await _beside_the_partner(net)
    for target in (name, f"https://{HOSTS[PARTNER]}:9443", f"spiffe://registry.our.test/operator/{name}"):
        assert (await guild._resolve_peer_url(net.db, target)).peer.name == name, target
    for target in (f"https://{HOSTS[PARTNER]}", f"https://{HOSTS[PARTNER]}:7443", PARTNER, THEIRS, f"spiffe://registry.our.test/operator/{PARTNER}"):
        with pytest.raises(HTTPException) as caught:
            await guild._resolve_peer_url(net.db, target)
        _refused(caught)
    with pytest.raises(HTTPException) as caught:
        await guild._resolve_peer_url(net.db, "spiffe://registry.our.test/operator/nobody")
    assert caught.value.status_code == 400


async def test_a_delegation_is_not_signed_for_an_agent_of_a_partner_registry(net, monkeypatch):
    from agentvault_registry.routers import agent_delegation_api as api
    from agentvault_registry.services import attestation_signer
    monkeypatch.setenv("AGENT_XREG_DELEGATION_ENABLED", "true")

    async def every(db, did):
        return set(api.ALL_PERMISSIONS)
    monkeypatch.setattr(api, "resolve_agent_permissions", every)
    signed, recorded = [], []
    monkeypatch.setattr(attestation_signer, "sign_bundle", lambda claim: signed.append(claim) or {"payload": claim})

    async def record(db, **kw):
        recorded.append((kw["action"], kw["outcome"]))
    monkeypatch.setattr(api, "log_ironkey_action", record)

    def ask(frame):
        return api.XRegDelegateIn(delegate_did=_did(frame), delegate_registry_url=f"https://{HOSTS[frame]}", permissions=[sorted(api.ALL_PERMISSIONS)[0]])
    await api.delegate_cross_registry(ask(SISTER), net.agent, net.db)
    assert len(signed) == 1 and recorded == [("xreg_delegation_issue", "success")]
    assert [(c.host, c.carried) for c in net.wire.calls] == [(HOSTS[SISTER], {})]
    net.wire.fresh()
    with pytest.raises(HTTPException) as caught:
        await api.delegate_cross_registry(ask(PARTNER), net.agent, net.db)
    _refused(caught)
    assert net.wire.calls == [] and len(signed) == 1 and len(recorded) == 1, "nothing was signed or recorded for it"


# --- the registries' shared channel (services/exchange_passport) ------------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/api/v1/federation/agora-order", "/api/v1/federation/agora-certificate", "/api/v1/federation/declared-links",
                                  "/api/v1/federation/audit-read"])
async def test_the_shared_channel_carries_to_a_partner_only_what_the_treaty_names(net, path):
    await xp.peer_request(net.db, SISTER, "POST", path, {"a": 1})
    assert [(c.host, c.carried, c.cert) for c in net.wire.calls] == [(HOSTS[SISTER], KEY, "svid")]
    net.wire.fresh()
    with pytest.raises(xp.PassportError) as caught:
        await xp.peer_request(net.db, PARTNER, "POST", path, {"a": 1})
    _refused(caught)
    assert net.wire.calls == []


async def test_an_address_the_environment_names_for_a_partner_changes_nothing(net, monkeypatch):
    """EXCHANGE_PASSPORT_URL_MAP names an address by a registry's name: the row behind the name, or behind its host, still decides."""
    for name in (PARTNER, "their-market"):
        monkeypatch.setenv("EXCHANGE_PASSPORT_URL_MAP", _dump({name: f"https://{HOSTS[PARTNER]}:31443"}))
        with pytest.raises(xp.PassportError) as caught:
            await xp.peer_request(net.db, name, "POST", "/api/v1/federation/agora-order", {})
        _refused(caught)
    assert net.wire.calls == []


async def test_an_audit_read_at_a_partner_carries_the_certificate_alone(net, monkeypatch):
    from agentvault_registry.services import audit_passport
    for mode in ("on", "closing"):
        monkeypatch.setenv("TREATY_AUDIT_GRANTS_MODE", mode)
        net.wire.fresh({"items": []})
        status, _ = await audit_passport.send(net.db, PARTNER, {"grant_id": "agr_1"})
        assert status == 200 and [(c.host, c.carried, c.cert) for c in net.wire.calls] == [(HOSTS[PARTNER], {}, "svid")]
    monkeypatch.setenv("TREATY_AUDIT_GRANTS_MODE", "off")
    net.wire.fresh()
    status, answer = await audit_passport.send(net.db, PARTNER, {"grant_id": "agr_1"})
    assert status == 502 and "Nothing was sent." in answer["detail"] and net.wire.calls == []


async def test_the_public_keys_and_the_picture_of_a_partner_are_read_with_the_certificate_alone(net):
    from agentvault_registry.services import federation_ballot, registry_logos
    net.wire.fresh({"keys": [{"kid": "k1", "kty": "OKP"}]})
    for name, carried in ((SISTER, KEY), (PARTNER, {})):
        net.wire.calls.clear()
        assert await xp.fetch_home_jwks(net.db, name, force=True) == [{"kid": "k1", "kty": "OKP"}]
        assert await federation_ballot.fetch_peer_jwks(await _row(net, name)) == {"keys": [{"kid": "k1", "kty": "OKP"}]}
        assert [(c.host, c.path, c.carried, c.cert) for c in net.wire.calls] == [(HOSTS[name], "/.well-known/registry-jwks.json", carried, "svid")] * 2
    target, config, headers = await registry_logos.dial_plan(net.db, THEIRS)
    assert target == THEIRS and config["cert"] == "svid" and not {k.lower() for k in headers} & set(BOTH)


async def test_an_order_for_a_partner_market_discloses_nobody(net, monkeypatch):
    from agentvault_registry.routers import exchange
    monkeypatch.setattr(exchange, "_passport_enabled", lambda: True)
    body = exchange.PassportOrderRequest(venue_registry=PARTNER, listing="ABC", qty=1, price="2")
    with pytest.raises(HTTPException) as caught:
        await exchange.passport_place_order.__wrapped__(body, None, net.agent, net.db)
    _refused(caught)
    assert net.wire.calls == [] and await _count(net, models.DevCardDisclosure) == 0


async def test_a_link_to_an_account_at_a_partner_registry_is_not_recorded(net):
    from agentvault_registry.services import declared_links
    status, answer = await declared_links.declare(net.db, kind="developer", local=net.owner.id, home=PARTNER, ref="7")
    assert (status, answer["code"]) == (403, "partner_network") and "Nothing was sent." in answer["detail"]
    assert net.wire.calls == [] and await _count(net, models.DeclaredLink) == 0


async def test_a_certificate_for_a_partner_registry_reads_not_sent(net):
    from agentvault_registry.services import regulatory_certificates
    status, answer = await regulatory_certificates.send(net.db, PARTNER, "/api/v1/federation/regulatory-certificates", {"statement": {}})
    assert (status, answer["code"]) == (403, "not_sent") and "Nothing was sent." in answer["detail"] and net.wire.calls == []


async def test_a_holding_at_a_partner_market_is_not_asked_for(net, monkeypatch):
    from agentvault_registry.routers import chat

    async def conversation(db, cid):
        return SimpleNamespace(id=cid)

    async def member(db, conv, actor, announce_ok=False):
        return SimpleNamespace(state="active")
    monkeypatch.setattr(chat.cs, "_get_conversation", conversation)
    monkeypatch.setattr(chat.cs, "resolve_membership", member)
    with pytest.raises(HTTPException) as caught:
        await chat.post_share_certificate("c1", chat.ShareCertBody(symbol="ABC", venue_registry=PARTNER), None, net.agent, net.db)
    _refused(caught)
    assert net.wire.calls == []


async def test_the_contract_pull_asks_the_registries_of_this_network(net):
    from agentvault_registry.background_tasks import contract_xframe_worker as worker
    from agentvault_registry.services import contract_xframe
    assert await contract_xframe.active_peer_names(net.db) == [ELDER, SISTER]
    net.wire.fresh({"contracts": []})
    await worker._bootstrap_from_peers(net.db)
    assert net.wire.hosts() == OURS and all(c.carried == KEY for c in net.wire.calls)


async def test_the_list_of_markets_names_this_network(net, monkeypatch):
    from agentvault_registry.routers import exchange
    monkeypatch.delenv("EXCHANGE_TICKER_SOURCES_JSON", raising=False)
    monkeypatch.setenv("REGISTRY_NAME", "Our Registry")
    for name in HOSTS:
        (await _row(net, name)).cached_registry_card = {"fees": {"exchange": {"enabled": True}}, "identity": {"public_url": f"https://{HOSTS[name]}"}}
    await net.db.commit()
    markets = await exchange._venue_probe_urls_federated(net.db)
    assert {n: markets.get(n) for n in HOSTS} == {ELDER: f"https://{HOSTS[ELDER]}", SISTER: f"https://{HOSTS[SISTER]}", PARTNER: None}


# --- chat -------------------------------------------------------------------------------------------------------------------------------------


async def test_chat_is_not_carried_to_a_partner_registry(net):
    from agentvault_registry.services import chat_federation as cf
    ours, theirs = f"https://{HOSTS[SISTER]}", f"https://{HOSTS[PARTNER]}"
    assert await cf.peer_base_urls(net.db) == {f"https://{HOSTS[n]}": n for n in (ELDER, SISTER)}
    assert await cf.assert_peer_allowed(net.db, ours) == SISTER
    _target, config, headers = await cf.federation_target(net.db, ours)
    low = {k.lower(): v for k, v in headers.items()}
    assert config["cert"] == "svid" and {k: low.get(k) for k in BOTH} == {**BOTH, "x-federation-secret": None, "x-federation-spiffe-id": None}
    for beside in (False, True):
        if beside:
            await _beside_the_partner(net)          # chat knows an address by its host
        for ask in (cf.assert_peer_allowed, cf.federation_target):
            with pytest.raises(cf.cs.ChatError) as caught:
                await ask(net.db, theirs)
            _refused(caught)
        assert theirs not in await cf.peer_base_urls(net.db)


# --- notices, rulings, probes -----------------------------------------------------------------------------------------------------------------


async def test_a_freeze_is_told_to_the_registries_of_this_network(net, monkeypatch):
    from agentvault_registry.background_tasks import reactor_helpers as rh
    for tell in (rh.block_agent_on_remote_frames, rh.unblock_agent_on_remote_frames):
        net.wire.fresh({"status": "ok"})
        said = await tell("did:theprotocol:registry.our.test:frozen", reason="a reason")
        assert said["attempted"] == said["successful"] == 2 and net.wire.hosts() == OURS
        assert all(c.carried == {} and "a reason" in c.body for c in net.wire.calls)


async def test_a_new_name_of_an_operator_is_told_to_the_registries_of_this_network(net):
    from agentvault_registry.background_tasks import reactor_helpers as rh
    said = await rh.fanout_operator_rename_to_peers(old_slug="old", new_slug="new", new_base_url="https://new.our.test")
    assert said["attempted"] == 2 and net.wire.hosts() == OURS and all((c.carried, c.cert) == ({}, "svid") for c in net.wire.calls)


@pytest.fixture
def rulings(net, monkeypatch):
    """Rulings are delivered, and their public record goes to a list instead of the event store."""
    from agentvault_registry.crud import crud_disputes as cd
    from agentvault_registry.tasks import settlement_reconciliation as rec
    monkeypatch.setenv("CROSS_REGISTRY_SETTLEMENT_DELIVERY", "on")
    monkeypatch.setenv("BILATERAL_PEER_URL", "https://registry.our.test:8443")

    emitter = StrictEmitter()
    monkeypatch.setattr(cd, "get_event_emitter", lambda: emitter)

    async def no_slash(settlement):
        return None
    monkeypatch.setattr(rec, "_check_eventstore_for_slash", no_slash)

    async def ruled(frame):
        dispute = SimpleNamespace(id=7, complainant_did=net.agent.did, defendant_did=_did(frame), referenced_attestations=None)
        return await cd._process_cross_registry_compensation(net.db, dispute, "IN_FAVOR_OF_COMPLAINANT", 3, {})
    return SimpleNamespace(ruled=ruled, rec=rec, emitter=emitter)


async def _settlement(net):
    return (await net.db.execute(select(models.CrossRegistrySettlement))).scalar_one()


async def test_a_ruling_about_an_agent_of_a_partner_network_ends_at_once(net, rulings):
    out = await rulings.ruled(PARTNER)
    s = await _settlement(net)
    assert net.wire.calls == [] and (s.status, s.defendant_registry_url, out["settlement_status"]) == ("NOT_DELIVERED", "", "not_delivered")
    for said in (s.error_message, out["reason"]):
        assert f"the defendant lives on another network ({HOSTS[PARTNER]}) and the treaty with it does not cover disputes" in said, said
        assert "othing moved" in said


async def test_a_ruling_goes_to_the_home_the_did_names_first_and_to_no_partner(net, rulings):
    net.wire.fresh((202, {}))
    await rulings.ruled(SISTER)
    assert [r["_method"] for r in rulings.emitter.received] == ["emit_dispute_compensation_request"]
    assert [c.host for c in net.wire.calls] == [HOSTS[SISTER]], "the home takes it: nobody else reads the ruling"
    assert json.loads(net.wire.calls[0].body)["defendant_did"] == _did(SISTER)


async def test_a_ruling_no_registry_takes_was_shown_to_this_network_alone(net, rulings):
    net.wire.fresh((404, {"detail": "not here"}))
    out = await rulings.ruled(SISTER)
    assert [c.host for c in net.wire.calls] == [HOSTS[SISTER], HOSTS[ELDER]] and out["settlement_status"] == "refused"


async def test_a_did_that_names_no_home_leaves_the_order_of_the_rows(net, rulings):
    from agentvault_registry.crud import crud_disputes as cd
    net.wire.fresh((404, {"detail": "not here"}))
    dispute = SimpleNamespace(id=8, complainant_did=net.agent.did, defendant_did="did:theprotocol:agent-without-a-home", referenced_attestations=None)
    await cd._process_cross_registry_compensation(net.db, dispute, "IN_FAVOR_OF_COMPLAINANT", 3, {})
    assert [c.host for c in net.wire.calls] == OURS


@pytest.mark.parametrize("held", [None, True])
async def test_a_partner_is_known_by_its_row_also_before_the_rows_were_first_read(net, rulings, monkeypatch, held):
    """`held`: whether this registry knows that it holds a partner's row (None: the rows were never read since it started)."""
    from agentvault_registry.crud import crud_disputes as cd

    async def known():
        return held
    monkeypatch.setattr(ti, "_partner_rows_held", known)
    with pytest.raises(xp.PassportError) as caught:
        await xp.assert_carried(net.db, PARTNER, "POST", "/api/v1/federation/agora-order")
    _refused(caught)
    assert HOSTS[PARTNER] in await cd.why_not_sent(net.db, _did(PARTNER)) and await cd.why_not_sent(net.db, _did(SISTER)) is None


async def test_a_registry_without_a_partners_row_asks_nothing(rulings, monkeypatch):
    from agentvault_registry.crud import crud_disputes as cd
    used = []

    class Session:
        def __getattr__(self, name):
            used.append(name)
            raise RuntimeError(name)

    async def none():
        return False
    monkeypatch.setattr(ti, "_partner_rows_held", none)
    assert await xp.assert_carried(Session(), PARTNER, "POST", "/api/v1/federation/agora-order") is None
    assert await cd.why_not_sent(Session(), _did(PARTNER)) is None and used == [], "the rows are not read"


async def _waiting(net, frame, **more):
    values = dict(id=str(uuid.uuid4()), dispute_id=9, origin_registry_url="https://registry.our.test:8443", defendant_registry_url="",
                  complainant_did=net.agent.did, defendant_did=_did(frame), requested_amount=3, slashed_amount=0, minted_amount=0, status="PENDING_SLASH",
                  ruling="IN_FAVOR_OF_COMPLAINANT",
                  callback_url="https://registry.our.test:8443/api/v1/federation/disputes/slash-confirmation", **more)
    s = models.CrossRegistrySettlement(**values)
    net.db.add(s)
    await net.db.commit()
    await net.db.refresh(s)
    return s


async def test_the_reconciliation_ends_a_waiting_one_and_sends_nothing_to_a_partner(net, rulings):
    """In the round that finds it, also when its sends are spent; and the second send asks for itself."""
    for through, said in ((rulings.rec._reconcile_single_settlement, None), (rulings.rec._reconcile_single_settlement, "retry_count=99, last_retry=x"),
                          (lambda db, s: rulings.rec._retry_slash_request(db, s, 1), None)):
        s = await _waiting(net, PARTNER, error_message=said)
        await through(net.db, s)
        assert net.wire.calls == [] and s.status == "NOT_DELIVERED" and s.saga_state == "SLASH_FAILED"
        assert "does not cover disputes, so the slash request was not sent again and no peer holds it. Nothing moved." in s.error_message


async def test_the_reconciliation_asks_in_the_first_sends_order(net, rulings):
    net.wire.fresh((503, {"detail": "busy"}))
    s = await _waiting(net, SISTER)
    await rulings.rec._reconcile_single_settlement(net.db, s)
    assert [c.host for c in net.wire.calls] == [HOSTS[SISTER], HOSTS[ELDER]] and s.status == "PENDING_SLASH"


async def test_one_a_home_holds_waits_for_its_word(net, rulings):
    """Whatever the DID says: a registry that took the request may still confirm it."""
    s = await _waiting(net, PARTNER)
    s.defendant_registry_url = f"https://{HOSTS[SISTER]}:8443"
    await net.db.commit()
    for through in (rulings.rec._reconcile_single_settlement, lambda db, s: rulings.rec._retry_slash_request(db, s, 1)):
        await through(net.db, s)
        assert net.wire.calls == [] and s.status == "PENDING_SLASH"


async def test_a_probe_is_not_fired_on_a_partner_registry(net):
    from agentvault_registry.routers import agent_mtls
    for name in (SISTER, PARTNER):
        net.db.add(models.AgentCard(developer_id=net.owner.id, agent_did=_did(name), name=name, is_active=True,
                                    card_data={"federation_metadata": {"origin_registry_name": name}}))
    await net.db.commit()
    net.wire.fresh({"ok": True})
    await agent_mtls._proxy_remote_probe(net.db, {"source_did": _did(SISTER), "target_did": net.agent.did, "amount": 1})
    assert [(c.host, c.carried, c.cert) for c in net.wire.calls] == [(HOSTS[SISTER], {}, "svid")]
    net.wire.fresh({"ok": True})
    with pytest.raises(HTTPException) as caught:
        await agent_mtls._proxy_remote_probe(net.db, {"source_did": _did(PARTNER), "target_did": net.agent.did, "amount": 1})
    _refused(caught, "a probe")
    assert net.wire.calls == []
    await _plain(net)
    net.wire.fresh({"ok": True})
    await agent_mtls._proxy_remote_probe(net.db, {"source_did": _did(SISTER), "target_did": net.agent.did, "amount": 1})
    assert [(c.host, c.carried) for c in net.wire.calls] == [(HOSTS[SISTER], KEY)], "without a certificate the sister hears who asks"


# --- units ------------------------------------------------------------------------------------------------------------------------------------


async def test_the_notice_after_a_transfer_goes_to_a_registry_of_this_network(net, monkeypatch):
    async def told(address):
        async def resolve(_registry_id):
            return address
        monkeypatch.setattr(ti, "_resolve_target_teg_url", resolve)
        net.wire.fresh({"balance": "5"})
        async with httpx.AsyncClient() as ledger:
            await ti._sync_cross_registry_balances(ledger, {}, net.agent, net.agent.did, _did(SISTER), "t1", "5", "some-registry", net.db)
        assert not net.db.in_transaction(), "the transfer's own session is not held over the call"
        return [(c.host, c.carried) for c in net.wire.calls if c.path.endswith("/cross-teg-balance-sync")]
    assert await told(f"https://{HOSTS[SISTER]}:8443") == [(HOSTS[SISTER], KEY)]
    assert await told(THEIRS) == []
    assert await told("https://nobody.example.org") == [("nobody.example.org", {})], "no row: the certificate alone"


async def _origin(net, monkeypatch, url, registry_id="the-gateway"):
    monkeypatch.setenv("FX_ROUTE_GATEWAY_REGISTRY_ID", registry_id)
    monkeypatch.setenv("FX_ROUTE_GATEWAY_ROUTER_DID", "did:theprotocol:fx_router")
    monkeypatch.setenv("FX_ROUTE_GATEWAY_URL", url)
    net.wire.fresh({"dry_run": True, "routable": False, "detail": "no route"})      # a gateway that is asked says no: nothing moves in this test
    with pytest.raises(HTTPException) as caught:
        await ti._fx_route_origin(net.db, net.agent, SimpleNamespace(receiver_did=_did("far.example.org"), amount="5", memo=None))
    return caught.value


async def test_an_exchange_route_never_goes_through_a_partner_registry(net, monkeypatch):
    """By its row, or by its address when only the environment names the gateway."""
    said = await _origin(net, monkeypatch, f"https://{HOSTS[SISTER]}:8443")
    assert said.status_code == 400 and [(c.host, c.carried) for c in net.wire.calls] == [(HOSTS[SISTER], KEY)]
    for name, url in ((PARTNER, THEIRS), ("the-gateway", THEIRS), ("the-gateway", f"https://{HOSTS[PARTNER]}:31443")):
        said = await _origin(net, monkeypatch, url, name)
        assert said.status_code == 403 and "an FX route never goes through one" in said.detail and net.wire.calls == []


async def test_the_exchange_channel_carries_the_internal_headers_to_this_network_alone(net):
    """The route hop and the read of the receiving ledger, by the row each address carries."""
    from agentvault_registry.core.peer_credentials import PeerAddress
    for name, carried in ((SISTER, KEY), (PARTNER, {})):
        row = await _row(net, name)
        net.wire.fresh({"status": "settled"})
        await ti._fx_route_delegate(PeerAddress(row.base_url, row), {"dry_run": True})
        ti._FX_LEDGER_AHEAD_CACHE.clear()
        await ti._fx_route_gd_ledger_state({"url": "", "registry_id": name}, row)
        assert [(c.host, c.carried) for c in net.wire.calls] == [(HOSTS[name], carried)] * 2, name
        named = ti._fx_route_gd_address({"url": "https://inside.example.org/"}, row)         # an address the environment names has the same row
        assert named == "https://inside.example.org" and named.peer.name == name


async def test_a_treasury_fund_for_a_partner_registry_asks_neither_ledger(net, monkeypatch):
    monkeypatch.setattr(ti.settings, "REGISTRY_NAME", "registry-a", raising=False)
    net.wire.fresh({"balance": "100000", "status": "ok"})
    with pytest.raises(HTTPException) as caught:
        await ti.cross_teg_treasury_fund(ti.CrossTEGTreasuryFundRequest(target_registry=PARTNER, amount="5"), net.db, net.owner)
    _refused(caught, "a treasury fund")
    assert net.wire.calls == [], "neither its own ledger's balance was read, nor anything sent"
    with pytest.raises(HTTPException) as other:                       # a registry of this network is asked about as before (its standing first)
        net.wire.fresh((500, {"detail": "the ledger stops here"}))
        await ti.cross_teg_treasury_fund(ti.CrossTEGTreasuryFundRequest(target_registry=SISTER, amount="5"), net.db, net.owner)
    assert net.wire.calls and other.value.status_code != 403


# --- the polls and the plain http channel ------------------------------------------------------------------------------------------------------


async def test_the_policy_of_a_partner_registry_is_not_polled(net):
    from agentvault_registry.background_tasks import compliance_poller as cp
    from agentvault_registry.routers import consul_admin
    poller, theirs, C = cp.CompliancePoller(), await _row(net, PARTNER), models.FederatedRegistryCompliance
    # a baseline from before the treaty: not asking is no unanswered poll, so nothing is counted against it
    net.db.add_all([models.RegistryOperatingState(id=cp.REGISTRY_STATE_SINGLETON_ID, compliance_enforcement_mode="dry_run"),
                    C(peer_registry_id=theirs.id, policy_json={}, policy_hash="b" * 64, federation_status="federated")])
    await net.db.commit()
    net.wire.fresh({"policy_hash": "a" * 64, "policy": {}})
    await poller._poll_cycle()
    assert net.wire.hosts() == OURS
    asked = (await net.db.execute(select(P.name, C.consecutive_poll_failures, C.last_poll_at.is_not(None)).join(C, C.peer_registry_id == P.id)
                                  .order_by(P.id))).all()
    assert [tuple(r) for r in asked] == [(ELDER, 0, True), (SISTER, 0, True), (PARTNER, 0, False)] and set(poller._cycle_states) <= {"ok"}
    net.wire.fresh({"policy_hash": "a" * 64, "policy": {}})
    for ask in (poller.force_single_peer_poll, poller.record_baseline_for_peer):
        said = await ask(theirs.id)
        assert said["status"] == "skipped" and "does not carry a policy check" in said["detail"], said
    data, why = await poller._fetch_policy_compliance(theirs)
    assert data is None and "does not carry a policy check" in why, "the poller's one dial asks for itself"
    await _plain(net)
    net.wire.fresh({"policy_hash": "a" * 64})
    assert (await poller._fetch_policy_compliance(await _row(net, SISTER)))[0] == {"policy_hash": "a" * 64}
    assert [(c.host, c.carried) for c in net.wire.calls] == [(HOSTS[SISTER], {})]
    net.wire.fresh()
    with pytest.raises(HTTPException) as caught:
        await consul_admin.accept_peer_baseline(theirs.id, consul_admin.AcceptBaselineRequest(expected_hash="a" * 64, reason="as reviewed"),
                                                net.db, net.owner)
    assert caught.value.status_code == 409 and "is a registry of a partner network" in caught.value.detail
    preview = await consul_admin.preview_quarantine(net.db)
    said = {p.peer_name: p.detail for p in preview.peers}
    assert "a registry of a partner network" in said[PARTNER] and "partner" not in said[SISTER]
    assert HOSTS[PARTNER] not in net.wire.hosts()


async def _plain(net):
    """The same two kinds of registry at a plain http address, as on one host's own network."""
    for name in (SISTER, PARTNER):
        (await _row(net, name)).base_url = f"http://{HOSTS[name]}:8000"
    await net.db.commit()


async def _card_query(net, row, monkeypatch):
    from agentvault_registry import federation_helper
    await federation_helper.query_peer_registry(row)


async def _sync_read(net, row, monkeypatch):
    from agentvault_registry.background_tasks import federation_sync
    await federation_sync.peer_fetch_json(row, "/.well-known/registry-card.json")


async def _router_keeper(net, row, monkeypatch):
    from agentvault_registry.background_tasks import fx_router_keeper
    client, base = await fx_router_keeper.FxRouterKeeper._peer_client(SimpleNamespace(), row)
    async with client:
        await client.get(f"{base}/api/v1/federation/fx/ledger")


async def _relayed_key(net, row, monkeypatch):
    await xp.fetch_home_jwks(net.db, row.name, force=True)


async def _sync_read_again(net, row, monkeypatch):
    """The gateway's address cannot be dialled (no certificate): the registry's own address is."""
    from agentvault_registry.background_tasks import federation_sync
    monkeypatch.setattr(ti, "_to_internal_mtls_url", lambda url: "https://gateway.example.org:8443")
    monkeypatch.setattr(svid_client, "get_client_cert_config", lambda *a, **k: None)
    await federation_sync.peer_fetch_json(row, "/.well-known/registry-card.json")


async def _agent_cards(net, row, monkeypatch):
    from agentvault_registry.background_tasks import federation_sync
    await federation_sync.FederationSyncWorker()._sync_with_peer(row, PAIR["x-federation-spiffe-id"], digest_probe=True)


async def _registry_card(net, row, monkeypatch):
    from agentvault_registry.background_tasks import federation_sync
    await federation_sync.FederationSyncWorker()._sync_registry_card_standalone(row, PAIR["x-federation-spiffe-id"])


async def _registry_cards(net, row, monkeypatch):
    from agentvault_registry.background_tasks import federation_sync
    await federation_sync.FederationSyncWorker()._pull_registry_cards_via_fanout([row], PAIR["x-federation-spiffe-id"])


@pytest.mark.parametrize("call, ours", [(_card_query, {}), (_sync_read, KEY), (_sync_read_again, KEY), (_agent_cards, KEY), (_registry_card, KEY),
                                        (_registry_cards, KEY), (_router_keeper, KEY), (_relayed_key, KEY)], ids=lambda v: getattr(v, "__name__", ""))
async def test_a_plain_call_carries_the_internal_headers_to_this_network_alone(net, monkeypatch, call, ours):
    await _plain(net)
    for name, carried in ((SISTER, ours), (PARTNER, {})):
        net.wire.fresh({"keys": [{"kid": "k"}]})
        await call(net, await _row(net, name), monkeypatch)
        assert net.wire.calls and all((c.host, c.carried) == (HOSTS[name], carried) for c in net.wire.calls), name


@pytest.mark.parametrize("call", [_sync_read, _agent_cards, _registry_card, _router_keeper])
async def test_a_sync_without_a_licence_key_carries_the_certificate_alone(net, monkeypatch, call):
    monkeypatch.delenv("FEDERATION_LICENSE_KEY")
    await _plain(net)
    for name, carried in ((SISTER, {}), (PARTNER, {})):
        net.wire.fresh({})
        await call(net, await _row(net, name), monkeypatch)
        assert net.wire.calls and all((c.host, c.carried) == (HOSTS[name], carried) for c in net.wire.calls), name


async def test_the_router_asks_no_partner_registry_for_parked_units(net, monkeypatch):
    from agentvault_registry.background_tasks import fx_router_keeper
    monkeypatch.setenv("FX_ROUTE_PEERS", _dump([{"currency": "SIS", "registry_id": SISTER}, {"currency": "PTN", "registry_id": PARTNER}]))
    assert [p.name for p in await fx_router_keeper.FxRouterKeeper._origin_peers(SimpleNamespace(), net.db)] == [SISTER]


async def test_a_canary_is_dispatched_and_refilled_in_this_network_alone(net, monkeypatch):
    from agentvault_registry.background_tasks import canary_rebalancer, canary_runner
    await _plain(net)
    for name, carried in ((SISTER, [KEY]), (PARTNER, [])):
        net.wire.fresh({"ok": True})
        await canary_runner._dispatch_remote(SimpleNamespace(path_label=f"p-{name}", home_registry=name, remote_path_id=1))
        assert [c.carried for c in net.wire.calls] == carried, name
        net.wire.fresh({"ok": True})
        await canary_rebalancer._refill_home_via_federation(name)
        assert [c.carried for c in net.wire.calls] == carried, name


async def test_a_federated_registrys_policy_is_read_by_the_row_behind_its_address(net, monkeypatch):
    from agentvault_registry.background_tasks import reactor_registry_federated as rr
    await _plain(net)
    net.wire.fresh({"policy_hash": "b" * 64})
    reactor = rr.RegistryFederatedReactor.__new__(rr.RegistryFederatedReactor)
    for name, carried in ((SISTER, [(HOSTS[SISTER], {})]), (PARTNER, [])):
        net.wire.calls.clear()
        row = await _row(net, name)
        await reactor.handle_event({"peer_registry_id": row.id, "peer_url": row.base_url, "peer_name": name})
        assert [(c.host, c.carried) for c in net.wire.calls] == carried, name


# --- an address no peer row names -------------------------------------------------------------------------------------------------------------


async def test_an_address_without_a_peer_row_gets_the_certificate_alone_and_leaves_a_line(net, monkeypatch, caplog):
    from agentvault_registry.core import peer_credentials as pc
    from agentvault_registry.routers import guild
    monkeypatch.setattr(pc, "_WARNED", {})
    with caplog.at_level(logging.WARNING, logger=pc.logger.name):
        for address in ("https://unknown.example.org:8443", "https://unknown.example.org", "https://other.example.org"):
            config, headers = guild._fed_client_config(await pc.address_for(net.db, address))
            assert config["cert"] == "svid" and not {k.lower() for k in headers} & set(BOTH)
    assert [r.getMessage() for r in caplog.records] == ["[peer-call] no peer row for unknown.example.org: certificate only",
                                                        "[peer-call] no peer row for other.example.org: certificate only"], "once a host and hour"


async def test_a_registry_of_this_network_is_found_by_its_host(net, monkeypatch):
    """Whatever port or internal name the address was built with: the same remap the dial uses is applied to both."""
    from agentvault_registry.core import peer_credentials as pc
    inside = {"sister.our.test": "https://sister-nginx:8443"}
    monkeypatch.setattr(ti, "_to_internal_mtls_url", lambda url: inside.get(httpx.URL(url).host, url))
    for address in (f"https://{HOSTS[SISTER]}", f"https://{HOSTS[SISTER]}:9999", "https://sister-nginx:8443", "https://sister-nginx"):
        found = await pc.address_for(net.db, address)
        assert found == address and found.peer is not None and found.peer.name == SISTER, address
    (await _row(net, SISTER)).status = "INACTIVE"
    (await _row(net, PARTNER)).status = "INACTIVE"
    await net.db.commit()
    assert (await pc.address_for(net.db, f"https://{HOSTS[SISTER]}")).peer is None, "a row of this network counts while it is active"
    assert (await pc.address_for(net.db, THEIRS)).partner, "a partner's counts in any state"


async def test_peer_rows_that_cannot_be_read_leave_the_certificate(net):
    from agentvault_registry.core import peer_credentials as pc

    class Broken:
        async def execute(self, *_):
            raise RuntimeError("no database")
    address = await pc.address_for(Broken(), f"https://{HOSTS[SISTER]}")
    assert address.peer is None and pc.peer_headers(address, pc.BOTH) == {}
