"""The kinds of names a file or a request can call an agent by, one maker for each (tests/test_import_names_v0687*.py).

`NAMES[kind]()` gives a name nobody holds yet, where the kind has more than one. `LEDGERS` are the kinds of the ledger's own accounts and
of the developers' wallets, `KEPT_HERE` the kinds the registry keeps rows of `agents` for itself under."""
from __future__ import annotations

import uuid

from agentvault_registry import identifiers
from agentvault_registry.config import settings

HERE = "here.example"                               # the registry's issuer in these tests


def some(form: str = f"did:theprotocol:{HERE}:{{}}") -> str:
    return form.format(uuid.uuid4())


NAMES = {
    "an agent of this registry": some,
    "an agent of this registry, the older form": lambda: some("did:theprotocol:{}"),
    "an agent of another registry": lambda: some("did:theprotocol:peer.example:{}"),
    "a did:cos agent": lambda: some("did:cos:{}"),
    "a did:wba agent": lambda: f"did:wba:agent.example:{uuid.uuid4().hex}",
    "an organization's treasury": lambda: f"did:theprotocol:orgtreasury-{uuid.uuid4().hex[:8]}",
    "a listing's treasury": lambda: f"did:theprotocol:org-{uuid.uuid4().hex[:8]}-treasury",
    "an exchange's gateway": lambda: f"did:theprotocol:agora-gateway-{uuid.uuid4().hex[:6]}",
    "the ledger's treasury": lambda: settings.TEG_SYSTEM_TREASURY_DID,
    "the ledger's reserve": lambda: "did:theprotocol:teg_system_fx_reserve",
    "the ledger's treasury, in capitals": lambda: "did:theprotocol:TEG_SYSTEM_TREASURY",
    "an escrow account": lambda: f"teg:escrow:{uuid.uuid4()}",
    "a system account": lambda: "did:teg:system",
    "a word of the ledger": lambda: "fee_collector",
    "a developer's wallet": lambda: identifiers.developer_teg_did(f"{uuid.uuid4().hex}@example.org"),
    "no DID at all": lambda: "something else",
}
LEDGERS = ["the ledger's treasury", "the ledger's reserve", "the ledger's treasury, in capitals", "an escrow account", "a system account",
           "a word of the ledger", "a developer's wallet"]
KEPT_HERE = ["an organization's treasury", "a listing's treasury", "an exchange's gateway"]
