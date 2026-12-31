"""90-HS: a deposit asked again under its key is ended only by what the ledger says after it has looked that key up.

The ledger refuses the sign-in, a bad body and a too fast caller before it looks for the finished move, and a proxy answers for it with
a page of its own: none of these says anything about the first send, whose units may have landed. Its refusal for the balance, a stop
or a hold, and its ledger gate come after the lookup."""
from __future__ import annotations

import asyncio
import pathlib
from decimal import Decimal

import httpx
import pytest

from agentvault_registry.services import exchange_service as svc
from agentvault_registry.services.payout_outcome import ledger_sentence, refused_again

_HERE = pathlib.Path(__file__).resolve()
_LEDGER = _HERE.parents[2] / "agentvault_teg_layer_mvp" / "src" / "teg_core_service"

PAGE = "<html><body><h1>400 Bad Request</h1></body></html>"


class _Resp:
    def __init__(self, body):
        self.body = body

    def json(self):
        if not isinstance(self.body, (dict, list)):
            raise ValueError("no json")
        return self.body


@pytest.mark.parametrize("body,said", [
    ({"detail": "Treasury receive failed"}, "Treasury receive failed"),
    ({"message": "one", "detail": "two"}, "one"),
    ({"detail": {"message": "an object says its message", "code": "x"}}, "an object says its message"),
    ({"detail": [{"msg": "field required"}]}, ""),
    ({"type": "x", "title": "y"}, ""),
    ("<html>", ""),
    ([], ""),
], ids=["detail", "message-first", "object", "list", "nothing", "no-json", "not-an-object"])
def test_the_one_reader_of_a_ledgers_sentence(body, said):
    assert ledger_sentence(_Resp(body)) == said


def _said(sentence):
    """A refusal in the ledger's own form (V0691 90-SM, pinned by its test_refusal_form_90sm): the sentence in `detail`."""
    return {"type": "https://docs.theprotocol.cloud/errors/error", "title": "Refused", "status": 400, "detail": sentence,
            "instance": "/api/v1/exchange/move", "request_id": "r-1"}


AFTER = [(400, _said("Insufficient agent balance for treasury receive")),
         (400, _said("Treasury receive failed")),
         (400, _said("exchange/move transfer failed: Insufficient balance")),
         (403, _said("agent_suspended: the account is suspended and cannot move units; nothing was moved")),
         (423, _said("funds_held: the account's funds are held (hold h1); nothing was moved"))]
BEFORE = [(401, {"detail": "Not authenticated"}),
          (403, _said("Admin access required")),
          (403, {"detail": "Forbidden"}),
          (422, {"detail": [{"msg": "field required"}]}),
          (429, {"detail": "Too many requests"}),
          (400, _said("exchange/move from_did and to_did must differ")),
          (400, PAGE),
          (403, PAGE),
          (404, {"detail": "Not Found"}),
          (409, _said("exchange/move leg in flight for this idempotency key")),
          (500, _said("Treasury receive failed"))]


@pytest.mark.parametrize("status,body", AFTER)
def test_what_the_ledger_says_after_its_lookup_holds_for_every_send_under_the_key(status, body):
    assert refused_again(status, ledger_sentence(_Resp(body))) is True


@pytest.mark.parametrize("status,body", BEFORE)
def test_what_it_says_before_or_what_a_proxy_says_does_not(status, body):
    assert refused_again(status, ledger_sentence(_Resp(body))) is False


def test_the_sentences_are_the_ledgers_own():
    treasury = (_LEDGER / "api" / "v1" / "endpoints_treasury.py").read_text(encoding="utf-8")
    exchange = (_LEDGER / "api" / "v1" / "endpoints_exchange_admin.py").read_text(encoding="utf-8")
    assert '"Insufficient agent balance for treasury receive"' in treasury and '"Treasury receive failed"' in treasury
    assert 'f"exchange/move transfer failed: {e}"' in exchange
    # and the lookup stands before them
    assert treasury.index("_cached = _idem_claim(db, idempotency_key, \"treasury_receive\"") < treasury.index(
        '"Insufficient agent balance for treasury receive"')
    assert exchange.index('ref = f"exref:{request.idempotency_key}"') < exchange.index('f"exchange/move transfer failed: {e}"')


# ── the market's mover carries it (the escrow rail asks the ledger's rows before it sends again) ───────────────────────────────────────────────────

class _Client:
    """httpx.AsyncClient that answers every POST with one (status, body)."""

    def __init__(self, status, body):
        self.status, self.body = status, body

    def __call__(self, *a, **k):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, *a, **k):
        request = httpx.Request("POST", url)
        if isinstance(self.body, str):
            return httpx.Response(self.status, text=self.body, request=request)
        return httpx.Response(self.status, json=self.body, request=request)


def _mover_error(monkeypatch, status, body):
    monkeypatch.setattr(svc.httpx, "AsyncClient", _Client(status, body))
    with pytest.raises(svc.MoverError) as e:
        asyncio.run(svc.ExchangeMover().move("did:x:payer", "@exchange_escrow", Decimal("2"), "order_deposit", "ord-1:dep"))
    return e.value


@pytest.mark.parametrize("status,body", AFTER + BEFORE)
def test_the_market_mover_says_so(monkeypatch, status, body):
    after = (status, body) in AFTER
    assert _mover_error(monkeypatch, status, body).nothing_under_key is after


def test_the_ledger_gates_refusal_holds_too(monkeypatch):
    from agentvault_registry.services import ledger_unavailable as lu

    class _Refusal:
        detail, headers = "the ledger cannot record movements", {"Retry-After": "30"}
    monkeypatch.setattr(lu, "ledger_refusal", lambda resp: _Refusal())
    assert _mover_error(monkeypatch, 503, _said("ledger_unavailable")).nothing_under_key is True
