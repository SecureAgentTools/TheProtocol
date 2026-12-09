"""V0682 82-S3 (F10): the forensics trace route puts the transaction id into the store's URL as one encoded segment.

GET /admin/forensics/trace/{transaction_id} proxies to the frame's own event store with the internal key. It wrote the id
into the store's URL as it came, while its sibling, the read by aggregate, encodes its value (core.path_segment.seg). A
`?` or `#` in the id ended the path early, so the store answered a different question than the one asked, under the
registry's internal key: `x?limit=5000` traced `x` with another limit. The id is one encoded segment now, like every
other value this router puts into a store path.

RED on S2's tip (0c6be0486): the trace route sends the raw id, and the gate names its URL. Controls: an id with nothing
to encode reaches the store unchanged; the gate's reader finds a raw path value in a sample and passes an encoded one.
"""
from __future__ import annotations

import inspect
import re
from types import SimpleNamespace

import pytest

from agentvault_registry.core.path_segment import seg
from agentvault_registry.routers import admin_health

HOSTILE = ["tx-1?limit=5000", "tx-1#part", "tx%2Fone", "..", "tx 1&order=asc"]


@pytest.fixture()
def calls(monkeypatch):
    seen = []

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, headers=None, params=None):
            seen.append(url)
            return SimpleNamespace(status_code=200, json=lambda: {"events": [], "count": 0})

    monkeypatch.setattr(admin_health.httpx, "AsyncClient", _Client)
    monkeypatch.setenv("EVENT_STORE_URL", "http://event-store:8200")
    return seen


async def _trace(txid: str):
    return await admin_health.forensics_trace(transaction_id=txid, frame="local", _admin=SimpleNamespace(id=1))


@pytest.mark.parametrize("txid", HOSTILE)
async def test_the_transaction_id_is_one_encoded_segment(calls, txid):
    await _trace(txid)
    assert calls == [f"http://event-store:8200/api/v1/forensics/trace/{seg(txid)}"], calls
    assert "?" not in calls[0] and "#" not in calls[0] and "/../" not in calls[0] and not calls[0].endswith("/..")


async def test_control_a_plain_id_reaches_the_store_unchanged(calls):
    await _trace("3f1c9e4a-0d2b-4d6e-9a51-7c2e8b1f0a44")
    assert calls == ["http://event-store:8200/api/v1/forensics/trace/3f1c9e4a-0d2b-4d6e-9a51-7c2e8b1f0a44"]


# A store URL that puts a value into its path: f"{event_store_url}/...{value}...", the value written raw.
_RAW_PATH_VALUE = re.compile(r'f"\{event_store_url\}/[^"?]*\{(?!seg\()[^}]+\}')


def raw_path_values(src: str) -> list:
    return _RAW_PATH_VALUE.findall(src)


def test_every_store_path_value_in_the_router_goes_through_seg():
    assert raw_path_values(inspect.getsource(admin_health)) == []


def test_control_the_gate_finds_a_raw_path_value_and_passes_an_encoded_one():
    sample = (
        'a = f"{event_store_url}/api/v1/forensics/trace/{transaction_id}"\n'
        'b = f"{event_store_url}/api/v1/events/aggregate/{seg(aggregate_id)}"\n'
        'c = f"{event_store_url}/api/v1/forensics/search"\n'
    )
    assert raw_path_values(sample) == ['f"{event_store_url}/api/v1/forensics/trace/{transaction_id}']
