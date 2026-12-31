"""91-QR: every payment between networks is sent in two phases. The older one-way path ('async') is gone: a call that names it
gets one sentence and nothing is looked at or moved, a canary path stored with that name is sent like any other, and the setting
that chose it is retired. The receiving side stays for one release and is tested where it always was."""
from __future__ import annotations

import asyncio
import inspect
import json
import pathlib
import re
import types

import pytest
from fastapi import HTTPException

from agentvault_registry.background_tasks import canary_judge, canary_runner
from agentvault_registry.routers import teg_integration as ti
from agentvault_registry.routers import teg_send
from agentvault_registry.services import payout_outcome as po
from agentvault_registry.services import smart_transfer as st

SENDER = types.SimpleNamespace(id=7, did="did:theprotocol:sbx-a.example:sender", status="active")
RECEIVER = "did:theprotocol:sbx-b.example:payee"
SAID = f"{st.OLDER_PATH_GONE} {po.NO_FUNDS_MOVED}"


def _refused(call):
    with pytest.raises(HTTPException) as e:
        asyncio.run(call)
    assert (e.value.status_code, e.value.detail) == (422, SAID)
    assert po.error_moved_nothing(e.value.status_code, e.value.detail) is True


def test_the_route_refuses_the_older_path_before_it_looks_at_anything():
    route = inspect.unwrap(ti.cross_registry_transfer)
    body = ti.CrossRegistryTransferRequest(receiver_did=RECEIVER, amount="1")
    # no request, no database, no key kept: any step before the refusal would fail on one of these
    _refused(route(body, request=None, backend="async", current_agent=SENDER, db=None, idempotency_key="k-1",
                   http_response=None))


@pytest.mark.parametrize("backend", ["async", " ASYNC "])
@pytest.mark.parametrize("dry_run", [True, False])
def test_smart_send_refuses_it_too_also_as_a_preview(backend, dry_run):
    route = inspect.unwrap(teg_send.smart_send)
    body = teg_send.SmartSendRequest(receiver_did=RECEIVER, amount="1", backend=backend, dry_run=dry_run)
    _refused(route(body, request=None, current_agent=SENDER, db=None, idempotency_key=None, http_response=None))


def test_nothing_in_the_registry_starts_it():
    assert not hasattr(ti, "_cross_registry_transfer_async") and not hasattr(ti, "_emit_cross_frame_async_initiated_events")
    source = inspect.getsource(ti)
    assert "lock-async" not in source and 'environ.get("TEG_CROSS_FRAME_BACKEND"' not in source
    assert "?backend={" not in inspect.getsource(canary_runner) and "?backend={" not in inspect.getsource(st)


_SENDS_IT = re.compile(r"""\?backend=(async|\{|\$\{)|\bbackend(_mode)?\s*[:=]\s*["']async["']""")


def test_no_source_line_sends_the_older_path_or_a_backend_put_together():
    """Every source file of the registry and its console: none builds an address with 'async' or with a backend taken from a value,
    and none sets one to 'async'."""
    src = pathlib.Path(inspect.getfile(ti)).resolve().parents[1]
    found = []
    for path in src.rglob("*"):
        if path.suffix not in (".py", ".vue", ".ts") or ".test." in path.name or {"node_modules", "tests", "locales", "dist"} & set(path.parts):
            continue
        found += [f"{path.relative_to(src)}:{n}: {line.strip()[:120]}"
                  for n, line in enumerate(path.read_text(encoding="utf-8", errors="ignore").splitlines(), 1) if _SENDS_IT.search(line)]
    assert found == []
    assert _SENDS_IT.search('url = f"/x?backend={backend}"') and _SENDS_IT.search("backend_mode: 'async' },"), "the sweep can fail"


@pytest.mark.parametrize("stored", ["2pc", "async", "smartsend"])
def test_a_canary_path_passes_on_what_two_phases_write(stored):
    assert canary_judge._expected_seen({"backend": stored, "tokens_xfer_seen_iso": "2026-12-29T00:00:00Z"}) == (True, [])
    seen, missing = canary_judge._expected_seen({"backend": stored})
    assert seen is False and missing == ["tokens_xfer_seen_iso OR cf_settled_(local|remote)_seen_iso"]


def test_the_setting_that_chose_it_is_retired():
    listed = json.loads((pathlib.Path(__file__).resolve().parents[1] / "config" / "switches.json").read_text(encoding="utf-8"))
    (entry,) = [s for s in listed["switches"] if s.get("name") == "TEG_CROSS_FRAME_BACKEND"]
    assert entry.get("retired") is True and "TEG_CROSS_FRAME_BACKEND" not in listed["config"]


def test_the_pages_offer_one_way_only():
    docs = pathlib.Path(inspect.getfile(st)).resolve().parents[1] / "static" / "new_registry_frontend" / "src" / "assets" / "docs"
    offering = []
    for page in docs.rglob("*.md"):
        for n, line in enumerate(page.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"backend=async|TEG_CROSS_FRAME_BACKEND", line) and not re.search(r"422|No registry starts", line):
                offering.append(f"{page.name}:{n}")
    assert offering == []
