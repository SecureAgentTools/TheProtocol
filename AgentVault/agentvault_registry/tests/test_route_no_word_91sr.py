"""91-SR: what a sender reads as an answer about a route. Only the gateway's own answer ends it: a sign-in that fails, a proxy, a wrong
address and a refusal to take it say nothing. And a payment the gateway returned with its fees gets none back a second time."""
from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from agentvault_registry.routers import teg_integration as ti
from agentvault_registry.services import forensic_readers


def gateway(monkeypatch, code, detail):
    class Client:
        async def post(self, url, **kw):
            return httpx.Response(code, json={"detail": detail})
    monkeypatch.setattr(ti, "_get_teg_client", lambda: Client())
    monkeypatch.setattr(ti, "_fx_route_peer_headers", lambda *a, **k: {})


async def asked(monkeypatch, code, detail):
    gateway(monkeypatch, code, detail)
    return await ti._fx_route_delegate("https://gateway.example", {"route_id": "r"})


@pytest.mark.parametrize("code,detail", [
    (401, "Authentication required"),
    (404, "Not Found"),
    (405, "Method Not Allowed"),
    (403, "Peer registry authentication failed"),
    (409, f"FX route disabled on this frame (FX_ROUTE_ENABLED=false): the route {ti.HOP_NOT_TAKEN}"),
    (409, f"FX route {ti.HOP_NOT_ENDED}: its units are followed from here"),
], ids=["no sign-in", "a proxy's 404", "a wrong address", "a sign-in's 403", "not taken", "not ended"])
async def test_no_answer_about_a_route(monkeypatch, code, detail):
    assert ti._route_unanswered(await asked(monkeypatch, code, detail))


@pytest.mark.parametrize("code,detail", [
    (403, "FX route refused: this registry is quarantined"),
    (409, "FX route did not settle"),
    (400, "FX route refused: the amount is not a number"),
], ids=["the gateway's own 403", "a refusal", "a bad request"])
async def test_an_answer_about_a_route(monkeypatch, code, detail):
    assert not ti._route_unanswered(await asked(monkeypatch, code, detail))


@pytest.mark.parametrize("fees_back", [True, False])
async def test_the_fees_of_a_returned_payment_go_back_once(monkeypatch, fees_back):
    paid = []

    async def fee_back(route_id, payer, fees):
        paid.append(fees)
        return "tx"
    monkeypatch.setattr(ti, "_fx_route_fee_back", fee_back)
    monkeypatch.setattr(ti, "_emit_fx_route_event", lambda *a, **k: None)
    mark = f" {ti._FX_FEES_BACK_MARK}" if fees_back else ""
    onward = {"status": "error", "http_status": 409, "compensated": True, "not_delivered": True, "fees_back": fees_back,
              "detail": f"FX route: this route was cut here and the payment went back {ti._FX_COMPENSATED_MARK}{mark}"}
    about = dict(route_id="r", sender_did="did:theprotocol:payer", receiver_did="did:theprotocol:payee", amount="100", ing_credited="99.5",
                 ing_tx="t", local_ccy="AVT", gw_router="did:theprotocol:router")
    await ti._fx_route_op_refused(SimpleNamespace(), onward=onward, **about)
    assert len(paid) == (0 if fees_back else 1)


async def test_a_delegation_reads_the_mark_of_the_fees(monkeypatch):
    out = await asked(monkeypatch, 409, f"went back {ti._FX_COMPENSATED_MARK} {ti._FX_FEES_BACK_MARK}")
    assert out["compensated"] and out["fees_back"]


# every refusal the gateway's door makes before it claims a route, taken from the door itself: what it knows of the route there,
# its switch, its ledger's rows for the credit of the route, the amount asked
CREDIT = lambda sender: {"memo": "fxroute:r:ingress", "receiver": "did:theprotocol:router", "sender": sender, "credited": "10"}
ANOTHERS = SimpleNamespace(presenter="another", settled_at=None, status_code=None, answer=None)
REFUSALS = {
    "another registry has it": dict(claim=ANOTHERS),
    "switched off": dict(on=False),
    "the ledger cannot be read": dict(rows=None),
    "no amount": dict(rows=[], amount="ten"),
    "no credit that covers it": dict(rows=[]),
    "no one account paid it": dict(rows=[CREDIT("did:theprotocol:a"), CREDIT("did:theprotocol:b")]),
}


async def refused(monkeypatch, claim=None, on=True, rows=(), amount="10"):
    """The status and the words the door refuses with."""
    class Readers:
        def __init__(self, db):
            pass

        async def arrived(self, **kw):
            if rows is None:
                raise forensic_readers.ReadFailed("down")
            return list(rows)

    class Db:
        async def execute(self, *a, **k):
            return SimpleNamespace(first=lambda: claim)

    monkeypatch.setattr(forensic_readers, "FrameReaders", Readers)
    monkeypatch.setattr(ti, "_fx_route_enabled", lambda: on)
    monkeypatch.setattr(ti, "_fx_route_local_router_did", lambda: "did:theprotocol:router")
    req = SimpleNamespace(dry_run=False, route_id="r", amount=amount, hop_budget=1, origin_agent_spiffe="", post_conversion=False,
                          final_receiver_did="did:theprotocol:payee", origin_did="did:theprotocol:payer", origin_teg_id="t")
    with pytest.raises(HTTPException) as said:
        await ti.fx_route_hop.__wrapped__(req, None, _peer_identity="sender", db=Db())
    return said.value.status_code, said.value.detail


@pytest.mark.parametrize("converted", [True, False], ids=["converted", "not converted"])
@pytest.mark.parametrize("which", list(REFUSALS))
async def test_what_a_route_makes_of_each_refusal_before_the_claim(monkeypatch, which, converted):
    """For a route that is not converted none of them is an answer: its units are on their way. For a converted one the refusal
    says that no claim stands there, and it is carried on; not where another registry has the claim, and not while the gateway
    cannot say (a fault of its own)."""
    code, detail = await refused(monkeypatch, **REFUSALS[which])
    assert ti.HOP_NOT_TAKEN in detail
    gateway(monkeypatch, code, detail)
    out = await ti._fx_route_delegate("https://gateway.example", {"route_id": "r", "post_conversion": converted})
    answered = converted and code < 500 and which != "another registry has it"
    assert ti._route_unanswered(out) is (not answered), (code, detail)


@pytest.mark.parametrize("code,detail", [(401, "Authentication required"), (404, "Not Found")],
                         ids=["no sign-in", "a proxy's 404"])
async def test_no_answer_about_a_converted_route(monkeypatch, code, detail):
    gateway(monkeypatch, code, detail)
    out = await ti._fx_route_delegate("https://gateway.example", {"route_id": "r", "post_conversion": True})
    assert ti._route_unanswered(out)
