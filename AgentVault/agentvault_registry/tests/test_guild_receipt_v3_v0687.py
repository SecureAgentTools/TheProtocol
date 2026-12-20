"""V0687 87-TG: the Guild's receipt and work credential at version 3, without a database (services/guild_receipt_v2).

  - an order awarded to a worker of another network gets version 3: version 2's members and values, and the two networks with the treaty between them.
    Every other order keeps its version (tests/test_guild_receipts_v2_v0677.py holds those, byte for byte);
  - both documents verify, and neither does with one byte changed, a member short, one too many, or two networks that are one;
  - a credential names two networks in version 3, and in no other.
The same on a real database and over the federation's door: test_guild_partner_work_v0687_db.py and test_guild_partner_home_v0687_db.py.
RED on the base: such an order gets version 2, and a claim of version 3 is of no known kind.
"""
from __future__ import annotations

import json

import pytest

from agentvault_registry.services import guild_reputation as gr, track_record as tr
from tests.test_guild_receipts_v2_v0677 import AGREED, ORDER, ROW, SALT, SETTLED_EV, _Db, _filed, _one_byte_changes, _tested, _verdict, signer, v2  # noqa: F401

STAMP = {"home_root": "partner.example.net", "host_root": "ours.example.org", "treaty": "c4" * 32, "governing_policy": "host_frame"}
BAD_STAMPS = [None, "partner.example.net", {}, {k: v for k, v in STAMP.items() if k != "treaty"}, {**STAMP, "more": "x"}, {**STAMP, "home_root": STAMP["host_root"]},
              {**STAMP, "treaty": ""}, {**STAMP, "governing_policy": 5}]
SAYS = "cross_root: {home_root, host_root, treaty, governing_policy} of two networks"
NAMED = {"order_id": "gwo_v2", "worker_did": ORDER["worker_did"], "poster_did": ORDER["poster_did"], "stars": 5, "bounty": "50.0000000000", "currency": "ECU",
         "payee_did": None}


EVENTS = [AGREED, _filed(7, _verdict(_tested(), "passed")), SETTLED_EV]


def receipt(v2, row):
    return v2.receipt_subset(row, 5, v2.facts_from(row, EVENTS, salt=SALT))


async def credential(row):
    return await gr.issue_work_credential(row, stars=5, db=_Db(events={row["id"]: EVENTS}))


@pytest.mark.parametrize("held", [STAMP, json.dumps(STAMP)], ids=["read as an object", "read as text"])
def test_the_receipt_of_work_for_another_network_is_version_2_and_the_two_networks(v2, held):
    row = _tested(cross_root=held)
    two, three = receipt(v2, _tested()), receipt(v2, row)
    assert (v2.version_of(_tested()), v2.version_of(row)) == (2, 3)
    assert three == {**two, "kind": "guild.receipt.v3", "cross_root": STAMP}
    assert v2.receipt_problem(three, tr.receipt_digest(three)) is None


@pytest.mark.parametrize("none", [None, {}, ""])
def test_an_order_without_a_treaty_keeps_its_version(v2, none):
    assert (v2.version_of({**ROW, "cross_root": none}), v2.version_of(_tested(cross_root=none))) == (1, 2)
    assert receipt(v2, _tested(cross_root=none)) == receipt(v2, _tested())


def test_one_that_names_no_test_and_whose_relation_was_never_recorded_still_names_both_networks(v2):
    plain = {**ROW, **ORDER, "cross_root": STAMP}
    assert v2.facts_from(plain, ()) == {"acceptance": None, "party_relation_commitment": None, "cross_root": STAMP}


def test_a_receipt_of_version_3_verifies_as_it_is_and_not_otherwise(v2):
    good = receipt(v2, _tested(cross_root=STAMP))
    digest = tr.receipt_digest(good)
    for name, changed in _one_byte_changes(good):
        assert v2.receipt_problem(changed, digest), name
    for wrong in ({k: v for k, v in good.items() if k != "cross_root"}, {**good, "more": 1}, {**good, "kind": "guild.receipt.v2"}, {**good, "kind": "guild.receipt.v1"},
                  {**good, "kind": "guild.receipt.v4"}):
        assert v2.receipt_problem(wrong, tr.receipt_digest(wrong))
    for stamp in BAD_STAMPS:
        wrong = {**good, "cross_root": stamp}
        assert v2.receipt_problem(wrong, tr.receipt_digest(wrong)) == SAYS, stamp


async def test_the_credential_names_what_its_receipt_names(v2, signer):
    row = _tested(cross_root=STAMP)
    held, good = await credential(row), receipt(v2, row)
    assert (held["kind"], held["cross_root"]) == ("guild.work_credential.v3", STAMP)
    assert v2.credential_problem(held, signer) is None and v2.credential_problem(held, signer, receipt=good) is None
    for name, changed in _one_byte_changes(held):
        assert v2.credential_problem(changed, signer), name
    assert v2.credential_problem(held, signer, receipt={**good, "cross_root": {**STAMP, "treaty": "d5" * 32}}) == \
        "the credential names another engagement than its receipt"
    assert v2.credential_problem(held, signer, receipt=receipt(v2, _tested())) == "the credential is of another version than its receipt"
    assert v2.credential_problem(await credential(_tested()), signer, receipt=good) == "the credential is of another version than its receipt"


async def test_a_credential_names_two_networks_in_version_3_and_in_no_other(v2, signer):
    held = await credential(_tested(cross_root=STAMP))
    assert v2.travel_problem(held, NAMED) is None
    for stamp in BAD_STAMPS:
        assert v2.travel_problem({**held, "cross_root": stamp}, NAMED) == SAYS, stamp
    assert v2.travel_problem({k: v for k, v in held.items() if k != "cross_root"}, NAMED) == \
        "a version 3 credential states the agreed test, the relation's commitment and the two networks"
    for kind in ("guild.work_credential.v1", "guild.work_credential.v2"):
        assert v2.travel_problem({**held, "kind": kind}, NAMED) == "cross_root: only a version 3 credential names two networks", kind
        assert v2.credential_problem({**held, "kind": kind}, signer) == "cross_root: only a version 3 credential names two networks", kind
    for kind in ("guild.receipt.v3", "guild.work_credential.v4", None, ["guild.work_credential.v3"]):
        assert v2.travel_problem({**held, "kind": kind}, NAMED) == \
            "kind: one of guild.work_credential.v1, guild.work_credential.v2, guild.work_credential.v3", kind


async def test_the_listing_and_the_receipt_name_one_digest(v2):
    rows = {"gwo_v2": _tested(cross_root=STAMP), "gwo_home": _tested(id="gwo_home")}
    listed = await v2.facts_for_orders(_Db(columns=rows, events={oid: EVENTS for oid in rows}), list(rows))
    for oid, row in rows.items():
        alone = await v2.facts_for_order(row, db=_Db(events={oid: EVENTS}))
        assert listed[oid] == alone and ("cross_root" in alone) == (oid == "gwo_v2"), oid
