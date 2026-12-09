"""V0671 71-X1 (order gwo_c72e7b51600c5399d6fa5864): end to end, the Directory's own answer to the registry's own query, read by the registry's own
reader (agentvault_registry.services.directory_registries.read_registries), verifies a genuine card and refuses a forged one. The index can omit a card,
never vouch for one: the key comes from the origin the card names, so a card the index changed, or made, stays unverified.

It imports the registry's reader, so it runs in the directory image (REQUIRES_REGISTRY).
RED on origin/master (c4dc2142): the index serves no card field, so the registry's query fails and the reader falls back to unverified rows.
"""
REQUIRES_REGISTRY = True

import asyncio
import base64
import copy
import datetime as dt
import json

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from directory.schema import schema
from directory.store import Store


def _b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


class Signer:
    """As a registry signs its card (the same reconstruction the reader verifies; the registry's tests use the same helper)."""

    def __init__(self, kid):
        self.kid, self.key = kid, Ed25519PrivateKey.generate()

    def jwk(self):
        return {"kty": "OKP", "crv": "Ed25519", "kid": self.kid, "x": _b64(self.key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw))}

    def sign(self, card):
        card = copy.deepcopy(card)
        paths = ["registry_card_version", "identity.registry_name", "identity.trust_domain", "identity.public_url", "identity.tier",
                 "lifecycle.card_etag"]
        now = dt.datetime.now(dt.timezone.utc)
        sig = {"alg": "EdDSA", "kid": self.kid, "signed_canonical": paths, "signed_at": now.isoformat(),
               "expires_at": (now + dt.timedelta(hours=1)).isoformat(), "jwks_url": "/.well-known/registry-jwks.json"}
        payload = {}
        for p in paths:
            cur = card
            for part in p.split("."):
                cur = cur.get(part) if isinstance(cur, dict) else None
            payload[p] = cur
        payload["_signed_at"], payload["_expires_at"] = sig["signed_at"], sig["expires_at"]
        sig["value"] = _b64(self.key.sign(json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode()))
        card["signature"] = sig
        return card


def _card(name, td, url):
    return {"registry_card_version": "0.6", "identity": {"registry_name": name, "trust_domain": td, "public_url": url, "tier": "sovereign-mainframe"},
            "operator": {"location_label": "Brussels"}, "fees": {"settlement_currency": "ECU"}, "lifecycle": {"card_etag": "e1"}}


class FakeRedis:
    def __init__(self):
        self.d = {}

    async def get(self, k):
        return self.d.get(k)

    async def set(self, k, v, ex=None, **kw):
        self.d[k] = v
        return True


def test_the_index_answer_verifies_through_the_registrys_own_reader(tmp_path):
    from agentvault_registry.services import directory_registries as dr
    eu, asia = Signer("eu-k1"), Signer("asia-k1")
    eu_card = eu.sign(_card("EU", "eu.td", "https://eu.example.org"))
    forged = copy.deepcopy(asia.sign(_card("ASIA", "asia.td", "https://asia.example.org")))
    forged["identity"]["public_url"] = "https://asia.example.org"
    forged["lifecycle"]["card_etag"] = "changed-by-the-index"          # one signed field changed: the signature no longer holds
    store = Store(str(tmp_path / "d.db"))
    for name, card in (("EU", eu_card), ("ASIA", forged)):
        ident = card["identity"]
        store.upsert_registry(name=name, trust_domain=ident["trust_domain"], tier="frame", public_url=ident["public_url"], did_namespace=None,
                              verified=1, reason=None, reachable=1, card_epoch="e1", location=None, latitude=None, longitude=None, parent_name=None,
                              federation_status=None, hop=0, last_sync_at=0, last_error=None, agents_indexed=0, card_json=json.dumps(card),
                              currency="ECU")
    answer = schema.execute_sync(dr.INDEX_QUERY, context_value={"store": store})
    assert not answer.errors, answer.errors                       # the reader's own query, letter for letter
    rows = answer.data["registries"]
    keys = {"https://eu.example.org": {"keys": [eu.jwk()]}, "https://asia.example.org": {"keys": [asia.jwk()]}}

    async def fetch_jwks(origin):
        return keys[origin]
    out = asyncio.run(dr.read_registries(rows, peers=[], own_public_url="https://here.example.org", redis=FakeRedis(), fetch_jwks=fetch_jwks))
    by_name = {(r.get("name") or r["index"]["name"]): r for r in out["registries"]}
    assert by_name["EU"]["verified"] is True and by_name["EU"]["relation"] == "candidate"
    assert by_name["ASIA"]["verified"] is False                    # the index cannot vouch for a card it changed
    assert out["counts"] == {"index": 2, "read": 2, "verified": 1, "unverified": 1}
