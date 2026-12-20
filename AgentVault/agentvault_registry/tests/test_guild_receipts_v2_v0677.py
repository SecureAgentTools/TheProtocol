"""V0677 77-A5 (order gwo_78d08b79dcef09af95d6a1cf; DESIGN_2026-11-25_AGREED_TESTS.md part A5 with DESIGN_2026-11-25_INHOUSE_WORK.md part
R4, one version step): the Guild's receipt and work credential at version 2, without a database.

  - version 1 is what it was: the receipt's members, values and digest are pinned to a digest computed with nothing but the standard library,
    and the credential's claim to its members; an order of before (no test, its relation computed afterwards by migration 0262) keeps both;
  - version 2 carries the agreed test (kind, rung, outcome and the verdict's digest; nothing for an order that named none) and a
    commitment to the related-party answer with its reason code and the order's salt (78-CF), and verifies; one byte changed anywhere
    fails; a reader who tries every relation a public receipt could commit to, without the salt, opens nothing;
  - the test is read as it stood when the order settled: a verdict filed after, for another delivery or under another agreement counts for
    nothing; the opening the host sends beside the credential to a remote worker's home opens its commitment, and a wrong one opens none;
  - an order that named no test reads no test events, the switch is never read, an order of version 2 never gets a version 1 credential,
    and nothing here moves a unit.
The same on a real database, the real verify, the receipt endpoint and the credential's way home: test_guild_receipts_v2_v0677_db.py.
Red before: no module guild_receipt_v2 (the version 1 pins pass before and after: they hold the code as it was).
"""
from __future__ import annotations

import ast
import base64
import datetime as dt
import hashlib
import inspect
import json
from decimal import Decimal

import pytest

from agentvault_registry.services import acceptance as acc
from agentvault_registry.services import guild_reputation as gr
from agentvault_registry.services import quantum_receipts as qr
from agentvault_registry.services import track_record as tr

POSTER, WORKER, ATTESTOR = "did:theprotocol:poster-1", "did:theprotocol:worker-1", "did:theprotocol:attestor-1"
UTC = dt.timezone.utc
AWARDED, SUBMITTED, SETTLED = (dt.datetime(2026, 11, 1, h, tzinfo=UTC) for h in (10, 12, 13))

# The receipt of an order settled before version 2, its members and values as they were, and its digest computed with the standard library
# alone (json.dumps with sorted keys, tight separators and ensure_ascii; sha256): the receipt is pinned, not the code that builds it.
V1_SUBSET = {
    "kind": "guild.receipt.v1", "order_id": "gwo_receipt_v1", "contract_id": "ctr_receipt_v1", "title": "Übersetzung der README",
    "poster_did": POSTER, "worker_did": WORKER, "payee_did": None, "payee_org_id": None, "bounty": "50.0000000000", "currency": "ECU",
    "fee_charged": "0.5000000000", "stars": 5, "awarded_at": "2026-11-01T10:00:00+00:00", "submitted_at": "2026-11-01T12:00:00+00:00",
    "settled_at": "2026-11-01T13:00:00+00:00", "worker_home_registry": None,
}
V1_DIGEST = "sha256:fe9e4ee50e3043450d13b6bab75dad9a5b73544625be393467c65888014dd0f1"
# the row the track record reads for that order (services/track_record.track_record_detail and build_local_receipt)
ROW = {"id": "gwo_receipt_v1", "contract_id": "ctr_receipt_v1", "title": "Übersetzung der README", "poster_did": POSTER,
       "worker_did": WORKER, "payee_did": None, "payee_org_id": None, "bounty_text": "50.0000000000", "currency": "ECU",
       "fee_text": "0.5000000000", "awarded_at": AWARDED, "submitted_at": SUBMITTED, "settled_at": SETTLED, "worker_home_registry": None}
# the order as the settle paths hold it (routers/guild._load) and the claim of its version 1 credential
ORDER = {"id": "gwo_receipt_v1", "worker_did": WORKER, "poster_did": POSTER, "title": "Übersetzung der README",
         "bounty": Decimal("50.0000000000"), "currency": "ECU", "settled_at": SETTLED, "payee_did": None, "payee_org_id": None}
V1_CLAIM = {"kind": "guild.work_credential.v1", "order_id": "gwo_receipt_v1", "worker_did": WORKER, "poster_did": POSTER,
            "title": "Übersetzung der README", "bounty": "50.0000000000", "currency": "ECU", "settled_at": "2026-11-01 13:00:00+00:00",
            "stars": 5, "payee_did": None, "payee_org_id": None}
SIGNATURE_MEMBERS = {"signature", "signature_alg", "signature_pubkey_id"}
# the related-party basis migration 0262 wrote for an order awarded before it, and the one the award writes (services/related_party.py)
BACKFILLED = {"rule": "related_party/1", "because": "unrelated:owners_differ", "computed": "backfill_0262"}
AT_AWARD = {"rule": "related_party/1", "because": "unrelated:owners_differ", "poster_did": POSTER, "poster_owner_known": True,
            "worker_did": WORKER, "worker_owner_known": True, "worker_org": "org-w"}
AGREEMENT = {"type": acc.AGREEMENT_TYPE, "kind": "attested", "params": {}, "checker": {"kind": "agent", "did": ATTESTOR}, "on_pass": "gate",
             "verdict_within_hours": 24, "binding": {"rail": "guild_work_order", "ref": "gwo_v2", "seq": None, "spec_digest": "sha256:" + "5" * 64}}
AD = qr.digest_of(AGREEMENT)
AGREED = (3, acc.AGREED_EVENT, {"agreement": AGREEMENT, "agreement_digest": AD})
SETTLED_EV = (12, "settled", {"payout": "49.5", "fee": "0.5"})
# 78-CF: the salt an order's version 2 documents commit to its relation with (guild_receipt_salts; random in the registry, fixed here)
SALT = "5a" * 32


def _commit(relation, because, salt=SALT):
    return qr.digest_of({"party_relation": relation, "party_relation_because": because, "salt": salt})


@pytest.fixture
def v2():
    """The module under test, imported in the tests that need it: the version 1 pins run on the code before it existed too."""
    from agentvault_registry.services import guild_receipt_v2
    return guild_receipt_v2


@pytest.fixture
def signer(monkeypatch, tmp_path):
    from agentvault_registry.services import attestation_signer
    monkeypatch.setenv("GUILD_ZK_CREDENTIAL_ENABLED", "true")
    monkeypatch.setenv("BUNDLE_SIGNING_KEY_PATH", str(tmp_path / "signing.key"))
    attestation_signer._KEY_CACHE.clear()
    yield attestation_signer.get_pubkey_b64()
    attestation_signer._KEY_CACHE.clear()


def _key():
    ed25519, _s, _i = qr._crypto()
    return ed25519.Ed25519PrivateKey.generate()


def _tested(**over):
    """An order of version 2: its relation recorded at its award, and an attested test it named before the first bid."""
    return {**ROW, **ORDER, "id": "gwo_v2", "party_relation": "unrelated", "party_relation_basis": AT_AWARD, "acceptance_kind": "attested",
            "acceptance_state": "passed", "deliverable": {"report": "final"}, **over}


def _verdict(row, outcome, *, agreement_digest=AD):
    v = {"type": acc.VERDICT_TYPE, "agreement_digest": agreement_digest, "delivery_digest": acc.delivery_digest("guild_work_order", row),
         "outcome": outcome, "evidence_digest": "sha256:" + "e" * 64, "checker": {"kind": "agent", "did": ATTESTOR},
         "signed_at": "2026-11-01T12:30:00+00:00"}
    return acc.sign_verdict(v, _key())


def _filed(seq, verdict):
    return (seq, acc.VERDICT_EVENT, {"verdict": verdict, "verdict_digest": qr.digest_of(verdict)})


def _one_byte_changes(doc, where=""):
    """(where, a copy) for each string and number of the document, with one byte of it changed: a string's last character, a number's last
    digit, in the nested object too."""
    for k, v in doc.items():
        name = f"{where}{k}"
        if isinstance(v, bool) or v is None:
            continue
        if isinstance(v, str) and v:
            yield name, {**doc, k: v[:-1] + ("0" if v[-1] != "0" else "1")}
        elif isinstance(v, int):
            yield name, {**doc, k: v + 1 if v % 10 != 9 else v - 1}
        elif isinstance(v, dict):
            for inner_name, inner in _one_byte_changes(v, f"{name}."):
                yield inner_name, {**doc, k: inner}


class _NoReads:
    async def execute(self, *a, **k):
        raise AssertionError("read the database for an order that named no test")


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return list(self._rows)

    def mappings(self):
        return self


class _Db:
    """Answers the two reads of services/guild_receipt_v2.py from a dict of order columns and a dict of event lists, and records them."""

    def __init__(self, columns=None, events=None, salts=None):
        self.columns, self.events, self.reads = columns or {}, events or {}, []
        self.salts = salts   # None: every order asked has SALT (78-CF: the order's salt, made once)

    async def execute(self, stmt, params=None):
        sql = " ".join(str(stmt).split())
        if "FROM guild_receipt_salts" in sql:
            self.reads.append(("salts", sorted(params["ids"])))
            have = self.salts if self.salts is not None else {i: SALT for i in params["ids"]}
            return _Result([(oid, have[oid]) for oid in params["ids"] if oid in have])
        if "FROM guild_order_events" in sql:
            self.reads.append(("events", sorted(params["ids"])))
            assert "settled" in params["types"] and acc.VERDICT_EVENT in params["types"], params
            return _Result([(oid, s, e, json.dumps(p)) for oid in params["ids"] for s, e, p in self.events.get(oid, ())])
        if "FROM guild_work_orders" in sql:
            self.reads.append(("orders", sorted(params["ids"])))
            return _Result([{"id": oid, **{k: c.get(k) for k in ("acceptance_kind", "party_relation", "party_relation_basis", "deliverable", "cross_root")}}
                            for oid, c in self.columns.items() if oid in params["ids"]])
        raise AssertionError(f"an unexpected read: {sql[:120]}")


# ── version 1, as it was ──────────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_version_1_receipt_keeps_its_members_and_its_digest():
    canonical = json.dumps(V1_SUBSET, sort_keys=True, separators=(",", ":"))
    assert "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest() == V1_DIGEST
    assert tr.build_receipt_subset(dict(ROW), 5) == V1_SUBSET
    assert tr.receipt_digest(tr.build_receipt_subset(dict(ROW), 5)) == V1_DIGEST
    assert tr.RECEIPT_KIND == "guild.receipt.v1"


async def test_a_version_1_credential_keeps_its_claim(signer):
    from agentvault_registry.services import attestation_signer
    cred = await gr.issue_work_credential(dict(ORDER), stars=5)
    assert {k: v for k, v in cred.items() if k not in SIGNATURE_MEMBERS} == V1_CLAIM
    assert attestation_signer.verify_bundle_signature(dict(cred), issuer_pubkey_b64=signer) == (True, "ok")


async def test_an_order_of_before_keeps_version_1_byte_for_byte(v2, signer):
    """No test, and its related-party answer computed afterwards by migration 0262 (or no answer at all): version 1, receipt and credential."""
    befores = ({}, {"party_relation": "unrelated", "party_relation_basis": BACKFILLED, "acceptance_kind": None, "deliverable": {"report": "x"}},
               {"party_relation": "unrelated", "party_relation_basis": json.dumps(BACKFILLED)}, {"party_relation": None, "party_relation_basis": None})
    for extra in befores:
        row = {**ROW, **extra}
        assert v2.version_of(row) == 1 and v2.facts_from(row, ()) is None, extra
        assert v2.receipt_subset(row, 5, None) == V1_SUBSET
        assert v2.receipt_problem(v2.receipt_subset(row, 5, None), V1_DIGEST) is None
        assert await v2.facts_for_order({**ORDER, **extra}, db=_NoReads()) is None
        cred = await gr.issue_work_credential({**ORDER, **extra}, stars=5, db=_NoReads())
        assert {k: v for k, v in cred.items() if k not in SIGNATURE_MEMBERS} == V1_CLAIM, extra
        assert v2.credential_problem(cred, signer) is None
    assert v2.RECEIPT_KIND_V1 == tr.RECEIPT_KIND and v2.CREDENTIAL_KIND_V1 == V1_CLAIM["kind"]


# ── version 2 ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_version_2_carries_the_test_and_the_relation(v2):
    row = _tested()
    passed = _verdict(row, "passed")
    facts = v2.facts_from(row, [AGREED, _filed(7, passed), SETTLED_EV], salt=SALT)
    assert facts == {"acceptance": {"kind": "attested", "rung": 2, "outcome": "passed", "verdict_digest": qr.digest_of(passed)},
                     "party_relation_commitment": _commit("unrelated", "unrelated:owners_differ")}
    subset = v2.receipt_subset(row, 5, facts)
    assert subset["kind"] == "guild.receipt.v2" and v2.version_of(row) == 2
    assert set(subset) == set(V1_SUBSET) | {"acceptance", "party_relation_commitment"}
    same = set(V1_SUBSET) - {"kind", "order_id"}
    assert {k: subset[k] for k in same} == {k: V1_SUBSET[k] for k in same}, "version 1's members keep their values"
    # an order that named no test: nothing for the test, and the answer recorded at its award
    plain = {**ROW, "party_relation": "same_organization", "acceptance_kind": None,
             "party_relation_basis": {**AT_AWARD, "because": "same_organization:org_at_award"}}
    assert v2.version_of(plain) == 2
    assert v2.facts_from(plain, (), salt=SALT) == {"acceptance": None,
                                                   "party_relation_commitment": _commit("same_organization", "same_organization:org_at_award")}
    # the commitment only (78-CF): neither the answer, its reason code, nor the basis's organizations and owner facts are stated
    flat = json.dumps(v2.receipt_subset(plain, 5, v2.facts_from(plain, (), salt=SALT)))
    assert "org-w" not in flat and "owner_known" not in flat and "related_party/1" not in flat
    assert "same_organization" not in flat and "unrelated" not in flat and "in_house" not in flat and SALT not in flat
    # an order that named a test but has no answer recorded commits to none: the relation is read as recorded, never guessed here
    unknown = v2.facts_from(_tested(party_relation=None, party_relation_basis=None), [AGREED, SETTLED_EV], salt=SALT)
    assert unknown["party_relation_commitment"] is None
    # and an answer is never committed to without its salt (salts_for makes one before any document is built)
    assert v2.facts_from(plain, ())["party_relation_commitment"] is None


RELATIONS = ("same_developer", "same_organization", "unrelated", "not_stated")
BECAUSES = ("same_developer:poster_dev", "same_organization:org_at_award", "same_organization:poster_treasury_org",
            "unrelated:owners_differ", "not_stated:worker_homed_elsewhere", "not_stated:poster_owner_unknown", None)


def test_a_reader_of_the_public_receipt_recovers_no_relation_by_trying_the_few_values(v2):
    """78-CF (session-lead's ruling, after 77-R2's finding 7): the receipt and its digest are public. Trying every relation and reason code
    a reader could guess, with every salt a reader could guess (none, empty, the order's id), opens no commitment; the receipt of before
    this change, the relation in clear, is what such a guess matched."""
    plain = {**ROW, "party_relation": "same_organization", "acceptance_kind": None,
             "party_relation_basis": {**AT_AWARD, "because": "same_organization:org_at_award"}}
    subset = v2.receipt_subset(plain, 5, v2.facts_from(plain, (), salt=SALT))
    digest = tr.receipt_digest(subset)
    tries = 0
    for rel in RELATIONS:
        for because in BECAUSES:
            for salt in (None, "", plain["id"], "0" * 64):
                tries += 1
                assert _commit(rel, because, salt) != subset["party_relation_commitment"], (rel, because, salt)
            # the clear shape a reader would rebuild: its digest is not the public one
            guess = {**{k: v for k, v in subset.items() if k != "party_relation_commitment"}, "party_relation": rel,
                     "party_relation_because": because}
            assert tr.receipt_digest(guess) != digest
    assert tries == len(RELATIONS) * len(BECAUSES) * 4
    # the CONTROL: the salt the registry holds opens it, and only the true answer with it
    assert _commit("same_organization", "same_organization:org_at_award") == subset["party_relation_commitment"]
    assert _commit("unrelated", "same_organization:org_at_award") != subset["party_relation_commitment"]


def test_a_version_2_receipt_verifies_and_fails_with_one_byte_changed(v2):
    row = _tested()
    subset = v2.receipt_subset(row, 5, v2.facts_from(row, [AGREED, _filed(7, _verdict(row, "passed")), SETTLED_EV], salt=SALT))
    digest = tr.receipt_digest(subset)
    assert v2.receipt_problem(subset, digest) is None
    changed = list(_one_byte_changes(subset))
    assert {"kind", "order_id", "acceptance.kind", "acceptance.rung", "acceptance.outcome", "acceptance.verdict_digest",
            "party_relation_commitment"} <= {name for name, _c in changed}
    for name, c in changed:
        assert v2.receipt_problem(c, digest), name
    assert v2.receipt_problem(subset, digest[:-1] + ("0" if digest[-1] != "0" else "1"))
    # each version has exactly its members: version 2 without one of its own, or version 1's members under version 2's kind, fail
    short = {k: v for k, v in subset.items() if k != "acceptance"}
    assert v2.receipt_problem(short, tr.receipt_digest(short))
    relabelled = {**V1_SUBSET, "kind": "guild.receipt.v2"}
    assert v2.receipt_problem(relabelled, tr.receipt_digest(relabelled))
    stray = {**V1_SUBSET, "party_relation": "unrelated"}
    assert v2.receipt_problem(stray, tr.receipt_digest(stray))
    odd = {**subset, "acceptance": {"kind": "attested"}}
    assert v2.receipt_problem(odd, tr.receipt_digest(odd))


async def test_a_version_2_credential_verifies_and_fails_with_one_byte_changed(v2, signer):
    row = _tested()
    passed = _verdict(row, "passed")
    db = _Db(events={"gwo_v2": [AGREED, _filed(7, passed), SETTLED_EV]})
    cred = await gr.issue_work_credential(row, stars=5, db=db)
    assert cred["kind"] == "guild.work_credential.v2"
    same = set(V1_CLAIM) - {"kind", "order_id"}
    assert {k: cred[k] for k in same} == {k: V1_CLAIM[k] for k in same}, "version 1's members keep their values"
    assert cred["acceptance"] == {"kind": "attested", "rung": 2, "outcome": "passed", "verdict_digest": qr.digest_of(passed)}
    assert cred["party_relation_commitment"] == _commit("unrelated", "unrelated:owners_differ")
    assert "party_relation" not in cred and "party_relation_because" not in cred, "the relation is committed, never stated (78-CF)"
    assert v2.credential_problem(cred, signer) is None
    claim = {k: v for k, v in cred.items() if k not in SIGNATURE_MEMBERS}
    changed = list(_one_byte_changes(claim))
    assert {"acceptance.outcome", "acceptance.verdict_digest", "party_relation_commitment", "order_id"} <= {n for n, _c in changed}
    for name, c in changed:
        assert v2.credential_problem({**cred, **c}, signer), name
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    other_key = base64.b64encode(_key().public_key().public_bytes(encoding=Encoding.Raw, format=PublicFormat.Raw)).decode()
    assert v2.credential_problem(cred, other_key), "another registry's key"
    # beside its receipt: the same engagement, in the same version
    subset = v2.receipt_subset(row, 5, v2.facts_from(row, db.events["gwo_v2"], salt=SALT))
    assert v2.credential_problem(cred, signer, receipt=subset) is None
    assert v2.credential_problem(cred, signer, receipt={**subset, "order_id": "gwo_other"})
    assert v2.credential_problem(cred, signer, receipt={**subset, "party_relation_commitment": _commit("same_developer", None)})
    assert v2.credential_problem(cred, signer, receipt=V1_SUBSET)
    # a credential of the other version than its receipt, for the same engagement and naming each member alike, is still refused
    from agentvault_registry.services import attestation_signer
    v1_cred = await gr.issue_work_credential(dict(ORDER), stars=5)
    v2_receipt = v2.receipt_subset(ROW, 5, {"acceptance": None, "party_relation_commitment": None})
    assert v2.credential_problem(v1_cred, signer, receipt=V1_SUBSET) is None
    assert v2.credential_problem(v1_cred, signer, receipt=v2_receipt) == "the credential is of another version than its receipt"
    v2_cred = attestation_signer.sign_bundle({**V1_CLAIM, "kind": "guild.work_credential.v2", "acceptance": None,
                                              "party_relation_commitment": None})
    assert v2.credential_problem(v2_cred, signer, receipt=v2_receipt) is None
    assert v2.credential_problem(v2_cred, signer, receipt=V1_SUBSET) == "the credential is of another version than its receipt"


def test_the_test_is_read_as_it_stood_when_the_order_settled(v2):
    row = _tested()
    passed = _verdict(row, "passed")

    def acceptance(events):
        return v2.facts_from(row, events)["acceptance"]
    nothing = {"kind": "attested", "rung": 2, "outcome": None, "verdict_digest": None}
    # a verdict filed after the order settled changes nothing (the receipt and its credential keep their bytes)
    assert acceptance([AGREED, SETTLED_EV, _filed(13, passed)]) == nothing
    # nor does a verdict for another delivery, or one under another agreement (another order's or another test's)
    other_delivery = _verdict({**row, "deliverable": {"report": "draft"}}, "passed")
    other_agreement = _verdict(row, "passed", agreement_digest="sha256:" + "9" * 64)
    assert acceptance([AGREED, _filed(5, other_delivery), _filed(6, other_agreement), SETTLED_EV]) == nothing
    # nor one recorded before the agreement
    assert acceptance([_filed(2, passed), AGREED, SETTLED_EV]) == nothing
    # the record fell back to the poster's own check for this delivery; one for an earlier delivery is not this one's
    this = acc.delivery_digest("guild_work_order", row)
    earlier = acc.delivery_digest("guild_work_order", {"deliverable": {"report": "draft"}})
    nm = (8, acc.NOT_MEASURED_EVENT, {"reason": "no verdict by its time", "delivery_digest": this})
    assert acceptance([AGREED, nm, SETTLED_EV]) == {**nothing, "outcome": "not_measured"}
    assert acceptance([AGREED, (8, acc.NOT_MEASURED_EVENT, {"delivery_digest": earlier}), SETTLED_EV]) == nothing
    # each outcome of a verdict on this delivery, with that verdict's digest; one per delivery, the first counts
    for outcome in ("passed", "failed", "could_not_check"):
        v = _verdict(row, outcome)
        assert acceptance([AGREED, _filed(7, v), nm, SETTLED_EV]) == {**nothing, "outcome": outcome, "verdict_digest": qr.digest_of(v)}
    first, second = _verdict(row, "failed"), _verdict(row, "passed")
    assert acceptance([AGREED, _filed(7, first), _filed(8, second), SETTLED_EV])["outcome"] == "failed"
    # the log in its own order, whatever order it is handed in, and its payloads as JSON text as a driver may return them
    shuffled = [SETTLED_EV, _filed(7, passed), AGREED]
    assert acceptance(shuffled)["outcome"] == "passed"
    assert acceptance([(s, e, json.dumps(p)) for s, e, p in shuffled])["outcome"] == "passed"
    # the kind and its rung come from the agreement the order named (the order's acceptance_kind is only its copy for lists)
    named = acceptance([(3, acc.AGREED_EVENT, {"agreement": {**AGREEMENT, "kind": "schema"}, "agreement_digest": AD}), SETTLED_EV])
    assert (named["kind"], named["rung"]) == ("schema", 1)


def test_the_first_agreement_is_the_orders(v2):
    """The order's agreement is the first one its log records (services/acceptance.py reads it so): a later agreed event, of another kind
    and another digest, names neither the test nor the agreement its verdict must be under."""
    row = _tested()
    passed = _verdict(row, "passed")
    later = {**AGREEMENT, "kind": "schema"}
    second = (4, acc.AGREED_EVENT, {"agreement": later, "agreement_digest": qr.digest_of(later)})
    out = v2.facts_from(row, [AGREED, second, _filed(7, passed), SETTLED_EV])["acceptance"]
    assert out == {"kind": "attested", "rung": 2, "outcome": "passed", "verdict_digest": qr.digest_of(passed)}


async def test_the_outcomes_are_a_closed_list(v2, signer):
    """A receipt and a credential name an outcome of acceptance.OUTCOMES, `not_measured`, or none: any other word fails to verify, though
    its digest recomputes and its signature verifies; a verdict naming another word reaches the receipt as no outcome."""
    from agentvault_registry.services import attestation_signer
    row = _tested()
    subset = v2.receipt_subset(row, 5, v2.facts_from(row, [AGREED, _filed(7, _verdict(row, "passed")), SETTLED_EV]))
    for outcome in v2.OUTCOMES + (None,):
        ok = {**subset, "acceptance": {**subset["acceptance"], "outcome": outcome}}
        assert v2.receipt_problem(ok, tr.receipt_digest(ok)) is None, outcome
    odd = {**subset, "acceptance": {**subset["acceptance"], "outcome": "excellent"}}
    assert v2.receipt_problem(odd, tr.receipt_digest(odd)) == f"acceptance.outcome: one of {', '.join(v2.OUTCOMES)}, or null"
    claim = {**V1_CLAIM, "kind": "guild.work_credential.v2", "acceptance": odd["acceptance"],
             "party_relation_commitment": _commit("unrelated", "unrelated:owners_differ")}
    signed = attestation_signer.sign_bundle(dict(claim))
    assert attestation_signer.verify_bundle_signature(dict(signed), issuer_pubkey_b64=signer) == (True, "ok")
    assert v2.credential_problem(signed, signer) == f"acceptance.outcome: one of {', '.join(v2.OUTCOMES)}, or null"
    unknown = v2.facts_from(row, [AGREED, _filed(7, _verdict(row, "excellent")), SETTLED_EV])["acceptance"]
    assert unknown["outcome"] is None and unknown["verdict_digest"]


def test_the_rungs_are_the_designs_table(v2):
    assert v2.RUNG_OF_KIND == {"schema": 1, "hash_match": 1, "ci": 2, "attested": 2, "tolerance": 2,   # V0683: tolerance's, sampled
                               "witnessed": 2}                                                       # V0683 83-PB: its witnesses sign
    assert set(v2.RUNG_OF_KIND) == set(acc.KINDS), "every kind an agreement may name has its rung"
    assert v2.OUTCOMES == tuple(acc.OUTCOMES) + ("not_measured",), "a verdict's outcome reaches the receipt as the verdict states it"


async def test_an_order_that_named_no_test_reads_no_test_events(v2):
    plain = {**ROW, "party_relation": "unrelated", "party_relation_basis": AT_AWARD, "acceptance_kind": None}
    one = _Db()
    assert (await v2.facts_for_order(plain, db=one))["acceptance"] is None
    assert one.reads == [("salts", [plain["id"]])], "its relation's salt (78-CF), never a test event"
    assert await v2.facts_for_orders(_NoReads(), []) == {}
    tested = _tested()
    db = _Db(columns={"gwo_plain": plain, "gwo_v2": tested, "gwo_old": {**ROW, "party_relation_basis": BACKFILLED, "party_relation": "unrelated"}},
             events={"gwo_v2": [AGREED, _filed(7, _verdict(tested, "passed")), SETTLED_EV]})
    out = await v2.facts_for_orders(db, ["gwo_plain", "gwo_v2", "gwo_old", "gwo_absent"])
    assert db.reads == [("orders", ["gwo_absent", "gwo_old", "gwo_plain", "gwo_v2"]), ("events", ["gwo_v2"]),
                        ("salts", ["gwo_plain", "gwo_v2"])], db.reads
    assert out["gwo_old"] is None and out["gwo_absent"] is None and out["gwo_plain"]["acceptance"] is None
    assert out["gwo_v2"]["acceptance"]["outcome"] == "passed"


async def test_the_receipt_never_reads_the_switch(v2, signer, monkeypatch):
    """A receipt whose digest moved with a switch could not be verified tomorrow: with GUILD_ACCEPTANCE_MODE off from the start no order
    names a test (the routes refuse), and an order that named one while it was on reads the same under every word, through the reads the
    readers use (the order's facts, its receipt and its credential). Nor does the module name the switch or the environment at all."""
    row = _tested()
    events = {"gwo_v2": [AGREED, _filed(7, _verdict(row, "passed")), SETTLED_EV]}
    seen = []
    for word in ("off", "shadow", "on", ""):
        monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", word)
        facts = await v2.facts_for_order(row, db=_Db(events=events))
        cred = await gr.issue_work_credential(row, stars=5, db=_Db(events=events))
        claim = {k: v for k, v in (cred or {}).items() if k not in SIGNATURE_MEMBERS}
        seen.append(json.dumps([facts, v2.receipt_subset(row, 5, facts), claim], sort_keys=True, default=str))
    assert len(set(seen)) == 1 and json.loads(seen[0])[0]["acceptance"]["outcome"] == "passed"
    tree = ast.parse(inspect.getsource(v2))
    named = ({n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
             | {a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
             | {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)})
    assert not named & {"os", "mode", "getenv", "environ", "environb"}, named & {"os", "mode", "getenv", "environ", "environb"}
    prose = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)}   # docstrings may name it
    assert not [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and "_MODE" in n.value
                and id(n) not in prose]


async def test_the_credential_the_host_sends_home_commits_to_the_relation_and_its_opening_opens_it(v2, signer):
    """Only the host can judge the relation of a worker homed elsewhere. The claim it ships home (routers/guild._ship_work_credential)
    commits to what it found (78-CF), and the opening it sends beside it states it: here not_stated, the answer and its reason code, never
    the basis's home or owner facts. A wrong opening opens nothing."""
    basis = {"rule": "related_party/1", "because": "not_stated:worker_homed_elsewhere", "poster_did": POSTER, "poster_owner_known": True,
             "worker_did": WORKER, "worker_owner_known": False, "worker_home": "https://b.example", "worker_owner_stated": False}
    order = {**ORDER, "id": "gwo_xreg", "worker_home_registry": "https://b.example", "party_relation": "not_stated",
             "party_relation_basis": basis, "acceptance_kind": None}
    cred = await gr.issue_work_credential(order, stars=4, db=_Db())
    assert cred["kind"] == "guild.work_credential.v2" and cred["acceptance"] is None and cred["stars"] == 4
    assert cred["party_relation_commitment"] == _commit("not_stated", "not_stated:worker_homed_elsewhere")
    assert not {"party_relation", "party_relation_because", "worker_home", "worker_owner_stated", "party_relation_basis"} & set(cred)
    opening = await v2.opening_for(order, db=_Db())
    assert opening == {"party_relation": "not_stated", "party_relation_because": "not_stated:worker_homed_elsewhere", "salt": SALT}
    assert v2.opening_problem(cred, opening) is None and v2.opened_relation(cred, opening) == "not_stated"
    assert gr.credential_relation(cred, opening) == "not_stated" and gr.credential_relation(cred) is None
    wrong = {**opening, "party_relation": "unrelated"}
    assert v2.opening_problem(cred, wrong) == "relation_opening: does not open the commitment the host signed"
    assert v2.opened_relation(cred, wrong) is None and gr.credential_relation(cred, wrong) is None
    assert cred["payee_did"] is None and "payee_org_id" in cred, "version 1's firm members stay where the home reads them"
    assert v2.credential_problem(cred, signer) is None


async def test_an_order_of_version_2_never_gets_a_version_1_credential(v2, signer):
    class Broken:
        async def execute(self, *a, **k):
            raise RuntimeError("the database went away")
    assert await gr.issue_work_credential(_tested(), stars=5, db=Broken()) is None


def test_the_readers_ask_the_one_rule():
    """The listing, the receipt endpoint and the credential decide the version in one place (services/guild_receipt_v2.py), so a listed
    digest, its receipt and its credential never differ in version; the settle paths' credential needs no change of theirs."""
    detail, local = inspect.getsource(tr.track_record_detail), inspect.getsource(tr.build_local_receipt)
    assert "facts_for_orders(" in detail and "receipt_subset(" in detail and "build_receipt_subset(" not in detail
    assert "facts_for_order(" in local and "receipt_subset(" in local and "build_receipt_subset(" not in local
    assert "db=db" in local[local.index("issue_work_credential("):]
    assert "credential_claim(" in inspect.getsource(gr.issue_work_credential)
    assert '"stars": stars' in inspect.getsource(gr.issue_work_credential), "version 1's claim, as it was"


def test_nothing_here_moves_a_unit_or_writes(v2):
    """Read from the code, not the prose: no money module is imported and no statement it runs writes."""
    tree = ast.parse(inspect.getsource(v2))
    imported = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | \
               {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | \
               {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
    assert not [m for m in imported if any(w in m.lower() for w in ("teg", "escrow", "transfer", "payout", "settle", "dispute"))], imported
    sql = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and "SELECT" in n.value]
    assert sql and not [q for q in sql if any(w in q.upper() for w in ("UPDATE ", "INSERT ", "DELETE ", " FOR UPDATE"))], sql


# ── at the worker's home ──────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_home_reads_the_delivery_from_the_signed_claim(v2):
    """routers/guild.receive_work_credential stores and folds the request's own fields once the host's signature verifies, so the signed
    claim must name that delivery: its order, worker and poster always, and the stars, bounty, currency and payee it states; a version 2
    claim states its three members in their shape."""
    payload = {"order_id": "gwo_receipt_v1", "host_registry": "https://a.example", "worker_did": WORKER, "poster_did": POSTER, "stars": 5,
               "bounty": "50.0000000000", "currency": "ECU", "payee_did": None, "credential": {}}
    assert v2.travel_problem(V1_CLAIM, payload) is None
    for k, forged in (("order_id", "gwo_other"), ("worker_did", "did:theprotocol:someone"), ("poster_did", "did:theprotocol:trusted"),
                      ("stars", 1), ("bounty", "50000"), ("currency", "XYZ"), ("payee_did", "did:theprotocol:treasury")):
        assert v2.travel_problem(V1_CLAIM, {**payload, k: forged}), k
    # a host older than the payee members states none, and its request's payee is read as before
    older = {k: v for k, v in V1_CLAIM.items() if k not in ("payee_did", "payee_org_id")}
    assert v2.travel_problem(older, {**payload, "payee_did": "did:theprotocol:treasury"}) is None
    # another document the same key signs is no work credential, and a claim without its order names no delivery
    assert v2.travel_problem({"kind": "guild.threshold.v1", "worker_did": WORKER, "min_jobs": 1}, payload)
    assert v2.travel_problem({k: v for k, v in V1_CLAIM.items() if k != "order_id"}, {**payload, "order_id": None})
    # version 2 states its two members
    assert v2.travel_problem({**V1_CLAIM, "kind": "guild.work_credential.v2"}, payload)
    good = {**V1_CLAIM, "kind": "guild.work_credential.v2", "acceptance": None,
            "party_relation_commitment": _commit("unrelated", "unrelated:owners_differ")}
    assert v2.travel_problem(good, payload) is None
    tested = {"kind": "attested", "rung": 2, "outcome": "passed", "verdict_digest": "sha256:" + "d" * 64}
    assert v2.travel_problem({**good, "acceptance": tested}, payload) is None
    for said, bad in (("acceptance: null, or {kind, rung, outcome, verdict_digest}", {"acceptance": {"kind": "attested"}}),
                      (f"acceptance.outcome: one of {', '.join(v2.OUTCOMES)}, or null", {"acceptance": {**tested, "outcome": "excellent"}}),
                      ("party_relation_commitment: sha256: and 64 hex characters, or null", {"party_relation_commitment": "unrelated"})):
        assert v2.travel_problem({**good, **bad}, payload) == said
    # 78-CF: the opening beside it opens the signed commitment, or the delivery is refused (nothing stored); none is no relation stated
    opening = {"party_relation": "unrelated", "party_relation_because": "unrelated:owners_differ", "salt": SALT}
    assert v2.travel_problem(good, {**payload, "relation_opening": opening}) is None
    for name, wrong in (("another relation", {**opening, "party_relation": "same_organization"}),
                        ("another salt", {**opening, "salt": "0" * 64}),
                        ("a member short", {k: v for k, v in opening.items() if k != "salt"}),
                        ("a salt that is no salt", {**opening, "salt": "x"})):
        assert v2.travel_problem(good, {**payload, "relation_opening": wrong}), name
    assert v2.travel_problem(V1_CLAIM, {**payload, "relation_opening": opening}) == \
        "relation_opening: the signed claim commits to no relation"


def test_the_home_asks_it_after_the_signature_and_before_it_stores_anything():
    """The claim is read once the signature verified, and the delivery looked for under the order's lock, before anything is stored."""
    from agentvault_registry.routers import guild
    src = inspect.getsource(guild.receive_work_credential)
    assert (src.index("verify_bundle_signature(") < src.index("travel_problem(body.credential") < src.index("_travel_credential_held(db, body)")
            < src.index("INSERT INTO guild_travel_credentials"))
    held = inspect.getsource(guild._travel_credential_held)
    assert held.index("pg_advisory_xact_lock") < held.index("FROM guild_travel_credentials")
