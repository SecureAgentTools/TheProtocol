"""V0692 92-CN point 5: a registry that refuses the contract pull time after time is asked once an hour (DESIGN_92CN.md)."""
import pytest

from agentvault_registry.background_tasks import contract_xframe_worker as worker
from agentvault_registry.services import contract_xframe as xf
from agentvault_registry.services import exchange_passport


@pytest.fixture
def net(monkeypatch):
    """Two registries of this one's list: what each answers, how often each was asked, and the clock."""
    state = {"says": {"Sister": 200, "Stranger": 401}, "asked": {"Sister": 0, "Stranger": 0}, "now": 1000.0}

    async def peers(db):
        return list(state["says"])

    async def asked(db, name, method, path, body=None, **kw):
        state["asked"][name] += 1
        if state["says"][name] is None:
            raise ConnectionError("unreachable")
        return state["says"][name], {"contracts": []}

    monkeypatch.setattr(xf, "active_peer_names", peers)
    monkeypatch.setattr(exchange_passport, "peer_request", asked)
    monkeypatch.setattr(worker.time, "monotonic", lambda: state["now"])
    monkeypatch.setattr(worker, "_refusing", {})
    return state


async def _passes(net, n, apart=300.0):
    for _ in range(n):
        net["now"] += apart
        await worker._bootstrap_from_peers(None)


@pytest.mark.parametrize("code", [401, 403, 404])
async def test_a_refusing_registry_is_asked_once_an_hour(net, code):
    net["says"]["Stranger"] = code
    await _passes(net, 8)
    assert net["asked"] == {"Sister": 8, "Stranger": 3}
    await _passes(net, 1, apart=3600)
    assert net["asked"]["Stranger"] == 4
    await _passes(net, 6)
    assert net["asked"]["Stranger"] == 4


async def test_once_it_answers_it_is_asked_every_time_again(net):
    await _passes(net, 3)
    net["says"]["Stranger"] = 200
    await _passes(net, 1, apart=3600)
    await _passes(net, 4)
    assert net["asked"]["Stranger"] == 8
    net["says"]["Stranger"] = 401          # and three new refusals before it waits again
    await _passes(net, 5)
    assert net["asked"]["Stranger"] == 11


async def test_one_that_is_only_unreachable_stays_as_it_is(net):
    net["says"]["Stranger"] = None
    await _passes(net, 7)
    assert net["asked"]["Stranger"] == 7
    net["says"]["Stranger"] = 502
    await _passes(net, 5)
    assert net["asked"]["Stranger"] == 12
