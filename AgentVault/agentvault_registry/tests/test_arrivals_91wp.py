"""91-WP (DESIGN_91AR section 3): a payment from another registry says who paid and from which registry.

The ledger's record holds the payer, the certificate it saw and the sending ledger's name; the registry says which registry that was
in the words of its own peer rows. Nothing here talks to a ledger or a database.
"""
from types import SimpleNamespace

import pytest

from agentvault_registry.services import arrivals

NET, OTHER = "home.test", "away.test"
PAYER = f"did:theprotocol:{OTHER}:11111111-1111-1111-1111-111111111111"
HERE_PAYER = f"did:theprotocol:{NET}:22222222-2222-2222-2222-222222222222"


def row(name, td, kind="frame", status="ACTIVE"):
    return SimpleNamespace(id=name, name=name, status=status, peer_type=kind, trust_domain=td, cached_registry_card=None,
                           base_url=f"https://{name}.example", spiffe_id=None, deactivated_reason=None)


ROWS = [row("Away Network", OTHER), row("lisbon", NET, "cloud_operator"), row("Home Network", NET)]


def named(record, operator=False):
    return arrivals.registry_of(ROWS, record, local_td=NET, operator=operator)


@pytest.mark.parametrize("record, expected", [
    ({"payer": PAYER, "source_identity": f"spiffe://{OTHER}/service/teg-layer", "source_teg_id": "teg-layer"}, "Away Network"),
    ({"payer": HERE_PAYER, "source_identity": f"spiffe://{NET}/operator/lisbon/svid-writer", "source_teg_id": "teg-lisbon"}, "lisbon"),
    ({"payer": PAYER, "source_identity": None, "source_teg_id": "teg-layer"}, "Away Network"),
    ({"payer": HERE_PAYER, "source_identity": None, "source_teg_id": "teg-lisbon"}, "lisbon"),
    ({"payer": "unknown", "source_identity": None, "source_teg_id": "teg-lisbon"}, "lisbon"),
    ({"payer": PAYER, "source_identity": None, "source_teg_id": "registry-layer"}, OTHER),          # which of its registries: not said
    ({"payer": PAYER, "source_identity": f"spiffe://{OTHER}/operator/nobody/svid-writer", "source_teg_id": "teg-nobody"}, OTHER),
    ({"payer": "unknown", "source_identity": None, "source_teg_id": "teg-layer"}, None),            # a network's ledger: another registry
    ({"payer": None, "source_identity": None, "source_teg_id": None}, None),
])
def test_the_registry_that_paid_is_named_from_what_the_record_holds(record, expected):
    assert named(record) == expected


def test_on_an_operator_an_unknown_payer_behind_the_networks_ledger_is_its_own_network():
    assert named({"payer": "unknown", "source_teg_id": "teg-layer"}, operator=True) == "Home Network"


def test_a_ledger_name_is_never_shown():
    for teg in ("teg-layer", "registry-layer", "unknown", ""):
        assert named({"payer": "unknown", "source_teg_id": teg}) not in ("teg-layer", "registry-layer", "unknown")


@pytest.mark.parametrize("note, expected", [
    ("guildref:gwo_0123456789abcdef01234567:xf", {"kind": "order", "id": "gwo_0123456789abcdef01234567", "seq": None}),
    ("ctrref:ctr_0123456789abcdef01234567:m2:xf:7", {"kind": "contract", "id": "ctr_0123456789abcdef01234567", "seq": 2}),
    ("thank you", None), ("guildref:../x:xf", None), ("ref:guildref:gwo_0123456789abcdef01234567:xf", None), (None, None),
])
def test_a_note_names_an_order_or_a_contract_part_only_in_the_exact_form(note, expected):
    assert arrivals.work_of(note) == expected


# ── the history route passes it on ─────────────────────────────────────────

class _Answer:
    status_code = 200

    def __init__(self, rows):
        self.rows = rows

    def json(self):
        return {"transactions": self.rows, "total": len(self.rows), "limit": 10, "offset": 0}


class _Found:
    def __init__(self, ids):
        self.ids = ids

    def scalars(self):
        return SimpleNamespace(all=lambda: self.ids)


async def _history(monkeypatch, ledger_rows, held=()):
    from agentvault_registry.routers import teg_integration as ti

    class Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, *a, **k):
            return _Answer(ledger_rows)

    class Savepoint:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    class Db:
        def begin_nested(self):
            return Savepoint()

        async def execute(self, *a, **k):
            return _Found(list(held))

    async def token(*a, **k):
        return "t"

    async def peers(db):
        return ROWS

    monkeypatch.setattr(ti, "get_teg_token_for_agent", token)
    monkeypatch.setattr(ti, "prepare_teg_headers", lambda *a, **k: {})
    monkeypatch.setattr(ti.httpx, "AsyncClient", Client)
    monkeypatch.setattr(arrivals.peer_identity, "peer_rows", peers)
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", NET)
    return await ti.get_transaction_history(limit=10, offset=0, current_agent=SimpleNamespace(id=1, did=HERE_PAYER), db=Db())


def _tx(n, **more):
    return {"transaction_id": f"tx-{n}", "sender_agent_id": HERE_PAYER, "receiver_agent_id": HERE_PAYER, "amount": "3",
            "fee_amount": "0.1", "status": "completed", "transaction_type": "cross_teg_receive", "timestamp": "2027-01-01T10:00:00Z", **more}


async def test_the_history_names_the_payer_the_registry_and_the_order_it_has(monkeypatch):
    order = "gwo_0123456789abcdef01234567"
    record = {"payer": PAYER, "source_identity": f"spiffe://{OTHER}/service/teg-layer", "source_teg_id": "teg-layer",
              "note": f"guildref:{order}:xf"}
    got = await _history(monkeypatch, [_tx(1, arrival=record), _tx(2), _tx(3, arrival={**record, "note": "thanks"})], held=[order])
    first, older, third = got.transactions
    assert first.arrival.payer == PAYER and first.arrival.registry == "Away Network" and first.arrival.note == f"guildref:{order}:xf"
    assert first.arrival.work.kind == "order" and first.arrival.work.id == order and first.arrival.work.here is True
    assert older.arrival is None and older.sender_agent_id == HERE_PAYER          # an older ledger, or no record: as before
    assert third.arrival.work is None and third.arrival.note == "thanks"
    assert first.sender_agent_id == HERE_PAYER, "the payer never stands as the sender: the intro payment's check reads that"


async def test_an_order_this_registry_does_not_have_gets_no_link(monkeypatch):
    record = {"payer": PAYER, "source_teg_id": "teg-layer", "note": "guildref:gwo_0123456789abcdef01234567:xf"}
    got = await _history(monkeypatch, [_tx(1, arrival=record)], held=[])
    assert got.transactions[0].arrival.work.here is False


async def test_a_payer_the_ledger_calls_unknown_is_no_name(monkeypatch):
    got = await _history(monkeypatch, [_tx(1, arrival={"payer": "unknown", "source_teg_id": "teg-lisbon"})])
    assert got.transactions[0].arrival.payer is None and got.transactions[0].arrival.registry == "lisbon"
