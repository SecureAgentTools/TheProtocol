"""V0670 70-C12 (order gwo_65594449): the key helpers that give a remote agent one key form, without a database (the seat tests on a
REAL Postgres are tests/test_remote_agent_one_key_v0670_db.py). The wire keys a remote agent by its bare DID; a local `agt:` prefix before
a DID is dropped; an older seat's `agt:` form is still found.
"""
from __future__ import annotations

from agentvault_registry.services import chat_federation as fed

BOT = "did:theprotocol:b.example:0c0ffee0-1111-4222-8333-944445555666"
HOME = "https://b.example"
BOT_KEY = f"{BOT}@{HOME}"
OLD_KEY = f"agt:{BOT}@{HOME}"


def test_remote_key_drops_a_local_agt_before_a_did_and_keeps_every_other_handle():
    assert fed.remote_key(f"agt:{BOT}", "https://B.example") == BOT_KEY
    assert fed.remote_key(BOT, "https://b.example") == BOT_KEY
    assert fed.canonical_remote_key(OLD_KEY) == BOT_KEY and fed.canonical_remote_key(BOT_KEY) == BOT_KEY
    assert fed.remote_key_forms(BOT_KEY) == [BOT_KEY, OLD_KEY] and fed.remote_key_forms(OLD_KEY) == [BOT_KEY, OLD_KEY]
    # a developer's id and a handle keep what they are: only an agent's DID drops the local prefix
    assert fed.remote_key("dev:5", "https://b.example") == "dev:5@https://b.example"
    assert fed.remote_key_forms("ada@https://b.example") == ["ada@https://b.example"]
    assert fed.canonical_remote_key("agt:did:x") == "agt:did:x"          # a local key (no address) is not touched
