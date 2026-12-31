"""V0685 85-B1: what a frame of a partner root reaches, and where it is seen.

On the federation lane a frame of a partner root reaches only a route list (the card and its keys, the licence reads, the
FX ledger read), on all three identity lanes; the TEG's copy of the verdicts refuses it; the readers that do not cross
roots (audit grants, code passports) refuse it, and the compliance reports read it as what it is. Discovery shows its row
and never walks through it: no stock card is pulled from it, the trusted-registries list keeps an entry of another root
only while its verdict reads partner, and a relayed card of another network is recognised as such. Pure: fakes for the
database and the network.
RED on the base: the route list, the partner domains, the card's network reader and the partner list entries do not
exist there, and every reader takes a partner row for a member."""
import asyncio
import datetime as dt
import socket
import types

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import HTTPException

from agentvault_registry.core import federation_auth, mtls_auth, peer_reader
from agentvault_registry.core.licence_identity import FRAME_LICENCE_PREFIX
from agentvault_registry.services import federation_licence as fl
from tests import _peer_reader_fakes as fakes

GTD = "genesis.example.org"     # this network's genesis
OTD = "frame-o.example.org"     # a frame of this network
BTD = "partner.example.net"     # the partner root's genesis
BFTD = "pframe.example.net"     # a frame of the partner root
NOW = 1_800_000_000


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture
def partners(monkeypatch):
    monkeypatch.setattr(mtls_auth, "_PARTNER_TRUST_DOMAINS", frozenset({BFTD}))


# ---------------------------------------------------------------------------------------------------------------------
# the route list
# ---------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("method, path", [
    ("GET", "/.well-known/registry-card.json"),
    ("GET", "/.well-known/registry-jwks.json"),
    ("HEAD", "/.well-known/registry-card.json"),
    ("GET", "/api/v1/federation/licence/own"),
    ("GET", "/api/v1/federation/licence/list"),
    ("GET", "/api/v1/federation/licence/root-list?x=1"),
    ("GET", "/api/v1/federation/fx/ledger"),
    ("GET", "/api/v1/federation/registry-card/icon"),                  # V0686 86-PJ: the card's picture
    ("HEAD", "/api/v1/federation/registry-card/icon"),
])
def test_a_partner_reaches_the_card_the_licence_reads_and_the_fx_ledger(partners, method, path):
    assert mtls_auth.treaty_scope_refusal(f"spiffe://{BFTD}/registry/pframe", method, path) is None


@pytest.mark.parametrize("method, path", [
    ("POST", "/api/v1/federation/licence/list"),
    ("GET", "/api/v1/federation/agent-cards"),
    ("GET", "/api/v1/federation/registry-cards"),
    ("POST", "/api/v1/teg/fx/route-hop"),
    ("GET", "/api/v1/federation/peers/"),
    ("PUT", "/api/v1/federation/fx/ledger"),
    ("POST", "/api/v1/federation/registry-card/icon"),                 # V0686 86-PJ: the picture is a read, nothing else of the card's path opens
    ("GET", "/api/v1/federation/registry-card/icon/extra"),
])
def test_every_other_route_answers_403_naming_the_treaty(partners, method, path):
    r = mtls_auth.treaty_scope_refusal(f"spiffe://{BFTD}/registry/pframe", method, path)
    assert isinstance(r, mtls_auth.TreatyScopeRefusal) and r.status_code == 403
    assert "partner root" in r.detail and path.split("?")[0].rstrip("/") in r.detail


def test_a_caller_of_this_network_is_never_fenced(partners):
    assert mtls_auth.treaty_scope_refusal(f"spiffe://{OTD}/registry/o", "POST", "/api/v1/federation/agent-cards") is None
    assert mtls_auth.treaty_scope_refusal_for_td(OTD, "DELETE", "/anything") is None


def test_without_partner_rows_the_list_is_inert(monkeypatch):
    monkeypatch.setattr(mtls_auth, "_PARTNER_TRUST_DOMAINS", frozenset())
    assert mtls_auth.treaty_scope_refusal(f"spiffe://{BFTD}/registry/pframe", "POST", "/api/v1/x") is None


def test_the_request_line_falls_back_to_the_scope_and_an_unreadable_one_is_refused(partners):
    req = types.SimpleNamespace(method="GET", url=types.SimpleNamespace(path="/api/v1/federation/licence/own"))
    assert mtls_auth.request_line(req) == ("GET", "/api/v1/federation/licence/own")
    req = types.SimpleNamespace(method="GET", scope={"path": "/api/v1/federation/licence/list"})
    assert mtls_auth.request_line(req) == ("GET", "/api/v1/federation/licence/list")
    assert mtls_auth.request_line(object()) == ("", "")
    assert isinstance(mtls_auth.treaty_scope_refusal_for_td(BFTD, *mtls_auth.request_line(object())),
                      mtls_auth.TreatyScopeRefusal)


def test_partner_rows_are_trusted_named_and_carry_their_verdict():
    rows = [("partner", "ACTIVE", BFTD, "partner"), ("frame", "ACTIVE", OTD, "licensed"),
            ("frame", "ACTIVE", "late.example.net", "partner"),          # a verdict that reads partner before the retype
            ("partner", "INACTIVE", "gone.example.net", "partner"), ("discovered", "ACTIVE", "d.example.org", None)]
    assert mtls_auth.partner_domains_from_peer_rows(rows) == {BFTD, "late.example.net"}
    assert {BFTD, OTD} <= mtls_auth.domains_from_peer_rows(rows)
    assert "gone.example.net" not in mtls_auth.domains_from_peer_rows(rows)
    assert mtls_auth.licence_states_from_peer_rows(rows)[BFTD] == "partner"


# ---------------------------------------------------------------------------------------------------------------------
# the three identity lanes
# ---------------------------------------------------------------------------------------------------------------------

class _Headers(dict):
    def __init__(self, mapping):
        super().__init__({k.lower(): v for k, v in mapping.items()})

    def __contains__(self, key):
        return super().__contains__(str(key).lower())

    def get(self, key, default=None):
        return super().get(str(key).lower(), default)


class _Req:
    def __init__(self, path, method="GET", **headers):
        self.headers = _Headers({k.replace("_", "-"): v for k, v in headers.items() if v is not None})
        self.client = types.SimpleNamespace(host="172.16.0.9")
        self.method = method
        self.url = types.SimpleNamespace(path=path)


@pytest.fixture
def lanes(monkeypatch, partners):
    async def _quiet(*_a, **_k):
        return None
    monkeypatch.setattr(federation_auth, "_regulator_write", _quiet)
    monkeypatch.setattr(mtls_auth, "TRUSTED_SPIFFE_DOMAINS", [OTD, BFTD], raising=False)


def test_the_certificate_lane_refusal_is_never_retried_on_another_lane(lanes, monkeypatch):
    async def _fenced(_request):
        raise mtls_auth.TreatyScopeRefusal(BFTD, "GET", "/api/v1/federation/agent-cards")

    async def _licence(_key, _request):
        return FRAME_LICENCE_PREFIX + OTD                  # a lane that would answer, were the refusal taken for no cert
    monkeypatch.setattr(federation_auth, "get_client_spiffe_id", _fenced)
    monkeypatch.setattr(federation_auth, "_verify_license_key", _licence)
    with pytest.raises(HTTPException) as e:
        _run(federation_auth.get_federation_identity(_Req("/api/v1/federation/agent-cards", X_Federation_License="k"),
                                                     None, None))
    assert e.value.status_code == 403 and "partner root" in str(e.value.detail)


def test_the_licence_lane_fences_a_frame_of_a_partner_root(lanes, monkeypatch):
    async def _no_cert(_request):
        raise HTTPException(status_code=401, detail="no client certificate")

    async def _licence(_key, _request):
        return FRAME_LICENCE_PREFIX + BFTD
    monkeypatch.setattr(federation_auth, "get_client_spiffe_id", _no_cert)
    monkeypatch.setattr(federation_auth, "_verify_license_key", _licence)
    with pytest.raises(HTTPException) as e:
        _run(federation_auth.get_federation_identity(_Req("/api/v1/federation/agent-cards", X_Federation_License="k"),
                                                     None, None))
    assert e.value.status_code == 403 and "partner root" in str(e.value.detail)
    ident = _run(federation_auth.get_federation_identity(
        _Req("/api/v1/federation/licence/own", X_Federation_License="k"), None, None))
    assert ident == FRAME_LICENCE_PREFIX + BFTD                     # the route list itself still answers


def test_the_licence_lane_of_this_networks_frame_is_unchanged(lanes, monkeypatch):
    async def _no_cert(_request):
        raise HTTPException(status_code=401, detail="no client certificate")

    async def _licence(_key, _request):
        return FRAME_LICENCE_PREFIX + OTD
    monkeypatch.setattr(federation_auth, "get_client_spiffe_id", _no_cert)
    monkeypatch.setattr(federation_auth, "_verify_license_key", _licence)
    ident = _run(federation_auth.get_federation_identity(
        _Req("/api/v1/federation/agent-cards", X_Federation_License="k"), None, None))
    assert ident == FRAME_LICENCE_PREFIX + OTD


def test_the_internal_secret_lane_fences_a_frame_of_a_partner_root(lanes, monkeypatch):
    async def _no_cert(_request):
        raise HTTPException(status_code=401, detail="no client certificate")
    monkeypatch.setattr(federation_auth, "get_client_spiffe_id", _no_cert)
    monkeypatch.setattr(federation_auth, "FEDERATION_INTERNAL_SECRET", "s3cret-of-this-cluster")
    with pytest.raises(HTTPException) as e:
        _run(federation_auth.get_federation_identity(_Req(
            "/api/v1/federation/agent-cards", X_Federation_Secret="s3cret-of-this-cluster",
            X_Federation_SPIFFE_ID=f"spiffe://{BFTD}/registry/pframe"), None, None))
    assert e.value.status_code == 403 and "partner root" in str(e.value.detail)
    ok = _run(federation_auth.get_federation_identity(_Req(
        "/api/v1/federation/agent-cards", X_Federation_Secret="s3cret-of-this-cluster",
        X_Federation_SPIFFE_ID=f"spiffe://{OTD}/registry/o"), None, None))
    assert ok == f"spiffe://{OTD}/registry/o"


# ---------------------------------------------------------------------------------------------------------------------
# the TEG's copy of the verdicts
# ---------------------------------------------------------------------------------------------------------------------

def test_the_teg_copy_refuses_every_frame_of_a_partner_root(monkeypatch):
    monkeypatch.setattr(mtls_auth, "_LICENCE_STATE_BY_TD",
                        {OTD: "licensed", BFTD: "partner", "revoked.example.org": "revoked", "u.example.org": "unverified"})
    monkeypatch.setattr(mtls_auth, "_PARTNER_TRUST_DOMAINS", frozenset({BFTD, "typed.example.net"}))
    s = mtls_auth.licence_verdicts_snapshot()
    assert s["refused"] == sorted({BFTD, "typed.example.net", "revoked.example.org"})
    assert OTD not in s["refused"] and "u.example.org" not in s["refused"]
    assert s["verdicts"][BFTD] == "partner"


# ---------------------------------------------------------------------------------------------------------------------
# the partner root a relayed card belongs to
# ---------------------------------------------------------------------------------------------------------------------

def _key():
    priv = Ed25519PrivateKey.generate()
    jwk = fl.public_jwk_of(priv)
    return priv, jwk, fl.jwk_thumbprint(jwk)


def _genesis(td):
    priv, jwk, kid = _key()
    p = fl.build_payload(type_="genesis", sub={"trust_domain": td, "name": td, "url": f"https://{td}"},
                         iss={"trust_domain": td, "name": td, "kid": kid, "licence": None}, plan="genesis",
                         network=td, key=jwk, now=dt.datetime.fromtimestamp(NOW - 1000, dt.timezone.utc))
    return priv, kid, fl.sign_jws(p, priv, kid=kid)


def _frame(ipriv, ikid, itd, root_jws, td):
    _p, fjwk, _k = _key()
    p = fl.build_payload(type_="frame", sub={"trust_domain": td, "name": td, "url": f"https://{td}"},
                         iss={"trust_domain": itd, "name": itd, "kid": ikid, "licence": fl.licence_hash(root_jws)},
                         plan="research", network=itd, key=fjwk, now=dt.datetime.fromtimestamp(NOW - 500, dt.timezone.utc))
    return fl.sign_jws(p, ipriv, kid=ikid)


def _card(network=None, certificate=None):
    return {"identity": {"registry_name": "x"}, "federation": {"licence": {"network": network, "certificate": certificate}}}


def test_a_card_belongs_to_a_partner_root_by_a_trust_domain_this_networks_list_names(monkeypatch):
    monkeypatch.setenv("FEDERATION_GENESIS_TRUST_DOMAIN", GTD)
    gpriv, gkid, groot = _genesis(GTD)
    bpriv, bkid, broot = _genesis(BTD)
    bframe = _frame(bpriv, bkid, BTD, broot, BFTD)
    roots = frozenset({BTD})
    assert fl.partner_root_of_card(_card(BTD), roots) == BTD
    assert fl.partner_root_of_card(_card(None, bframe), roots) == BTD                    # an older card shape
    assert fl.partner_root_of_card(_card(None, broot), roots) == BTD
    assert fl.partner_root_of_card(_card(GTD, bframe), roots) == BTD     # the certificate decides over a declared network
    assert fl.partner_root_of_card(_card(f"spiffe://{BTD.upper()}/"), roots) == BTD
    assert fl.partner_root_of_card(_card(GTD), roots) is None
    assert fl.partner_root_of_card(_card(None, _frame(gpriv, gkid, GTD, groot, OTD)), roots) is None
    assert fl.partner_root_of_card(_card("third.example.com"), roots) is None   # a network this one holds no treaty with
    assert fl.partner_root_of_card(_card(None, "not.a.certificate"), roots) is None
    assert fl.partner_root_of_card(_card(None, None), roots) is None
    assert fl.partner_root_of_card({"identity": {}}, roots) is None
    assert fl.partner_root_of_card("text", roots) is None


@pytest.mark.parametrize("roots", [frozenset(), None, [""]])
def test_without_a_treaty_no_card_belongs_to_a_partner_root(monkeypatch, roots):
    monkeypatch.setenv("FEDERATION_GENESIS_TRUST_DOMAIN", GTD)
    bpriv, bkid, broot = _genesis(BTD)
    assert fl.partner_root_of_card(_card(BTD), roots) is None
    assert fl.partner_root_of_card(_card(None, _frame(bpriv, bkid, BTD, broot, BFTD)), roots) is None


# ---------------------------------------------------------------------------------------------------------------------
# a list's partner entries
# ---------------------------------------------------------------------------------------------------------------------

def test_a_lists_partner_entry_is_the_live_one_else_the_newest():
    def item(td, h, state, iat, type_="partner"):
        return {"type": type_, "hash": h, "sub_trust_domain": td, "state": state, "iat": iat, "certificate": "c." + h,
                "terms": {"t": h}}
    entries = fl.partner_entries({"licences": [
        item(BTD, "A" * 64, "revoked", 300), item(BTD, "b" * 64, "active", 200), item(BTD, "c" * 64, "revoked", 100),
        item("old.example.net", "d" * 64, "revoked", 100), item("old.example.net", "e" * 64, "revoked", 200),
        item("frame.example.org", "f" * 64, "active", 500, type_="frame"),
        {"type": "partner", "sub_trust_domain": "nohash.example.net", "certificate": "c", "state": "active"},
    ]})
    assert set(entries) == {BTD, "old.example.net"}
    assert entries[BTD]["hash"] == "b" * 64 and entries[BTD]["certificate"] == "c." + "b" * 64
    assert entries["old.example.net"]["hash"] == "e" * 64
    assert fl.partner_entries(None) == {} and fl.partner_entries({"licences": "x"}) == {}


# ---------------------------------------------------------------------------------------------------------------------
# discovery
# ---------------------------------------------------------------------------------------------------------------------

def test_the_peer_list_names_partner_rows_only_when_the_card_pull_asks():
    from agentvault_registry.crud import crud_peer_registry as crud

    class _Db:
        stmt = None

        async def execute(self, stmt):
            _Db.stmt = stmt
            return types.SimpleNamespace(scalars=lambda: types.SimpleNamespace(all=lambda: []))

    def sql(**kw):
        _run(crud.list_active_peer_registries_all(_Db(), **kw))
        return str(_Db.stmt.compile(compile_kwargs={"literal_binds": True}))
    assert "'partner'" not in sql() and "'frame'" in sql() and "'discovered'" in sql()
    assert "'partner'" in sql(include_partner=True) and "'frame'" in sql(include_partner=True)


def test_the_card_pull_dials_partner_rows_and_leaves_discovered_ones_to_the_fan_out(monkeypatch):
    from agentvault_registry.background_tasks import federation_sync as bfs
    rows = [_row("o", "frame", "licensed"), _row("pframe", "partner", "partner"), _row("far", "discovered", None),
            _row("op-mine", "discovered", None, base_url=f"https://op-mine.{GTD}:8443")]
    for r in rows[2:]:                                              # a crawl's rows carry its contact address (90-SM B3)
        r.admin_contact_email = "bfs-discovered@theprotocol.cloud"

    async def _list(_db, skip=0, limit=1000, include_partner=False):
        return [r for r in rows if include_partner or r.peer_type != "partner"]
    monkeypatch.setattr(bfs.crud_peer_registry, "list_active_peer_registries_all", _list)
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", GTD)
    considered, dialled = _run(bfs.registry_card_peers(None))
    assert [p.name for p in dialled] == ["o", "pframe", "op-mine"] and len(considered) == 4


def test_no_stock_card_is_pulled_from_a_frame_of_a_partner_root(monkeypatch):
    from agentvault_registry.background_tasks import federation_sync as bfs
    opened = []

    class _Session:
        async def __aenter__(self):
            opened.append(1)
            raise RuntimeError("the pull went on")

        async def __aexit__(self, *a):
            return False
    monkeypatch.setenv("STOCK_CARD_SYNC_ENABLED", "true")
    monkeypatch.setattr(bfs, "AsyncSessionLocal", lambda: _Session())
    w = bfs.FederationSyncWorker.__new__(bfs.FederationSyncWorker)
    card = {"identity": {"spiffe_id": f"spiffe://{BFTD}/registry/pframe"},
            "fees": {"exchange": {"stock_card": {"url": "https://pframe.example.net/sc.json", "digest": "sha256:" + "0" * 64}}}}
    partner = types.SimpleNamespace(name="pframe", peer_type="partner", trust_domain=BFTD)
    _run(w._sync_stock_card(partner, card, {}))
    assert opened == []
    frame = types.SimpleNamespace(name="o", peer_type="frame", trust_domain=OTD)
    _run(w._sync_stock_card(frame, card, {}))
    assert opened == [1]                                           # control: a frame's catalog is pulled


class _Result:
    def __init__(self, rows):
        self._rows = list(rows)

    def scalars(self):
        return types.SimpleNamespace(all=lambda: list(self._rows))

    def all(self):
        return list(self._rows)


def _row(name, peer_type, state, network=None, base_url=None, td=None):
    return types.SimpleNamespace(name=name, peer_type=peer_type, licence_state=state, status="ACTIVE", trust_domain=td,
                                 base_url=base_url or f"https://{name}.example.invalid:8443",
                                 cached_registry_card=_card(network) if network else None)


def _served(monkeypatch, rows, roots, extra=()):
    from agentvault_registry.routers import agent_locations as al
    monkeypatch.setenv("FEDERATION_GENESIS_TRUST_DOMAIN", GTD)

    async def _roots(db):
        return frozenset(roots)
    monkeypatch.setattr(fl, "partner_root_domains", _roots, raising=False)

    class _Db:                                    # answers whatever columns of the peer rows the filter selects
        async def execute(self, stmt):
            cols = [c["name"] for c in stmt.column_descriptions]
            return _Result([tuple(getattr(r, c) for c in cols) for r in rows])
    regs = [{"name": r.name, "url": r.base_url, "public_url": al._get_public_url(r.base_url)} for r in rows] + list(extra)
    return [r["url"] for r in _run(al._filter_locally_inactive_peers(_Db(), regs))]


def test_the_served_trusted_list_keeps_a_partner_roots_frame_only_while_its_verdict_is_partner(monkeypatch):
    rows = [_row("member", "frame", "licensed", GTD), _row("op", "cloud_operator", None),
            _row("pframe", "partner", "partner", BTD), _row("severed", "partner", "unlicensed", BTD),
            _row("untyped", "frame", "licensed", BTD), _row("learned", "discovered", None, "third.example.com"),
            _row("late", "frame", "partner", BTD),
            # a row of this network and a withheld partner row under one name: the name withholds nothing
            _row("twin", "frame", "licensed", GTD, base_url="https://twin-member.example.invalid:8443"),
            _row("twin", "partner", "invalid", BTD, base_url="https://twin-partner.example.invalid:8443")]
    # entries a walk learned: a withheld row's address in its public form, and another address under a kept row's name
    extra = [{"name": "severed", "url": "https://severed.example.invalid", "public_url": "https://severed.example.invalid"},
             {"name": "untyped", "url": "https://untyped.example.invalid:9443", "public_url": ""},
             {"name": "late", "url": "https://late-mirror.example.invalid:8443",
              "public_url": "https://late-mirror.example.invalid"}]
    kept = _served(monkeypatch, rows, {BTD}, extra)
    assert sorted(kept) == sorted(["https://member.example.invalid:8443", "https://op.example.invalid:8443",
                                   "https://pframe.example.invalid:8443", "https://learned.example.invalid:8443",
                                   "https://late.example.invalid:8443", "https://late-mirror.example.invalid:8443",
                                   "https://twin-member.example.invalid:8443"])


def test_without_a_treaty_the_served_trusted_list_withholds_no_card_of_another_network(monkeypatch):
    rows = [_row("member", "frame", "licensed", GTD), _row("untyped", "frame", "licensed", BTD),
            _row("learned", "discovered", None, "third.example.com"), _row("severed", "partner", "unlicensed", BTD)]
    kept = _served(monkeypatch, rows, set())
    assert sorted(kept) == sorted(["https://member.example.invalid:8443", "https://untyped.example.invalid:8443",
                                   "https://learned.example.invalid:8443"])


def test_the_drift_monitor_reads_a_partner_rows_bundle_as_it_reads_a_frames():
    from agentvault_registry.background_tasks import license_drift_monitor as dm
    row = types.SimpleNamespace(peer_type="partner", status="ACTIVE", name="pframe", trust_domain=BFTD)
    assert dm.detect_drift_for_frame(row, spire_has_federation=True, spire_has_bundle=False,
                                     bundle_expires_in_seconds=None) == [dm.DRIFT_TYPE_FRAME_BUNDLE_STALE]
    assert dm.detect_drift_for_frame(row, spire_has_federation=True, spire_has_bundle=True,
                                     bundle_expires_in_seconds=-3600.0) == [dm.DRIFT_TYPE_FRAME_BUNDLE_EXPIRED]
    row.status = "INACTIVE"
    assert dm.detect_drift_for_frame(row, spire_has_federation=False, spire_has_bundle=False,
                                     bundle_expires_in_seconds=None) == []


def test_the_partners_page_is_a_mainframe_route_and_the_carried_lists_are_capped_where_senders_cap_them():
    import pydantic
    from agentvault_registry.core.mainframe_gate import require_mainframe_only
    from agentvault_registry.routers import federation_licence as rfl
    from agentvault_registry.routers import frame_invitations as rfi
    (route,) = [r for r in rfl.router.routes if getattr(r, "path", "") == "/api/v1/admin/federation/partners"]
    assert require_mainframe_only in [d.dependency for d in route.dependencies]
    over = "x" * (fl.ROOT_LIST_CARRY_MAX + 1)
    for model, field in ((rfi.FrameInvitationCreateLicensed, "licence_root_list"),
                         (rfi.FrameInvitationFinalizeLicensed, "approver_licence_root_list")):
        assert model.model_fields[field].metadata[0].max_length == fl.ROOT_LIST_CARRY_MAX
        with pytest.raises(pydantic.ValidationError):
            model.model_validate({field: over})


DIRECT = [_row("frame-x", "frame", "licensed", base_url="https://frame-x.example.invalid:8443"),
          _row("pframe", "partner", "partner", base_url=f"https://{BFTD}:8443", td=BFTD)]
NOT_WALKED = {"partners-partner", "pframe-again", "pframe-by-domain", "typed"}


@pytest.fixture
def federation(monkeypatch):
    """The two direct peers' listings: frame-x lists a far registry and three entries that name the partner (its address,
    its trust domain, its type); the partner lists its own partner. Returns the hosts whose listing was crawled."""
    from agentvault_registry import es_ssl_helper
    from agentvault_registry.background_tasks import leader
    from agentvault_registry.routers import agent_locations as al
    crawled = []

    def handler(request: httpx.Request) -> httpx.Response:
        # the guarded client (a registry a peer lists, V0688 87-FU2) connects to the address its name resolved to and keeps the name in Host
        host = (request.headers.get("host") or request.url.host).rsplit(":", 1)[0]
        if request.url.path == "/api/v1/federation/peers/":
            crawled.append(host)
            if host == "frame-x.example.invalid":
                return httpx.Response(200, json={"items": [
                    {"name": "far-z", "base_url": "https://far-z.example.com"},
                    {"name": "pframe-again", "base_url": f"https://{BFTD}:8443"},
                    {"name": "pframe-by-domain", "base_url": "https://elsewhere.example.invalid", "trust_domain": BFTD},
                    {"name": "typed", "base_url": "https://typed.example.invalid", "peer_type": "partner"}]})
            if host == BFTD:
                return httpx.Response(200, json={"items": [{"name": "partners-partner", "base_url": "https://c.example.com"}]})
            return httpx.Response(200, json={"items": []})
        return httpx.Response(404)
    real = httpx.AsyncClient

    class _Mock(real):
        def __init__(self, *a, **kw):
            kw.pop("verify", None)
            kw["transport"] = kw.get("transport") or httpx.MockTransport(handler)
            super().__init__(*a, **kw)

    async def _no_redis():
        return None
    monkeypatch.setattr(httpx, "AsyncClient", _Mock)
    monkeypatch.setattr(peer_reader, "client", fakes.stand_in(handler))
    monkeypatch.setattr(es_ssl_helper, "get_httpx_verify", lambda: True)
    monkeypatch.setattr(leader, "get_redis", _no_redis)
    monkeypatch.setattr(al, "_get_host_public_ip", lambda: "")
    monkeypatch.setattr(al, "_trusted_cache", {})
    names = {"far-z.example.com": "93.184.216.34", "c.example.com": "93.184.216.35"}

    def getaddrinfo(host, port, *a, **k):
        if host not in names:
            raise socket.gaierror(socket.EAI_NONAME, "no such host")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (names[host], port))]
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    return crawled


def test_the_trusted_walk_lists_a_partner_row_and_never_walks_through_it(federation):
    from agentvault_registry.routers import agent_locations as al

    class _Db:
        async def execute(self, stmt):
            return _Result(DIRECT)
    names = {r["name"] for r in _run(al._run_bfs_and_union(_Db()))}
    assert BFTD not in federation and "frame-x.example.invalid" in federation and "far-z.example.com" in federation
    assert "pframe" in names and "far-z" in names
    assert not names & NOT_WALKED


def test_the_topology_shows_a_partner_row_and_never_walks_through_it(federation, monkeypatch):
    from agentvault_registry import database, main

    class _Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def execute(self, stmt, *a, **k):
            cols = [c.get("name") for c in getattr(stmt, "column_descriptions", [])]
            return _Result(DIRECT if cols == ["PeerRegistry"] else [])

        def add(self, *_a):
            pass

        async def commit(self):
            pass

        async def rollback(self):
            pass

        async def flush(self):
            pass
    monkeypatch.setattr(database, "AsyncSessionLocal", lambda: _Session())

    async def _get():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.create_app()), base_url="http://t") as c:
            return await c.get("/api/v1/public/topology")
    r = _run(_get())
    assert r.status_code == 200, r.text[:300]
    regs = {x.get("domain"): x for x in r.json()["registries"]}
    assert BFTD not in federation and "frame-x.example.invalid" in federation
    assert regs[BFTD]["hopDepth"] == 1 and "far-z.example.com" in regs           # shown; the walk goes on elsewhere
    assert not {x.get("name") for x in regs.values()} & NOT_WALKED
    assert not {"c.example.com", "elsewhere.example.invalid", "typed.example.invalid"} & set(regs)


# ---------------------------------------------------------------------------------------------------------------------
# the readers that do not cross roots, and the reports
# ---------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("mode", ["off", "observe", "enforce"])
def test_a_code_passport_or_audit_lane_refuses_a_frame_of_a_partner_root_in_every_mode(mode):
    from agentvault_registry.services.code_passport import bind_home
    spiffe = f"spiffe://{BFTD}/registry/pframe"
    for row in (("pframe", "partner", "ACTIVE", BFTD, "partner"), ("pframe", "frame", "ACTIVE", BFTD, "partner")):
        bound, refusal = bind_home([row], spiffe, "pframe", mode)
        assert bound is None and refusal[:2] == (403, "partner_root"), (row, refusal)
    bound, refusal = bind_home([("o", "frame", "ACTIVE", OTD, "licensed")], f"spiffe://{OTD}/registry/o", "o", mode)
    assert refusal is None and bound["name"] == "o"


def test_an_audit_grant_names_no_auditor_on_a_frame_of_a_partner_root(monkeypatch):
    from agentvault_registry.services import audit_grants as ag
    from agentvault_registry.services import peer_identity
    peer = {}

    async def _peer_for_name(_db, _name):
        return peer["row"]
    monkeypatch.setattr(peer_identity, "peer_for_name", _peer_for_name)

    async def _no_sibling(_db, _td):                                   # V0686 86-AG: no row of the same trust domain holds a partner row
        return False
    monkeypatch.setattr(ag, "_td_holds_partner_row", _no_sibling)
    body = {"grantee_remote_registry": "pframe", "grantee_remote_identity": "auditor-7"}
    for row in (_row("pframe", "partner", "partner", td=BFTD), _row("pframe", "frame", "partner", td=BFTD)):
        peer["row"] = row
        with pytest.raises(ag.AuditRefusal) as e:
            _run(ag._remote_grantee(None, body))
        assert (e.value.status, e.value.code) == (403, "partner_root")
    peer["row"] = _row("o", "frame", "licensed", td=OTD)
    assert _run(ag._remote_grantee(None, {**body, "grantee_remote_registry": "o"})) == ("o", OTD, "auditor-7")


def test_the_licence_report_reads_a_partner_verdict_as_ok_or_soon():
    from agentvault_registry.services import compliance_checks as cc
    from agentvault_registry.services.compliance_check_licence import LicenceCheck
    now = dt.datetime(2027, 1, 1, tzinfo=dt.timezone.utc)
    s = cc.Subject("peer", "1", "pframe")
    far, near = now + dt.timedelta(days=300), now + dt.timedelta(days=2)
    r = LicenceCheck()._judge(s, "partner", None, now, far, now, {"state": "partner"}, "the licence cycle", what="w")
    assert r.state == "ok" and r.saw["state"] == "partner" and "partner root" in r.saw["treaty"]
    assert LicenceCheck()._judge(s, "partner", None, now, near, now, {}, "src", what="w").state == "soon"
    assert LicenceCheck()._judge(s, "revoked", None, now, far, now, {}, "src", what="w").state == "drift"


def test_the_audit_grant_report_reads_a_partner_home_as_drift(monkeypatch):
    from agentvault_registry.services import compliance_checks as cc
    from agentvault_registry.services.compliance_check_audit_grants import AuditGrantsCheck
    now = dt.datetime.now(dt.timezone.utc)
    grant = types.SimpleNamespace(revoked_at=None, expires_at=now + dt.timedelta(days=30), grantee_remote_registry="pframe",
                                  grantee_remote_trust_domain=BFTD)
    home = {}

    class _Db:
        async def get(self, _model, _ident):
            return grant

        async def execute(self, _stmt):
            return _Result([home["row"]])
    monkeypatch.delenv("FEDERATION_LICENCE_MODE", raising=False)
    for row in (_row("pframe", "partner", "partner", td=BFTD), _row("pframe", "frame", "partner", td=BFTD)):
        home["row"] = row
        r = _run(AuditGrantsCheck().read(_Db(), cc.Subject("grant", "1", "g")))
        assert r.state == "drift" and "partner root" in r.saw["change"], r
    home["row"] = _row("pframe", "frame", "licensed", td=BFTD)
    home["row"].card_signature_verified = True
    r = _run(AuditGrantsCheck().read(_Db(), cc.Subject("grant", "1", "g")))
    assert r.state == "ok", r                                       # control: a member home reads ok, as before
