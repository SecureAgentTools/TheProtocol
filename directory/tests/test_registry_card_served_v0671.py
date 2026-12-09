"""V0671 71-X1 (order gwo_c72e7b51600c5399d6fa5864; DESIGN_2026-11-21_DIRECTORY_REGISTRY_CARDS.md section 3.1): the Directory serves the signed card it
stores for each registry (`Registry.card`), exactly as it stored it, so a registry's reader verifies every card itself (V0663,
services/directory_registries.py). A registry whose card the index never fetched answers null, and so does a stored card that does not parse: the index
serves a whole card or none, never a part.

RED on origin/master (c4dc2142): the Registry type has no `card` field, so the registry's own query fails on `field 'card'` and every row it reads is
unverified (EU's /api/v1/public/directory/registries, 2026-11-21: 6 rows, 0 verified, index_serves_cards false).
"""
import json

from directory.schema import schema
from directory.store import Store

# the query the registry's reader sends (agentvault_registry/services/directory_registries.py INDEX_QUERY), letter for letter
READER_QUERY = "{ registries { name trustDomain tier publicUrl reachable verified cardEpoch lastSyncAt card } }"
CARD = {"registry_card_version": "0.6", "identity": {"registry_name": "EU", "trust_domain": "eu.td", "public_url": "https://eu.example.org"},
        "lifecycle": {"card_etag": "e1"}, "signature": {"alg": "EdDSA", "kid": "k1", "value": "abc"}}


def _store(tmp_path, rows):
    s = Store(str(tmp_path / "d.db"))
    for name, card_json in rows:
        s.upsert_registry(name=name, trust_domain=f"{name.lower()}.td", tier="frame", public_url=f"https://{name.lower()}.example.org",
                          did_namespace=None, verified=1, reason=None, reachable=1, card_epoch="e1", location=None, latitude=None,
                          longitude=None, parent_name=None, federation_status=None, hop=0, last_sync_at=0, last_error=None,
                          agents_indexed=0, card_json=card_json, currency="ECU")
    return s


def _gql(store, q):
    out = schema.execute_sync(q, context_value={"store": store})
    assert not out.errors, out.errors
    return out.data


def test_the_readers_own_query_answers_with_each_stored_card(tmp_path):
    store = _store(tmp_path, [("EU", json.dumps(CARD)), ("ASIA", None)])
    rows = {r["name"]: r for r in _gql(store, READER_QUERY)["registries"]}
    assert rows["EU"]["card"] == CARD                      # exactly as stored: the signature travels with it
    assert rows["ASIA"]["card"] is None                    # never fetched: null, the reader says "the index holds no whole card"


def test_a_stored_card_that_does_not_parse_is_null_never_a_part(tmp_path):
    whole = json.dumps(CARD)
    store = _store(tmp_path, [("EU", whole[: len(whole) // 2]), ("ASIA", json.dumps(["not", "a", "card"]))])
    rows = {r["name"]: r for r in _gql(store, "{ registries { name card } }")["registries"]}
    assert rows["EU"]["card"] is None and rows["ASIA"]["card"] is None


def test_one_registry_answers_its_card_too(tmp_path):
    store = _store(tmp_path, [("EU", json.dumps(CARD))])
    assert _gql(store, '{ registry(name: "EU") { name card } }')["registry"]["card"] == CARD
