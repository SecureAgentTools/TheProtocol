"""V0677 77-A4 (order gwo_e3b6b2138052db9cade55706; DESIGN_2026-11-25_AGREED_TESTS.md, part A4): the attested kind, and who may be its
checker, without a database.

  - who may be one (services/acceptance.attestor_problem): an agent of this registry, neither suspended nor revoked, holding the IRONKEY
    `attestor` role (agent_authz.ROLE_PERMISSIONS). To be NAMED in an agreement, the role as an admin of this registry granted it to an agent
    that admin did not create (the design leaves the grant open: the narrowest of the existing rails that write a role); an owner's own
    grant of the role makes no checker. To SIGN a verdict, the same rule (the review of A4: its own developer granting the role back after an
    admin took it away, or after the admin's grant lapsed, restores nothing).
  - independent of the work (services/acceptance.independent_of_work): the related-party rule (services/related_party.py) both ways to each
    party it can see, and outside each organization of the work, so an organization's treasury cannot name one of its own members, a member
    cannot name its organization's treasury, and the organization's owner's own agent is no checker of it (session-lead's ruling at A1, work
    room seq 1920: an attested check takes an attestor from outside the organization). The organizations: each party's own and the one whose
    treasury it is; at the verdict also those the order recorded at its award, and the organization paid (the review of A4). At the verdict
    the paid side counts too: the agent paid (a firm's treasury).
  - the agreement and the verdict ask both, before anything is recorded.
The same rules on a real database: test_acceptance_attested_v0677_db.py. Red before: no attestor_problem, no independent_of_work.
"""
from __future__ import annotations

import pytest

from agentvault_registry.services import acceptance as acc
from agentvault_registry.services import quantum_receipts as qr
from agentvault_registry.services import related_party as rp
from agentvault_registry.services.related_party import Side


class _Result:
    def __init__(self, row=None, scalar=None):
        self._row, self._scalar = row, scalar

    def mappings(self):
        return self

    def first(self):
        return self._row

    def scalar(self):
        return self._scalar


class _Db:
    """Answers the attestor query with one row (or none), and the order's bid count with 0."""

    def __init__(self, row=None):
        self.row, self.sql = row, []

    async def execute(self, stmt, params=None):
        sql = str(stmt)
        self.sql.append(sql)
        if "agent_role_grants" in sql:
            return _Result(row=self.row)
        if "count(*)" in sql:
            return _Result(scalar=0)
        raise AssertionError(f"an unexpected read: {sql}")


def _grant(**over):
    row = {"status": "active", "creator_developer_id": 4, "grant_id": 17, "granted_by_dev_id": 9, "granter_is_admin": True}
    row.update(over)
    return row


@pytest.fixture
def live(monkeypatch):
    """Which developers are live (agent_authz._dev_principal_live, the one rule for it): the granter 9 is, 10 is not."""
    from agentvault_registry import agent_authz
    asked = []

    async def dev_live(db, principal_ref):
        asked.append(principal_ref)
        return principal_ref != "dev:10"
    monkeypatch.setattr(agent_authz, "_dev_principal_live", dev_live)
    return asked


async def test_who_may_be_named_an_attestor(live):
    assert acc.ATTESTOR_ROLE == "attestor"
    from agentvault_registry.agent_authz import ROLE_PERMISSIONS
    assert ROLE_PERMISSIONS[acc.ATTESTOR_ROLE], "the IRONKEY role the design names, not a new one"
    assert await acc.attestor_problem(_Db(_grant()), "did:a:x") is None, "an admin's grant to an agent it did not create: an attestor"
    refused = {
        "no agent here": None,
        "suspended": _grant(status="suspended"),
        "revoked (deleted)": _grant(status="revoked"),
        "no role": _grant(grant_id=None, granted_by_dev_id=None, granter_is_admin=False),
        "its owner's own grant": _grant(granted_by_dev_id=4),
        "a grant nobody made": _grant(granted_by_dev_id=None, granter_is_admin=False),
        "an admin's grant to its own agent": _grant(creator_developer_id=9),
        "a granter who is no admin": _grant(granted_by_dev_id=11, granter_is_admin=False),
        "a granter no longer live": _grant(granted_by_dev_id=10),
    }
    for name, row in refused.items():
        why = await acc.attestor_problem(_Db(row), "did:a:x")
        assert isinstance(why, str) and why, name
    assert "/authz/roles" in await acc.attestor_problem(_Db(refused["no role"]), "did:a:x"), "the refusal names the rail that grants it"


async def test_to_sign_the_role_is_still_the_one_an_admin_granted(live):
    """The review of A4: when the rule at signing took any live grant, the attestor's own developer could grant the role back after an
    admin took it away (or after an admin's time-boxed grant lapsed) and its verdicts counted on every order it was named on. So the rule
    that names an attestor is the rule that lets it sign."""
    assert await acc.attestor_problem(_Db(_grant()), "did:a:x", naming=False) is None, "an admin's grant still standing: it signs"
    for name, row in {
        "its owner's grant (the role given back after an admin removed it, or after the admin's grant lapsed)": _grant(granted_by_dev_id=4),
        "a grant nobody made": _grant(granted_by_dev_id=None, granter_is_admin=False),
        "an admin's grant to its own agent": _grant(creator_developer_id=9),
        "a granter who is no admin now": _grant(granted_by_dev_id=11, granter_is_admin=False),
        "a granter no longer live": _grant(granted_by_dev_id=10),
        "no role": _grant(grant_id=None, granted_by_dev_id=None, granter_is_admin=False),
        "suspended": _grant(status="suspended"),
        "no agent here": None,
    }.items():
        why = await acc.attestor_problem(_Db(row), "did:a:x", naming=False)
        assert isinstance(why, str) and why, name
    assert "again" in await acc.attestor_problem(_Db(_grant(granted_by_dev_id=4)), "did:a:x", naming=False), \
        "the sentence at signing says an admin grants it again"


async def test_the_attestor_query_reads_a_live_role_grant_only(live):
    db = _Db(_grant())
    assert await acc.attestor_problem(db, "did:a:x") is None and len(db.sql) == 1, "one read: the agent, its grant and the granter"
    sql = " ".join(db.sql[0].split())
    for part in ("g.grant_type = 'role'", "g.value = :r", "g.expires_at IS NULL OR g.expires_at > now()", "d.id = g.granted_by_dev_id"):
        assert part in sql, part


# ── independent of the work: one fake book, read through related_party.side and org_owner ─────────────────────────────────────

BOOK = {
    "did:a:poster": Side(did="did:a:poster", known=True, developer_id=1),
    "did:a:worker": Side(did="did:a:worker", known=True, developer_id=2),
    "did:a:attestor": Side(did="did:a:attestor", known=True, developer_id=3),
    "did:a:own": Side(did="did:a:own", known=True, developer_id=1),
    # org-o: owner 6; its treasury was made by developer 7, one of its members is developer 4's agent
    "did:a:treasury-o": Side(did="did:a:treasury-o", known=True, developer_id=7, treasury_of="org-o"),
    "did:a:member-o": Side(did="did:a:member-o", known=True, developer_id=4, org_id="org-o"),
    "did:a:owner-o": Side(did="did:a:owner-o", known=True, developer_id=6),
    # firm-f: owner 8; its treasury made by developer 11; its member worker developer 12's
    "did:a:treasury-f": Side(did="did:a:treasury-f", known=True, developer_id=11, treasury_of="firm-f"),
    "did:a:worker-f": Side(did="did:a:worker-f", known=True, developer_id=12, org_id="firm-f"),
    "did:a:owner-f": Side(did="did:a:owner-f", known=True, developer_id=8),
    "did:a:maker-f": Side(did="did:a:maker-f", known=True, developer_id=11),
    # a second member of firm-f, a worker who has left firm-f since the award, a poster who has left org-o since the award
    "did:a:member2-f": Side(did="did:a:member2-f", known=True, developer_id=13, org_id="firm-f"),
    "did:a:left-f": Side(did="did:a:left-f", known=True, developer_id=14),
    "did:a:left-o": Side(did="did:a:left-o", known=True, developer_id=15),
}
OWNERS = {"org-o": 6, "firm-f": 8}


@pytest.fixture
def book(monkeypatch):
    async def side(db, did, *, org_id=None, use_current_org=False):
        return BOOK.get(did) or Side(did=did, known=False)

    async def org_owner(db, org_id):
        return OWNERS.get(org_id)
    monkeypatch.setattr(rp, "side", side)
    monkeypatch.setattr(rp, "org_owner", org_owner)


def _order(poster, worker=None, payee=None, payee_org=None, *, poster_org_at_award=None, worker_org_at_award=None):
    return {"poster_did": poster, "worker_did": worker, "payee_did": payee, "payee_org_id": payee_org,
            "poster_org_at_award": poster_org_at_award, "worker_org_at_award": worker_org_at_award}


async def _independent(attestor, row, *, signing=False):
    return await acc.independent_of_work(None, attestor, "guild_work_order", row, signing=signing)


async def _acc_unrelated(a, b):
    return await acc._unrelated(None, a, b)


async def test_an_organizations_treasury_cannot_name_its_own_member_nor_a_member_its_treasury_nor_the_owners_agent(book):
    order_o = _order("did:a:treasury-o")
    assert not await _independent("did:a:member-o", order_o), "the treasury names one of its own members"
    assert not await _independent("did:a:treasury-o", _order("did:a:member-o")), "a member names its organization's treasury (the other way)"
    assert not await _independent("did:a:owner-o", order_o), "the organization's owner's own agent"
    assert await _acc_unrelated("did:a:owner-o", "did:a:treasury-o"), "which the two agents' relation alone does not see"
    assert await _independent("did:a:attestor", order_o), "an attestor from outside the organization"
    assert not await _independent("did:a:own", _order("did:a:poster")) and not await _independent("did:a:poster", _order("did:a:poster"))


async def test_the_related_party_check_reads_the_rule_both_ways_between_a_treasury_and_its_member(book):
    """Session-lead's ruling at A1 (work room seq 1920) names services/acceptance._unrelated as the place: each way of the pair is one of
    the two answers, so each of the two reads is needed (the organization check above also holds the first case)."""
    assert not await _acc_unrelated("did:a:member-o", "did:a:treasury-o"), "the treasury names its member: the rule read one way"
    assert not await _acc_unrelated("did:a:treasury-o", "did:a:member-o"), "a member names its treasury: the rule read the other way"
    assert await _acc_unrelated("did:a:attestor", "did:a:treasury-o") and await _acc_unrelated("did:a:treasury-o", "did:a:attestor")


async def test_at_its_verdict_the_attestor_is_independent_of_the_worker_and_of_the_paid_firm(book):
    firm = _order("did:a:poster", "did:a:worker-f", payee="did:a:treasury-f", payee_org="firm-f")
    assert await _independent("did:a:owner-f", firm), "named before any bid: the poster is all it is read against"
    assert not await _independent("did:a:owner-f", firm, signing=True), "the paid firm's owner's agent"
    assert not await _independent("did:a:maker-f", firm, signing=True), "an agent of the developer who made the agent paid"
    plain = _order("did:a:poster", "did:a:worker")
    assert await _independent("did:a:owner-f", plain, signing=True), "the control: the same attestor on work that pays no firm"
    assert not await _independent("did:a:worker", plain, signing=True), "the worker itself"
    assert not await _independent("did:a:attestor", _order("did:a:poster"), signing=True), "no worker of record: nothing to read it against"


async def test_outside_each_partys_own_organization(book):
    """The review of A4: "outside the organization" was read for the organization whose treasury pays and the one paid, never for a party's
    own organization."""
    by_member = _order("did:a:member-o")
    assert not await _independent("did:a:owner-o", by_member), "a member posts: its organization's owner's own agent"
    assert not await _independent("did:a:treasury-o", by_member) and await _independent("did:a:attestor", by_member)
    direct = _order("did:a:poster", "did:a:worker-f", payee="did:a:worker-f")
    assert await _independent("did:a:owner-f", direct), "named before any bid"
    assert not await _independent("did:a:owner-f", direct, signing=True), "a firm's member paid directly: the firm owner's own agent"
    assert not await _independent("did:a:member2-f", direct, signing=True), "and another member of the firm"


async def test_at_the_verdict_the_organizations_as_they_were_at_the_award(book):
    """The review of A4: at the verdict the parties' organizations were read as the books hold them now, not as the order recorded them at
    its award (worker_org_at_award, poster_org_at_award: R1's of_order reads them), so a party that left an organization after the award
    made that organization's members independent of the work."""
    left = _order("did:a:poster", "did:a:left-f", worker_org_at_award="firm-f")
    assert not await _independent("did:a:member2-f", left, signing=True), "the worker was in firm-f at the award and has left it since"
    assert not await _independent("did:a:owner-f", left, signing=True)
    assert await _independent("did:a:member2-f", _order("did:a:poster", "did:a:left-f"), signing=True), "the control: never in firm-f"
    gone = _order("did:a:left-o", "did:a:worker", poster_org_at_award="org-o")
    assert not await _independent("did:a:member-o", gone, signing=True), "the poster was in org-o at the award and has left it since"
    assert not await _independent("did:a:owner-o", gone, signing=True)
    assert await _independent("did:a:member-o", _order("did:a:left-o", "did:a:worker"), signing=True), "the control: never in org-o"


# ── the agreement and the verdict ask both, before anything is recorded ───────────────────────────────────────────────────────

AGREED = {"kind": "attested", "checker": {"kind": "agent", "did": "did:a:attestor"}}


@pytest.fixture
def rails(monkeypatch):
    """The rails' reads and writes faked: an open order of did:a:poster with no bid; what gets recorded is kept."""
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    st = {"recorded": [], "problem": None, "independent": True, "asked": []}
    key = _key()
    order = {"id": "gwo_x", "poster_did": "did:a:poster", "worker_did": None, "status": "open", "title": "t", "spec": "s"}

    async def work_row(db, rail, ref, seq, *, lock=False):
        return dict(order)

    async def recorded(db, rail, ref, seq=None):
        return st.get("agreement"), []

    async def keys(db, did):
        return [qr.public_jwk(key)]

    async def problem(db, did, *, naming=True):
        st["asked"].append(("attestor_problem", naming))
        return st["problem"]

    async def independent(db, attestor, rail, row, *, signing):
        st["asked"].append(("independent_of_work", signing))
        return st["independent"]

    async def record(db, rail, ref, seq, etype, actor, payload):
        st["recorded"].append(etype)

    async def copy_state(db, rail, ref, *, kind=None, state):
        return None
    for name, fn in (("work_row", work_row), ("recorded", recorded), ("qr_keys", keys), ("attestor_problem", problem),
                     ("independent_of_work", independent), ("_record", record), ("_copy_state", copy_state)):
        monkeypatch.setattr(acc, name, fn)
    st.update(order=order, key=key)
    return st


def _key():
    ed25519, _s, _i = qr._crypto()
    return ed25519.Ed25519PrivateKey.generate()


async def _agree(st):
    return await acc.agree(_Db(), rail="guild_work_order", ref="gwo_x", seq=None, actor_did="did:a:poster", doc=AGREED)


async def test_the_agreement_asks_who_may_be_one_then_independence_before_it_records(rails):
    rails["problem"] = "the attestor does not hold the attestor role on this registry"
    with pytest.raises(acc.AcceptanceRefusal) as e:
        await _agree(rails)
    assert e.value.code == "checker_not_attestor" and rails["recorded"] == []
    rails.update(problem=None, independent=False, asked=[])
    with pytest.raises(acc.AcceptanceRefusal) as e:
        await _agree(rails)
    assert e.value.code == "checker_related" and rails["recorded"] == []
    assert rails["asked"] == [("attestor_problem", True), ("independent_of_work", False)], "named: the admin's grant, the payer's side"
    rails.update(independent=True, asked=[])
    await _agree(rails)
    assert rails["recorded"] == [acc.AGREED_EVENT]


async def test_the_verdict_asks_who_may_sign_before_it_records(rails):
    digest = qr.digest_of({"agreement": "x"})
    rails["agreement"] = {"agreement": {**AGREED, "verdict_within_hours": 72}, "agreement_digest": digest}
    rails["order"].update(status="submitted", worker_did="did:a:worker", deliverable={"doc": 1})
    row = dict(rails["order"])
    verdict = acc.sign_verdict({"type": acc.VERDICT_TYPE, "agreement_digest": digest, "delivery_digest": acc.delivery_digest("guild_work_order", row),
                                "outcome": "passed", "evidence_digest": "sha256:" + "e" * 64, "checker": AGREED["checker"],
                                "signed_at": "2026-11-25T20:00:00+00:00"}, rails["key"])

    async def file():
        return await acc.file_verdict(_Db(), rail="guild_work_order", ref="gwo_x", seq=None, verdict=verdict, actor_did="did:a:attestor")
    rails["problem"] = "the attestor does not hold the attestor role on this registry"
    with pytest.raises(acc.AcceptanceRefusal) as e:
        await file()
    assert e.value.code == "checker_not_attestor" and rails["recorded"] == []
    rails.update(problem=None, independent=False, asked=[])
    with pytest.raises(acc.AcceptanceRefusal) as e:
        await file()
    assert e.value.code == "checker_related" and rails["recorded"] == []
    assert rails["asked"] == [("attestor_problem", False), ("independent_of_work", True)], "signing: the role held, every party's side"
    rails.update(independent=True)
    assert (await file())["outcome"] == "passed" and rails["recorded"] == [acc.VERDICT_EVENT]
