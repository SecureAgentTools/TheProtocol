"""V0677 77-S5: the "Between frames" panel (frontend-src) reads what the auditor's seam route (77-S3) answers, key for key.

The panel is written against the route's shapes in frontend-src/src/types/auditor.ts. This runs the real step on S3's two-frame
world (one matched swap and one with a changed credit, so the verdict carries a finding), asks the real routes, and holds the
types to the answer: every interface lists exactly the keys the auditor sends, so a key renamed on either side fails here and
never as a blank panel. It also holds the panel's class list and verdict words to the auditor's own, and the dashboard to
mounting the panel. The panel's own rules (seamView.ts) are tested in node: frontend-src/tests/seamView.test.mjs.
"""
import asyncio
import json
import os
import re

import pytest

from test_seam_step import FakeCards, _frame, _swap, main, world  # noqa: F401 - the fixtures of S3's step tests

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FE = os.path.join(HERE, "frontend-src", "src")


def _read(*parts):
    with open(os.path.join(FE, *parts), encoding="utf-8") as fh:
        return fh.read()


def _block(src, opener):
    """The text between `opener`'s brace and its matching close brace."""
    i = src.index(opener) + len(opener)
    assert src[i - 1] == "{", opener
    depth, j = 1, i
    while depth:
        depth += {"{": 1, "}": -1}.get(src[j], 0)
        j += 1
    return src[i:j - 1]


def _top_fields(body):
    """The field names at depth 0 of a type body, written one per line or `a: x; b: y` on one line."""
    flat, depth = [], 0
    for ch in body:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        elif depth == 0:
            flat.append(ch)
            continue
        flat.append(" ")
    text = re.sub(r"//[^\n]*", "", "".join(flat))
    return set(re.findall(r"(?:^|[;\n])\s*(\w+)\??:", text))


def _interface(name):
    """The field names of `export interface <name> { ... }` in types/auditor.ts."""
    src = _read("types", "auditor.ts")
    opener = "export interface " + name + " {"
    assert opener in src, f"no interface {name} in types/auditor.ts"
    return _top_fields(_block(src, opener))


def _nested(name, key):
    """The field names of the inline object type `key: { ... }` inside interface <name>."""
    src = _read("types", "auditor.ts")
    body = _block(src, "export interface " + name + " {")
    return _top_fields(_block(body, key + ": {"))


@pytest.fixture()
def answered(world, monkeypatch):
    from fastapi.testclient import TestClient
    w = world

    async def _idle(*a, **k):
        return None
    monkeypatch.setattr(w.step, "run_forever", _idle)
    w.cycle(0); w.cycle(60)
    _swap(w, 1, 1000)
    c, s = w.cases, w.cases.sid(951)
    c.fx_send(w.a, w.b, s, 1200, **c.POOL)
    c.lock(w.a, s, 1204, c.POOL["amount_in"])
    c.credit(w.b, s, 1206, "0.998592")                     # one millionth more than the send says: unequal
    w.cycle(1300); w.cycle(3000)
    with TestClient(w.main.app) as client:
        listing = client.get("/api/auditor/seam").json()
        frames = client.get("/api/auditor/frames").json()
    return listing, frames


def test_the_panel_types_hold_exactly_the_keys_the_route_sends(answered):
    listing, frames = answered
    assert set(listing) == _interface("SeamAnswer")
    assert listing["pairs"], "the world wrote a verdict"
    row = listing["pairs"][0]
    assert set(row) == _interface("SeamRow")
    p = json.loads(row["payload"])
    assert set(p) == _interface("SeamPayload")
    assert p["verdict"] == "breach" and p["findings"], "the changed credit is a finding"
    assert set(p["deadlines_s"]) == _nested("SeamPayload", "deadlines_s")
    assert set(p["invariants"]) == _nested("SeamPayload", "invariants")
    for f in p["frames"]:
        assert set(f) == _interface("SeamFrameRead")
    for fd in p["findings"]:
        assert set(fd) == _interface("SeamFinding")
    cells = [cell for units in p["sums"].values() for cell in units.values()]
    assert cells and all(set(cell) == _interface("SeamCell") for cell in cells)
    assert all("trust_domain" in f for f in frames) and "trust_domain" in _interface("FrameConfig")


def test_unpaired_entries_hold_the_panel_keys(main):
    step = main.seam_step
    step._card_td.clear()
    cards = FakeCards({"http://al-registry:8000": "al.test"})
    frames = [_frame("al", "al.test", "sandbox"), _frame("nt", "", "prod")]
    _, unpaired = asyncio.run(step.form_pairs(frames, cards))
    assert {u["id"] for u in unpaired} == {"al", "nt"}
    for u in unpaired:
        assert set(u) == _interface("SeamUnpaired")


def test_the_panel_class_list_and_verdict_words_are_the_auditors():
    from src.auditor import seam
    view = _read("composables", "seamView.ts")
    block = re.search(r"export const SEAM_CLASSES.*?\n\]", view, re.S).group(0)
    assert tuple(re.findall(r"key: '(\w+)'", block)) == seam.CLASSES
    labels = re.search(r"export function verdictLabel.*?\{(.*?)\} as Record", view, re.S).group(1)
    words = set(re.findall(r"(\w+): '", labels))
    assert {"ok", "warning", "breach", "not_measured"} <= words


def test_the_dashboard_mounts_the_panel_and_the_panel_reads_the_route():
    dash = _read("views", "AuditorDashboard.vue")
    assert "import SeamPanel from '@/components/SeamPanel.vue'" in dash and "<SeamPanel />" in dash
    panel = _read("components", "SeamPanel.vue")
    assert "axios.get('/api/auditor/seam')" in panel and "asSeamAnswer(data)" in panel
