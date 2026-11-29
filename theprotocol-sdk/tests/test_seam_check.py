"""V0677 77-S5: check_seam recomputes the auditor's seam verdict (TPSA-SEAM-1.0) and gets the auditor's own classes.

The golden vectors (tests/fixtures/seam, one case per file, written by 77-S3 with each case's moves and verdict by hand from contract v2)
are the contract both sides pass: the auditor's network step and this SDK. The design's proof for S5: check_seam on the two streams
returns the auditor's own classes; one byte changed in the verdict fails its signature.
  - every case: the moves (class and reason) and the body equal the case's expected ones, exactly;
  - the signed case: the row verifies (digest, kid, Ed25519); one byte changed in its payload fails, so does one in its signature;
  - check_seam over the signed case's streams agrees with the published row; one changed amount in a stream makes it disagree;
  - check_seam reads each frame from its published read start to its published position; export_reader pages the export as it is.
The fixtures' folder missing fails, never skips. RED before: no theprotocol.seam.
"""
from __future__ import annotations

import base64
import json
import pathlib

import httpx
import pytest

from theprotocol import seam

FIXTURES = pathlib.Path(__file__).parent / "fixtures" / "seam"


def _cases():
    assert FIXTURES.is_dir(), f"the seam golden vectors are missing: {FIXTURES}"
    files = sorted(FIXTURES.glob("*.json"))
    assert len(files) >= 42, f"{len(files)} seam vectors"
    return [json.loads(p.read_text(encoding="utf-8")) for p in files]


CASES = _cases()
SIGNED = next(c for c in CASES if "row" in c)


def _key(m):
    return (m["path"], m["id"], str(m["from"]), str(m["to"]))


@pytest.mark.parametrize("case", CASES, ids=[c["case"] for c in CASES])
def test_each_vector_recomputes_to_its_moves_and_its_body(case):
    moves, body = seam.compute(case["frames"], case["deadlines_s"], case["computed_at"])
    assert sorted(moves, key=_key) == sorted(case["expected"]["moves"], key=_key)
    assert seam._differences(body, case["expected"]["body"]) == []


def test_the_signed_row_verifies_and_carries_the_body():
    row, jwks = SIGNED["row"], SIGNED["jwks"]
    assert seam.verify_row(row, jwks).ok
    payload = json.loads(row["payload"])
    assert seam.canonical_json(payload) == row["payload"]
    _, body = seam.compute(SIGNED["frames"], SIGNED["deadlines_s"], SIGNED["computed_at"])
    assert seam._differences(body, seam._comparable(payload)) == []


def test_one_byte_changed_in_the_verdict_fails_its_signature():
    row, jwks = SIGNED["row"], SIGNED["jwks"]
    flipped = dict(row, payload=row["payload"].replace('"verdict":"', '"verdict":"x', 1))
    assert seam.verify_row(flipped, jwks).reason == "digest"
    import hashlib
    redigested = dict(flipped, digest=hashlib.sha256(flipped["payload"].encode()).hexdigest())
    assert seam.verify_row(redigested, jwks).reason == "signature"
    sig = bytearray(base64.urlsafe_b64decode(row["signature"] + "=" * (-len(row["signature"]) % 4)))
    sig[0] ^= 0x01
    bad_sig = dict(row, signature=base64.urlsafe_b64encode(bytes(sig)).decode().rstrip("="))
    assert seam.verify_row(bad_sig, jwks).reason == "signature"
    other_kid = dict(row, kid="0" * 16)
    assert seam.verify_row(other_kid, jwks).reason == "unknown_key"


def _reader(case, calls=None, change=None):
    by = {f["frame"]: f["events"] for f in case["frames"]}

    def read(frame, after, upto):
        if calls is not None:
            calls.append((frame, after, upto))
        evs = [json.loads(json.dumps(e)) for e in by[frame] if after < e["seq"] <= upto]
        if change:
            change(frame, evs)
        return evs
    return read


def test_check_seam_agrees_with_the_published_row_and_reads_from_the_published_starts():
    calls = []
    res = seam.check_seam(SIGNED["row"], _reader(SIGNED, calls), jwks=SIGNED["jwks"])
    assert res and res.agrees and res.row.ok, res.differences
    payload = json.loads(SIGNED["row"]["payload"])
    for f in payload["frames"]:
        start = min(f["from_seq"], f["ties_from_seq"] - 1) if f["ties_from_seq"] is not None else f["from_seq"]
        assert (f["frame"], start, f["position"]) in calls
    assert {m["class"] for m in res.moves} == {m["class"] for m in SIGNED["expected"]["moves"]}


def test_one_changed_amount_in_a_stream_makes_check_seam_disagree():
    """The signed case is one matched swap: its send's amount_out raised by a millionth no longer matches the credit leg."""
    def change(frame, evs):
        for e in evs:
            if e["event_type"] == "FxSwapSettled":
                e["data"]["amount_out"] = str(seam._d(e["data"]["amount_out"]) + seam._d("0.000001"))
    res = seam.check_seam(SIGNED["row"], _reader(SIGNED, change=change), jwks=SIGNED["jwks"])
    assert res.row.ok and not res.agrees and not res
    assert any(d.startswith("verdict:") for d in res.differences) and res.body["verdict"] == "breach"
    assert [m["reason"] for m in res.moves] == ["credit_amount"]


def test_export_reader_pages_each_type_from_the_read_start_and_stops_above_the_position():
    stream = [{"seq": s, "event_type": seam.LBC if s % 2 else "FxSwapSettled", "timestamp": "2026-11-26T09:00:00+00:00",
               "data": {"n": s}} for s in range(1, 12)]
    asked = []

    def handler(request: httpx.Request) -> httpx.Response:
        q = request.url.params
        assert request.url.path == "/api/v1/events/export" and request.headers["X-Internal-Key"] == "k"
        since, limit, kind = int(q["since_seq"]), int(q["limit"]), q["event_type"]
        asked.append((kind, since))
        rows = [e for e in stream if e["seq"] > since and e["event_type"] == kind][:limit]
        return httpx.Response(200, json=rows)

    client = httpx.Client(transport=httpx.MockTransport(handler), headers={"X-Internal-Key": "k"})
    read = seam.export_reader("http://store.test", client=client, page=2)
    got = read("a.seam.test", 2, 8)
    assert [e["seq"] for e in got] == [3, 4, 5, 6, 7, 8]
    assert {k for k, _ in asked} == set(seam.TYPES)
    assert all(since >= 2 for _, since in asked)
