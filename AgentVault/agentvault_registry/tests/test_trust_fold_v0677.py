"""V0677 77-R3 (order gwo_9721f09ddf363895fc13df9b; DESIGN_2026-11-25_INHOUSE_WORK.md, part R3): trust folds work for others only.

TRUST_FOLD_MODE (off unless set) decides which settled work feeds the trust graph, through one gate (services/guild_reputation.fold_if_scored):
off folds every piece of work, as before V0677; on folds only work for others: an order or a contract whose recorded relation
(services/related_party.py, recorded at the award or the accept) is unrelated, and a travel credential whose host signed that relation into
it. In-house work and work whose other side's owner was not stated is stored and shown as before, and never scored (the design's decision 2).

  - the switch's words, and the public registry-config states it from the same function the gate reads;
  - the rule: under on only `unrelated` is scored; same_developer, same_organization, not_stated and no recorded relation are held;
  - each of the six folds goes through the one gate (no direct call of the edge writer is left anywhere), and each settle's verified event
    says what the gate did under on and carries nothing new under off;
  - the settle, a contract's completion and the home's receipt of a travel credential fold or hold by the rule, and refuse nothing; the home
    reads the relation from the SIGNED claim only;
  - a workflow's min_proven_orders counts work for others under on, every settled order under off (one rule, as SQL);
  - the contribution the replay reads back from the books is exactly what the edge writer adds; the replay module imports no money path
    and writes only the trust edges, the orders' own logs and the credentials' mark.
Red before: guild_reputation has no fold_if_scored, no module trust_replay, registry-config names no trust_fold_mode.
"""
from __future__ import annotations

import ast
import asyncio
import pathlib
import re
from decimal import Decimal

import pytest

from agentvault_registry.routers import guild as G
from agentvault_registry.services import guild_receipt_v2 as v2
from agentvault_registry.services import guild_reputation as gr

SRC = pathlib.Path(G.__file__).resolve().parents[1]
REMOTE_POSTER, WORKER, PAYEE = "did:theprotocol:host.example:poster", "did:theprotocol:home:worker", "did:theprotocol:home:treasury"
SALT = "5a" * 32     # 78-CF: the salt a host's version 2 claim commits to its relation with


@pytest.fixture(autouse=True)
def _no_funds_holds(monkeypatch):
    # V0683 83-FF: a payout asks the funds holds in every mode; the stand-in session holds no hold table, and no hold
    # binds anyone here (the holds' own tests: test_funds_hold_*_db.py)
    from tests._doubles import no_funds_holds
    no_funds_holds(monkeypatch)


def run(c):
    return asyncio.run(c)


# ── the switch ───────────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("value,want", [(None, "off"), ("", "off"), ("off", "off"), ("true", "off"), ("enforce", "off"), ("shadow", "off"),
                                        ("on", "on"), ("ON", "on"), (" on ", "on")])
def test_the_switch_is_off_unless_set_to_on(monkeypatch, value, want):
    if value is None:
        monkeypatch.delenv("TRUST_FOLD_MODE", raising=False)
    else:
        monkeypatch.setenv("TRUST_FOLD_MODE", value)
    assert gr.fold_mode() == want


@pytest.fixture
def registry_config(monkeypatch):
    from agentvault_registry import main as M
    from agentvault_registry.core import federation_view as fv

    async def no_manifest():
        return None
    monkeypatch.setattr(fv, "manifest_now", no_manifest)
    route = next(r for r in M.app.routes if getattr(r, "path", "") == "/api/v1/public/registry-config")
    return lambda: asyncio.run(route.endpoint())


@pytest.mark.parametrize("value,want", [(None, "off"), ("shadow", "off"), ("on", "on")])
def test_registry_config_states_the_switch_from_the_gates_own_function(registry_config, monkeypatch, value, want):
    if value is None:
        monkeypatch.delenv("TRUST_FOLD_MODE", raising=False)
    else:
        monkeypatch.setenv("TRUST_FOLD_MODE", value)
    assert registry_config()["trust_fold_mode"] == want == gr.fold_mode()


# ── the rule ─────────────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("relation", ["same_developer", "same_organization", "not_stated", None, "", "UNRELATED", "unrelated ", "related"])
def test_under_on_only_work_for_others_is_scored(monkeypatch, relation):
    monkeypatch.setenv("TRUST_FOLD_MODE", "on")
    assert gr.scored(relation) is False, relation
    assert gr.scored("unrelated") is True


@pytest.mark.parametrize("relation", ["same_developer", "same_organization", "not_stated", None, "unrelated"])
def test_under_off_all_work_is_scored_as_before(monkeypatch, relation):
    monkeypatch.delenv("TRUST_FOLD_MODE", raising=False)
    assert gr.scored(relation) is True


# ── the contribution the replay reads back is what the edge writer adds ──────────────────────────────────────────────────

class _Capture:
    def __init__(self):
        self.calls = []

    async def execute(self, stmt, params=None):
        self.calls.append((" ".join(str(stmt).split()), dict(params or {})))


@pytest.mark.parametrize("stars,volume", [(1, 12.5), (2, 0.1), (3, 3.0), (4, 7.5), (5, 0.0), (0, 1.0), (9, 2.0), ("4", 120.0),
                                          (5, 123456789.12345679)])
def test_the_contribution_is_exactly_what_the_edge_writer_adds(stars, volume):
    db = _Capture()
    run(gr.fold_work_reputation(db, "did:a:poster", "did:a:worker", stars, volume))
    (sql, p), = db.calls
    assert sql.startswith("INSERT INTO local_trust_scores")
    c = gr.contribution(stars, volume)
    assert (p["sat"], p["unsat"], p["lt"], p["vol"]) == (c.satisfactory, c.unsatisfactory, c.local_trust, c.volume)
    assert isinstance(c.volume, Decimal) and c.stars == max(1, min(5, int(stars)))


@pytest.mark.parametrize("stars,want", [(1, (0, 1, 0.0)), (2, (0, 1, 0.25)), (3, (1, 0, 0.5)), (4, (1, 0, 0.75)), (5, (1, 0, 1.0))])
def test_the_edge_writers_arithmetic_is_the_one_it_always_had(stars, want):
    """3 stars or more is one satisfactory interaction, fewer one unsatisfactory, local_trust (stars - 1) / 4: the values test_guild.py's
    mirror pins, read here from the one function the fold and the replay share."""
    c = gr.contribution(stars, "2.5")
    assert (c.satisfactory, c.unsatisfactory, c.local_trust) == want and c.volume == Decimal("2.5")


@pytest.mark.parametrize("stars", [None, "five", ""])
def test_stars_that_do_not_read_as_a_number_fold_nothing_and_contribute_nothing(stars):
    db = _Capture()
    run(gr.fold_work_reputation(db, "did:a:poster", "did:a:worker", stars, 1.0))
    assert db.calls == [] and gr.contribution(stars, 1.0) is None


# ── the six folds go through one gate ────────────────────────────────────────────────────────────────────────────────────

def _calls(path, name):
    tree = ast.parse(path.read_text())
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call) and name in (getattr(n.func, "attr", None), getattr(n.func, "id", None))]


def test_every_fold_goes_through_the_one_gate():
    guild_py, settle_py = SRC / "routers" / "guild.py", SRC / "services" / "contract_settlement.py"
    assert len(_calls(guild_py, "fold_if_scored")) == 5, "the four settles and the home's receipt of a travel credential"
    assert len(_calls(settle_py, "fold_if_scored")) == 1, "a contract's completion"
    writers = sorted(str(p.relative_to(SRC)) for p in SRC.rglob("*.py")
                     if "static" not in p.parts and _calls(p, "fold_work_reputation"))
    assert writers == ["services/guild_reputation.py"], f"the edge writer is called only by the gate: {writers}"


def test_each_settles_verified_event_carries_the_gates_note():
    """In every function of routers/guild.py that settles and folds, the `verified` event's payload splats the gate's note: what the gate
    did, under on (the replay reads it back from the order's own log)."""
    tree = ast.parse((SRC / "routers" / "guild.py").read_text())
    settles = []
    for fn in ast.walk(tree):
        if not isinstance(fn, ast.AsyncFunctionDef) or fn.name == "receive_work_credential":
            continue
        if not [n for n in ast.walk(fn) if isinstance(n, ast.Call) and getattr(n.func, "attr", None) == "fold_if_scored"]:
            continue
        settles.append(fn.name)
        verified = [n for n in ast.walk(fn) if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "_audit"
                    and any(isinstance(a, ast.Constant) and a.value == "verified" for a in n.args)]
        assert len(verified) == 1, fn.name
        payload = verified[0].args[-1]
        assert isinstance(payload, ast.Dict) and any(
            k is None and isinstance(v, ast.Call) and getattr(v.func, "attr", None) == "note" for k, v in zip(payload.keys, payload.values)), fn.name
    assert sorted(settles) == ["_auto_settle_eval_bounty", "_auto_settle_eval_bounty_xreg", "_settle_paid", "settle_submitted_order"], settles


# ── the settle folds or holds by the rule, and refuses nothing ───────────────────────────────────────────────────────────

ORDER = {"id": "gwo_1", "status": "submitted", "bounty": "50", "poster_did": "did:a:poster", "worker_did": "did:a:worker", "payee_did": None,
         "payee_org_id": None, "worker_home_registry": None, "title": "Code change: x", "currency": "ECU", "fee_bps": 100, "party_relation": None}


class _Res:
    rowcount = 1

    def scalar(self):
        return None      # the order has no record of a passed test


class _Db:
    async def execute(self, stmt, params=None):
        return _Res()

    async def commit(self):
        return None


@pytest.fixture
def settle(monkeypatch):
    log, state = [], {"order": dict(ORDER)}

    async def load(db, oid):
        return dict(state["order"])

    async def next_seq(db, oid):
        return 1

    async def audit(db, oid, seq, etype, actor, payload):
        log.append(("event", etype, dict(payload or {})))

    async def payout(db, payee, amount, oid, *, ask_first=False):
        log.append(("payout", payee))

    async def nothing(*a, **k):
        return None

    async def fold(db, poster, worker, stars, volume):
        log.append(("fold", poster, worker, stars, volume))

    monkeypatch.setattr(G, "_load", load)
    monkeypatch.setattr(G, "_next_seq", next_seq)
    monkeypatch.setattr(G, "_audit", audit)
    monkeypatch.setattr(G, "_payout_with_royalty", payout)
    monkeypatch.setattr(G, "_resolve_worker_stake", nothing)
    monkeypatch.setattr(gr, "fold_work_reputation", fold)
    monkeypatch.setattr(gr, "issue_work_credential", nothing)
    monkeypatch.setattr(G.guild_contract_mirror, "sync_from_order", nothing)
    monkeypatch.setattr(G, "_tr_touch", nothing)
    monkeypatch.setattr(G, "_emit", lambda *a, **k: None)
    monkeypatch.setattr(G, "_guild_webhook", lambda *a, **k: None)
    return log, state


def _verified(log):
    return next(e[2] for e in log if e[:2] == ("event", "verified"))


@pytest.mark.parametrize("relation", ["same_developer", "same_organization", "not_stated", None])
def test_under_on_a_settle_of_in_house_or_not_stated_work_is_paid_folds_nothing_and_says_so(settle, monkeypatch, relation):
    monkeypatch.setenv("TRUST_FOLD_MODE", "on")
    log, state = settle
    state["order"]["party_relation"] = relation
    out = run(G.settle_submitted_order(_Db(), "gwo_1", actor="code-change:cc_1", via="governed_code"))
    assert out["status"] == "settled" and ("payout", "did:a:worker") in log, "the work is paid and settled as before: nothing is refused"
    assert [e for e in log if e[0] == "fold"] == []
    assert _verified(log) == {"stars": 5, "auto": "governed_code", "trust": "held", "relation": relation}


def test_under_on_a_settle_of_work_for_others_folds_and_says_so(settle, monkeypatch):
    monkeypatch.setenv("TRUST_FOLD_MODE", "on")
    log, state = settle
    state["order"]["party_relation"] = "unrelated"
    run(G.settle_submitted_order(_Db(), "gwo_1", actor="code-change:cc_1", via="governed_code"))
    assert ("fold", "did:a:poster", "did:a:worker", 5, 50.0) in log
    assert _verified(log) == {"stars": 5, "auto": "governed_code", "trust": "folded", "relation": "unrelated"}


@pytest.mark.parametrize("relation", ["same_developer", None, "unrelated"])
def test_under_off_every_settle_folds_and_its_event_is_as_before(settle, monkeypatch, relation):
    monkeypatch.delenv("TRUST_FOLD_MODE", raising=False)
    log, state = settle
    state["order"]["party_relation"] = relation
    run(G.settle_submitted_order(_Db(), "gwo_1", actor="code-change:cc_1", via="governed_code"))
    assert ("fold", "did:a:poster", "did:a:worker", 5, 50.0) in log
    assert _verified(log) == {"stars": 5, "auto": "governed_code"}, "nothing new on the event under off"


def test_the_firm_is_the_edge_the_gate_folds_to(settle, monkeypatch):
    monkeypatch.setenv("TRUST_FOLD_MODE", "on")
    log, state = settle
    state["order"].update(party_relation="unrelated", payee_did="did:a:firm-treasury", payee_org_id="org-f")
    run(G.settle_submitted_order(_Db(), "gwo_1", actor="code-change:cc_1", via="governed_code"))
    assert ("fold", "did:a:poster", "did:a:firm-treasury", 5, 50.0) in log


# ── the poster's verify and the two objective settles fold or hold by the order's own relation (the review's finding 1) ─────
# `_verify` is the path most settled work takes; the eval-bounty settles and their cross-registry twin are the objective ones. Each must hand the
# gate the relation recorded at the award, never a word of its own: a settle that passed "unrelated" would score in-house work.

class _Poster:
    did = "did:a:poster"


@pytest.fixture
def three_settles(settle, monkeypatch):
    from agentvault_registry.background_tasks import push_notify
    from agentvault_registry.services import acceptance, exchange_service

    async def nothing(*a, **k):
        return None

    async def no_owners(*a, **k):
        return 0
    monkeypatch.setenv("GUILD_ENABLED", "true")
    monkeypatch.setattr(acceptance, "settlement_gate", nothing)
    monkeypatch.setattr(push_notify, "notify_agent_owners", no_owners)
    monkeypatch.setattr(exchange_service, "_add_gateway_credit", nothing)
    monkeypatch.setattr(G.guild_escrow, "escrow_payout", nothing)
    monkeypatch.setattr(G, "_ship_guild_notice", lambda *a, **k: None)
    log, state = settle

    def call(path):
        o = dict(state["order"])
        if path == "_verify":
            return run(G._verify("gwo_1", G.VerifyIn(accept=True, stars=4), None, _Poster(), _Db()))
        if path == "_auto_settle_eval_bounty":
            return run(G._auto_settle_eval_bounty(_Db(), o, "gwo_1", actor_did="did:a:poster", score=0.9))
        state["order"]["worker_home_registry"] = o["worker_home_registry"] = "https://home.example"
        return run(G._auto_settle_eval_bounty_xreg(_Db(), o, "gwo_1", actor_did="did:a:poster", score=0.9))
    return log, state, call


THREE = ["_verify", "_auto_settle_eval_bounty", "_auto_settle_eval_bounty_xreg"]
STARS = {"_verify": 4, "_auto_settle_eval_bounty": 5, "_auto_settle_eval_bounty_xreg": 5}


@pytest.mark.parametrize("path", THREE)
@pytest.mark.parametrize("relation", ["same_developer", "same_organization", "not_stated", None])
def test_under_on_the_verify_and_the_objective_settles_hold_in_house_and_not_stated_work(three_settles, monkeypatch, path, relation):
    monkeypatch.setenv("TRUST_FOLD_MODE", "on")
    log, state, call = three_settles
    state["order"]["party_relation"] = relation
    out = call(path)
    assert out["status"] == "settled", "paid and settled as before: nothing is refused"
    assert [e for e in log if e[0] == "fold"] == [], f"{path} scored {relation!r} work"
    v = _verified(log)
    assert (v["stars"], v["trust"], v["relation"]) == (STARS[path], "held", relation), v


@pytest.mark.parametrize("path", THREE)
def test_under_on_the_verify_and_the_objective_settles_fold_work_for_others(three_settles, monkeypatch, path):
    monkeypatch.setenv("TRUST_FOLD_MODE", "on")
    log, state, call = three_settles
    state["order"]["party_relation"] = "unrelated"
    call(path)
    assert [e for e in log if e[0] == "fold"] == [("fold", "did:a:poster", "did:a:worker", STARS[path], 50.0)]
    v = _verified(log)
    assert (v["trust"], v["relation"]) == ("folded", "unrelated"), v


@pytest.mark.parametrize("path", THREE)
def test_under_off_the_verify_and_the_objective_settles_fold_as_before_and_add_nothing_to_the_event(three_settles, monkeypatch, path):
    monkeypatch.delenv("TRUST_FOLD_MODE", raising=False)
    log, state, call = three_settles
    state["order"]["party_relation"] = "same_developer"
    call(path)
    assert [e for e in log if e[0] == "fold"] == [("fold", "did:a:poster", "did:a:worker", STARS[path], 50.0)]
    assert not {"trust", "relation"} & set(_verified(log)), "nothing new on the event under off"


def test_every_gate_call_is_handed_the_recorded_or_signed_relation_never_a_word_of_its_own():
    """The relation argument of each fold_if_scored call, read from the source: the four settles the order's own `party_relation` (recorded
    at the award), the home's receipt the signed claim's, a contract's completion the contract's own (recorded at the accept)."""
    def relation_args(path):
        out = {}
        for fn in ast.walk(ast.parse(path.read_text())):
            if isinstance(fn, ast.AsyncFunctionDef):
                for n in ast.walk(fn):
                    if isinstance(n, ast.Call) and getattr(n.func, "attr", None) == "fold_if_scored":
                        out.setdefault(fn.name, []).append(ast.unparse(n.args[1]))
        return out
    assert relation_args(SRC / "routers" / "guild.py") == {
        "_auto_settle_eval_bounty": ["o.get('party_relation')"], "_auto_settle_eval_bounty_xreg": ["o.get('party_relation')"],
        "settle_submitted_order": ["o.get('party_relation')"], "_settle_paid": ["o.get('party_relation')"],
        "receive_work_credential": ["guild_reputation.credential_relation(body.credential, body.relation_opening)"]}
    assert relation_args(SRC / "services" / "contract_settlement.py") == {"_on_completed": ["c.get('party_relation')"]}


# ── a contract's completion ──────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("mode,relation,folds", [("on", "same_developer", False), ("on", "same_organization", False), ("on", "not_stated", False),
                                                 ("on", None, False), ("on", "unrelated", True), ("off", "same_developer", True),
                                                 ("off", None, True)])
def test_a_contracts_completion_folds_by_the_rule(monkeypatch, mode, relation, folds):
    from agentvault_registry.services import contract_settlement as cs
    monkeypatch.setenv("TRUST_FOLD_MODE", mode)
    seen = []

    async def fold(db, poster, worker, stars, volume):
        seen.append((poster, worker, stars, volume))
    monkeypatch.setattr(gr, "fold_work_reputation", fold)
    c = {"id": "ctr_1", "client_did": "did:a:client", "provider_did": "did:a:provider", "payee_did": None, "total_amount": Decimal("5"),
         "party_relation": relation}
    class _Db:                                   # V0689 89-CS: the completion commits its own fold
        commits = 0

        async def commit(self):
            self.commits += 1
    db = _Db()
    run(cs._on_completed(db, c, actor_did="did:a:client", stars=4))
    assert seen == ([("did:a:client", "did:a:provider", 4, 5.0)] if folds else [])
    assert db.commits == 1
    seen.clear()
    run(cs._on_completed(db, c, actor_did="did:a:client", stars=None))
    assert (seen, db.commits) == ([], 1), "V0689 89-CS: a release without stars rates nothing"


# ── the home's receipt of a travel credential ────────────────────────────────────────────────────────────────────────────

class _Scalar:
    def __init__(self, v, rowcount=1):
        self.v, self.rowcount = v, rowcount

    def scalar(self):
        return self.v

    def all(self):   # a read of rows this home holds none of (77-A5's held-already read: no earlier copy of the delivery)
        return [] if self.v is None else [self.v]


class _HomeDb:
    def __init__(self, payee_here=True):
        self.sql, self.payee_here = [], payee_here

    async def execute(self, stmt, params=None):
        s = " ".join(str(stmt).split())
        self.sql.append((s, dict(params or {})))
        if s.startswith("SELECT 1 FROM agents WHERE did=:d"):
            return _Scalar(1 if (params["d"] != PAYEE or self.payee_here) else None)
        return _Scalar(None)

    async def commit(self):
        return None


@pytest.fixture
def home(monkeypatch):
    monkeypatch.setenv("GUILD_ENABLED", "true")
    from agentvault_registry.services import attestation_signer

    async def pubkey(db, host, expect_pubkey_id=None, route=None):
        return {"pubkey_id": "k1", "pubkey_b64": "x"}
    monkeypatch.setattr(G, "_fetch_peer_pubkey", pubkey)
    monkeypatch.setattr(attestation_signer, "verify_bundle_signature", lambda bundle, issuer_pubkey_b64=None: (True, ""))
    seen = []

    async def fold(db, poster, worker, stars, volume):
        seen.append(("fold", poster, worker, stars, volume))
    monkeypatch.setattr(gr, "fold_work_reputation", fold)
    monkeypatch.setattr(G, "_emit", lambda *a, **k: seen.append(("emit", a[0])))
    return seen


def _body(**claim):
    rel = claim.pop("party_relation", None)
    req = dict(order_id="gwo_h1", host_registry="https://host.example/", worker_did=WORKER, poster_did=REMOTE_POSTER, stars=4,
               bounty="6.0000000000", currency="ACU", payee_did=claim.get("payee_did"))
    # an honest host signs the delivery its request names, from one order row (77-A5: services/guild_receipt_v2.travel_problem refuses a
    # claim that names another delivery or states another payee)
    signed = {k: req[k] for k in ("order_id", "worker_did", "poster_did", "stars", "bounty", "currency")}
    cred = {"kind": "guild.work_credential.v1", "signature_pubkey_id": "k1", **signed, **claim}
    opening = None
    if rel is not None:   # 78-CF: a host that judged the relation commits to it in a version 2 claim and sends its opening beside it
        opening = {"party_relation": rel, "party_relation_because": None, "salt": SALT}
        cred = {**cred, "kind": "guild.work_credential.v2", "acceptance": None, "party_relation_commitment": v2.commitment_of(opening)}
    return G.TravelCredentialIn(**req, credential=cred, relation_opening=opening)


def _marks(db):
    return [p for s, p in db.sql if s.startswith("UPDATE guild_travel_credentials SET trust_fold")]


def test_under_on_the_home_stores_a_credential_that_states_no_relation_shows_it_and_scores_nothing(home, monkeypatch):
    monkeypatch.setenv("TRUST_FOLD_MODE", "on")
    db = _HomeDb()
    out = run(G.receive_work_credential(_body(), db, "spiffe://host.example/registry"))
    assert out["ok"] is True and out["verified"] is True and out["folded"] is False
    assert [s for s, _ in db.sql if s.startswith("INSERT INTO guild_travel_credentials")], "stored, as before (the record shows it)"
    assert [x for x in home if x[0] == "fold"] == []
    assert ("emit", "GuildCredentialReceived") in home, "its receipt is still told to the ledger"
    assert _marks(db) == [{"t": "held", "h": "https://host.example", "o": "gwo_h1"}]


def test_under_on_a_credential_whose_host_signed_unrelated_into_it_folds_to_the_payee_it_names(home, monkeypatch):
    monkeypatch.setenv("TRUST_FOLD_MODE", "on")
    db = _HomeDb()
    out = run(G.receive_work_credential(_body(party_relation="unrelated", payee_did=PAYEE), db, "spiffe://host.example/registry"))
    assert out["folded"] is True
    assert [x for x in home if x[0] == "fold"] == [("fold", REMOTE_POSTER, PAYEE, 4, 6.0)]
    assert _marks(db) == [{"t": "folded", "h": "https://host.example", "o": "gwo_h1"}]


def test_the_home_reads_the_relation_from_the_opening_the_signed_claim_commits_to():
    """78-CF: a host commits to the relation in the signed claim and sends the opening beside it; the home reads the relation only from an
    opening that opens that commitment (guild_receipt_v2.opened_relation), never from a word of the claim or of the payload on its own."""
    opening = {"party_relation": "unrelated", "party_relation_because": None, "salt": SALT}
    claim = {"kind": "guild.work_credential.v2", "acceptance": None, "party_relation_commitment": v2.commitment_of(opening)}
    assert gr.credential_relation(claim, opening) == "unrelated"
    assert gr.credential_relation(claim) is None, "no opening: not stated"
    assert gr.credential_relation(claim, {**opening, "party_relation": "same_developer"}) is None, "an opening of another relation"
    assert gr.credential_relation({"party_relation": "unrelated"}) is None, "a word in the claim, committed to nothing"
    assert gr.credential_relation({}) is None and gr.credential_relation(None) is None
    fn = next(n for n in ast.walk(ast.parse((SRC / "routers" / "guild.py").read_text()))
              if isinstance(n, ast.AsyncFunctionDef) and n.name == "receive_work_credential")
    reads = [[ast.unparse(a) for a in n.args] for n in ast.walk(fn)
             if isinstance(n, ast.Call) and getattr(n.func, "attr", None) == "credential_relation"]
    assert reads == [["body.credential", "body.relation_opening"]], "the signed claim (verified above) and the opening it commits to"


def test_under_off_the_home_folds_every_first_delivery_and_writes_no_mark(home, monkeypatch):
    monkeypatch.delenv("TRUST_FOLD_MODE", raising=False)
    db = _HomeDb()
    out = run(G.receive_work_credential(_body(), db, "spiffe://host.example/registry"))
    assert out["folded"] is True and [x for x in home if x[0] == "fold"] == [("fold", REMOTE_POSTER, WORKER, 4, 6.0)]
    assert not [s for s, _ in db.sql if "trust_fold" in s], "under off the statements are today's"


# ── a workflow's min_proven_orders ───────────────────────────────────────────────────────────────────────────────────────

class _Rows:
    def __init__(self, rows=None, scalar=None):
        self._rows, self._scalar = rows or [], scalar

    def scalar(self):
        return self._scalar

    def mappings(self):
        return self

    def first(self):
        return self._rows[0] if self._rows else None

    def all(self):
        return self._rows


class _WfDb:
    def __init__(self):
        self.sql = []

    async def execute(self, stmt, params=None):
        s = " ".join(str(stmt).split())
        self.sql.append(s)
        if "count(*)" in s and "GROUP BY" in s:
            return _Rows([{"worker_did": "did:a:bidder", "n": 2}])
        if "count(*)" in s:
            return _Rows(scalar=2)
        if "FROM agents" in s:
            return _Rows([{"did": "did:a:bidder", "reputation_score": None, "organization_id": None, "creator_developer_id": 3,
                           "reputation_bond_status": None}])
        return _Rows()


@pytest.fixture
def wf(monkeypatch):
    from agentvault_registry.services import reputation_bond as rb
    from agentvault_registry.services import workflows as W

    async def not_bonded(db, did):
        return False
    monkeypatch.setattr(rb, "is_bonded_did", not_bonded)
    return W


@pytest.mark.parametrize("mode", ["off", "on"])
def test_min_proven_orders_counts_work_for_others_under_on_and_every_settled_order_under_off(wf, monkeypatch, mode):
    monkeypatch.setenv("TRUST_FOLD_MODE", mode)
    db = _WfDb()
    facts = run(wf._facts(db, "did:a:bidder", None, [], {}, owners={}))
    count, = [s for s in db.sql if "count(*)" in s]
    if mode == "off":
        assert count == "SELECT count(*) FROM guild_work_orders WHERE worker_did=:d AND status='settled'", "today's statement under off"
    else:
        assert count.endswith("AND status='settled' AND party_relation = 'unrelated'"), count
    assert facts["proven_orders"] == 2 and facts["proven_for_others"] is (mode == "on")


def test_the_refusal_says_what_was_counted():
    from agentvault_registry.services import workflow_rules as wr
    rules = {"min_proven_orders": 3}
    assert wr.evaluate(rules, {"proven_orders": 1})[0]["message"] == "1 settled orders, at least 3 needed", "the sentence under off, as before"
    assert wr.evaluate(rules, {"proven_orders": 1, "proven_for_others": True})[0]["message"] == \
        "1 settled orders for others, at least 3 needed"


@pytest.mark.parametrize("mode", ["off", "on"])
def test_the_candidates_list_counts_the_same_way(wf, monkeypatch, mode):
    monkeypatch.setenv("TRUST_FOLD_MODE", mode)

    async def workflow(db, wid):
        return {"owner_did": "did:a:owner", "ruleset": {"min_proven_orders": 1}}

    async def steps(db, wid):
        return [{"step_key": "s1", "ruleset": {}, "order_id": None}]

    async def none(*a, **k):
        return {}
    monkeypatch.setattr(wf, "_load_workflow", workflow)
    monkeypatch.setattr(wf, "_load_steps", steps)
    monkeypatch.setattr(wf, "_orders_of", none)
    monkeypatch.setattr(wf, "_owners_by_step", none)
    db = _WfDb()
    out = run(wf.candidates(db, "wf_1", "s1"))
    count, = [s for s in db.sql if "count(*)" in s]
    assert ("party_relation = 'unrelated'" in count) is (mode == "on"), count
    assert count.endswith("GROUP BY worker_did") and out["passing"] == ["did:a:bidder"]


# ── the replay moves no unit ─────────────────────────────────────────────────────────────────────────────────────────────

def _imports(path):
    mods = set()
    for n in ast.walk(ast.parse(path.read_text())):
        if isinstance(n, ast.Import):
            mods |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            mods.add("." * n.level + (n.module or ""))
    return mods


def test_the_replay_imports_no_money_path_and_writes_only_the_trust_edges_the_orders_logs_and_the_credentials_mark():
    path = SRC / "services" / "trust_replay.py"
    assert _imports(path) <= {"__future__", "dataclasses", "datetime", "decimal", "hashlib", "json", "logging", "typing", "uuid",
                              "sqlalchemy", ".", ".guild_reputation"}, _imports(path)
    # the gate's module, which the replay reads its rule and arithmetic from, imports no money path at its top either
    top = {getattr(n, "module", None) or n.names[0].name for n in ast.parse((SRC / "services" / "guild_reputation.py").read_text()).body
           if isinstance(n, (ast.Import, ast.ImportFrom))}
    assert top <= {"__future__", "logging", "os", "uuid", "sqlalchemy", "decimal", "dataclasses", "typing"}, top
    writes = set(re.findall(r"\b(?:INSERT INTO|UPDATE|DELETE FROM)\s+([a-z_]+)", path.read_text()))
    assert writes == {"local_trust_scores", "guild_order_events", "guild_travel_credentials"}, writes


# ── a mixed row's local_trust: what a fresh computation in time order ends on, where the row says which writer came last ───────────────
# (the review's finding 3; services/trust_replay._mixed_local_trust; the real-Postgres file checks three of these against a fresh computation)

def _src(ref, at, stars, *, folded=True, should=True):
    from agentvault_registry.services import trust_replay as tr
    return tr.Source("order", ref, "did:a:p", "did:a:q", gr.contribution(stars, 1.0), at, folded, should, None)


def _row(sat, unsat, lt):
    return {"satisfactory": sat, "unsatisfactory": unsat, "local_trust": lt}


@pytest.mark.parametrize("case,row,srcs,want", [
    ("only the other writers' evidence is left", _row(2, 0, 0.5), [_src("h", "09", 3, should=False)], (1.0, "counts")),
    ("the Guild wrote last and its latest work is kept", _row(2, 1, 0.25), [_src("h", "02", 5, should=False), _src("k", "03", 2)],
     (0.25, "latest_kept_rating")),
    ("the Guild wrote last but its latest work is held: the other write's place against the kept work is unknown",
     _row(2, 1, 0.0), [_src("k", "08", 3), _src("h", "09", 1, should=False)], (2.0, "order_unknown")),
    ("the Guild wrote last and work added back is later still", _row(2, 0, 0.5), [_src("h", "05", 3, should=False),
                                                                               _src("r", "07", 4, folded=False)], (0.75, "latest_kept_rating")),
    ("another writer wrote last, the kept work all in the row", _row(3, 0, 3.0), [_src("h", "04", 5, should=False), _src("k", "05", 4)],
     (2.0, "counts")),
    ("another writer wrote last but work added back may be later", _row(2, 0, 2.0), [_src("k", "04", 4), _src("r", "07", 4, folded=False)],
     (3.0, "order_unknown")),
    ("another writer wrote last and the row holds no work at all", _row(1, 0, 1.0), [_src("r", "07", 4, folded=False)], (2.0, "order_unknown")),
    ("both formulas give the value", _row(2, 1, 1.0), [_src("h", "02", 2, should=False), _src("k", "03", 5)], (2.0, "order_unknown")),
])
def test_a_mixed_rows_local_trust_ends_on_the_writer_a_fresh_computation_ends_on_or_says_it_cannot_tell(case, row, srcs, want):
    from agentvault_registry.services import trust_replay as tr
    held, kept = [s for s in srcs if s.folded], [s for s in srcs if s.should]
    residual = (row["satisfactory"] - sum(s.c.satisfactory for s in held), row["unsatisfactory"] - sum(s.c.unsatisfactory for s in held))
    sat, unsat = residual[0] + sum(s.c.satisfactory for s in kept), residual[1] + sum(s.c.unsatisfactory for s in kept)
    assert tr._mixed_local_trust(row, held, kept, sat, unsat) == want, case


# V0688 88-WA: this test drives a door with an identity no peer row stands for (or with a stand-in database); the home rule has its own tests
# (test_agent_home_88wa.py, test_agent_home_88wa_db.py, test_agent_home_routes_88wa.py), so here it only counts.
import pytest as _pytest_88wa  # noqa: E402


@_pytest_88wa.fixture(autouse=True)
def _home_rule_in_shadow_88wa(monkeypatch):
    monkeypatch.setenv("AGENT_HOME_MODE", "shadow")
