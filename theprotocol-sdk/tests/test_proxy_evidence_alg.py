"""87-HK: the evidence export signed by a key in a chip: the algorithm is named and has to fit the key, the chip signs beside the
event loop with the lines in their order, and a line the chip could not sign is signed later. The chip is a stand-in here; the
export with both real interfaces is in test_keys_in_a_chip.py."""
import asyncio
import hashlib
import json
import logging

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

import chips
import proxy_fake as F
from theprotocol.proxy import evidence as E
from theprotocol.proxy.plugins import Event, PluginError, Record, Retry
from theprotocol.proxy.testing import FakeContext

DID = "did:theprotocol:test:proxy"


@pytest.fixture
def chip(monkeypatch):
    return chips.StandIn(monkeypatch)


def a_file(tmp_path, name="evidence.pem"):
    E.keygen(str(tmp_path / name))
    return (tmp_path / name).read_text()


def sink(tmp_path, pem, ctx=None, **cfg):
    ctx = ctx or FakeContext()
    ctx._secrets.update({"file:key": pem, "file:password": "for this key"})
    return E.EvidenceSink({"dir": str(tmp_path / "export"), "signing_key": "file:key", **cfg}, ctx)


def ev(n):
    return Event(event_id=f"e{n}", event_type="t", aggregate_id="a", data={"n": n})


async def filled(tmp_path, pem, n=2, **cfg):
    s = sink(tmp_path, pem, **cfg)
    await s.start()
    for i in range(1, n + 1):
        await s.deliver(ev(i), key=f"k{i}", dry_run=False)
    return s


def manifest(tmp_path):
    return json.loads((tmp_path / "export" / E.MANIFEST).read_text())


def lines(tmp_path):
    return [json.loads(ln) for f in sorted((tmp_path / "export").glob("evidence-*.jsonl")) for ln in f.read_text().splitlines()]


def problems(tmp_path, **kw):
    return E.verify(str(tmp_path / "export"), **kw)[0]


def rewritten(tmp_path, key, **change):
    """The manifest with some fields changed (None: taken out), signed again by `key`."""
    doc = {k: v for k, v in {**manifest(tmp_path), **change}.items() if v is not None}
    (tmp_path / "export" / E.MANIFEST).write_text(json.dumps(E.sign_manifest(doc, key)))


# ── the algorithm ────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_an_export_names_its_algorithm_and_one_made_before_holds_as_it_did(tmp_path):
    pem = a_file(tmp_path)
    await filled(tmp_path, pem)
    assert manifest(tmp_path)["alg"] == "Ed25519" and problems(tmp_path) == []
    rewritten(tmp_path, pem, alg=None)                  # what a release before this field wrote
    found, summary = E.verify(str(tmp_path / "export"), public_key=E.public_key_of(pem))
    assert found == [] and summary["alg"] == "Ed25519" and "alg" not in manifest(tmp_path)


async def test_an_export_signed_in_a_chip_is_es256(tmp_path, chip):
    await filled(tmp_path, chip.pem)
    m = manifest(tmp_path)
    point = chip.private.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.CompressedPoint)
    assert m["alg"] == "ES256" and E.base64.b64decode(m["public_key"]) == point
    assert m["key_id"] == hashlib.sha256(point).hexdigest()[:16]
    found, summary = E.verify(str(tmp_path / "export"), public_key=m["public_key"])
    assert found == [] and (summary["lines"], summary["alg"], summary["key_id"]) == (2, "ES256", m["key_id"])


@pytest.mark.parametrize("where", ["a chip's key", "a file's key"])
async def test_a_signature_whose_algorithm_does_not_fit_its_key_is_refused(tmp_path, chip, where):
    """The signature itself is right each time, over the manifest with the wrong name in it."""
    pem = chip.pem if where == "a chip's key" else a_file(tmp_path)
    await filled(tmp_path, pem)
    key = E.signing_key(pem)
    rewritten(tmp_path, key)
    assert problems(tmp_path) == []
    for alg in (["Ed25519", None] if key.alg == "ES256" else ["ES256"]) + ["none", "RS256", "", 7]:
        rewritten(tmp_path, key, alg=alg)
        assert problems(tmp_path) == ["manifest.json: the signature does not verify with its public key"], alg


async def test_a_key_of_another_type_is_refused_at_the_start(tmp_path, chip):
    p256 = ec.generate_private_key(ec.SECP256R1()).private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                                 serialization.NoEncryption()).decode()
    with pytest.raises(PluginError, match="is not an Ed25519 key"):
        await sink(tmp_path, p256).start()
    chip.private = ec.generate_private_key(ec.SECP256R1())
    chip.goes("no TPM answers here")
    with pytest.raises(PluginError, match="the evidence signing key cannot be used: no TPM answers here"):
        await sink(tmp_path, chip.pem).start()
    chip.is_back()
    chip.mute = "the TPM did not sign"
    with pytest.raises(PluginError, match="the evidence signing key cannot be used: the TPM did not sign"):
        await sink(tmp_path, chip.pem).start()
    assert not (tmp_path / "export").exists()


async def test_the_start_says_that_a_chip_signs_and_how_long_it_takes(tmp_path, chip, caplog):
    chip.takes = 0.03
    caplog.set_level(logging.INFO)
    s = sink(tmp_path, chip.pem, key_password="file:password")
    await s.start()
    [said] = [r.proxy for r in caplog.records if "signed in a chip" in r.getMessage()]
    assert said["chip"] == "pkcs11" and said["key_id"] == E.key_id_of(E.public_key_of(s._signs_with())) and 30 <= said["signature_ms"] < 5000
    assert chip.passwords == ["for this key"]
    caplog.clear()
    await sink(tmp_path, a_file(tmp_path)).start()
    assert not caplog.records


# ── whose key it is ──────────────────────────────────────────────────────────────────────────────────────────────────

async def test_a_manifest_that_names_the_pinned_key_and_is_signed_by_another_is_refused(tmp_path):
    """The line after the last anchor is under the manifest's signature alone: it is the signer's key that counts, not its claim."""
    pem, other = a_file(tmp_path), a_file(tmp_path, "other.pem")
    s = await filled(tmp_path, pem, n=1)
    anchor = await s.anchor(offset_ms=0)
    await s.deliver(ev(2), key="k2", dry_run=False)
    pinned = {"key_id": anchor["key_id"], "public_key": anchor["public_key"], "pinned_at": "2026-12-20T00:00:00Z"}
    listing = {"agent_did": DID, "keys": [pinned], "anchors": [{k: v for k, v in anchor.items() if k != "public_key"}]}
    assert problems(tmp_path, anchors=listing) == []
    [f] = (tmp_path / "export").glob("evidence-*.jsonl")
    first, second = lines(tmp_path)
    forged = E.entry_for(2, "k2", {**second["event"], "data": {"n": 99}}, second["received_at"], first["hash"])
    f.write_text(E.canonical(first) + "\n" + E.canonical(forged) + "\n")
    listed = [{**manifest(tmp_path)["files"][0], "last_hash": forged["hash"], "sha256": hashlib.sha256(f.read_bytes()).hexdigest()}]
    rewritten(tmp_path, other, files=listed, head={"seq": 2, "hash": forged["hash"]}, public_key=E.public_key_of(other))
    assert problems(tmp_path, anchors=listing) == [
        f"manifest.json: it names key {anchor['key_id']} and is signed by {E.key_id_of(E.public_key_of(other))}"]


# ── anchors ──────────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_an_anchor_names_its_algorithm_only_when_it_is_not_ed25519(tmp_path, chip):
    old = await (await filled(tmp_path / "file", a_file(tmp_path), n=1)).anchor()
    new = await (await filled(tmp_path / "chip", chip.pem, n=1)).anchor()
    assert "alg" not in old and E.anchor_signature_ok(old, old["public_key"])
    assert new["alg"] == "ES256" and len(E.base64.b64decode(new["public_key"])) == 33 and E.anchor_signature_ok(new, new["public_key"])
    assert new["key_id"] == E.key_id_of(new["public_key"])
    for wrong in ({k: v for k, v in new.items() if k != "alg"}, {**new, "alg": "Ed25519"}, {**new, "seq": 2}, {**new, "sig": old["sig"]}):
        assert not E.anchor_signature_ok(wrong, new["public_key"])
    assert not E.anchor_signature_ok({**old, "alg": "ES256"}, old["public_key"])
    assert not E.anchor_signature_ok(new, old["public_key"]) and not E.anchor_signature_ok(old, new["public_key"])


async def test_an_export_holds_against_the_anchors_of_a_chips_key(tmp_path, chip):
    s = await filled(tmp_path, chip.pem)
    a = await s.anchor()
    listing = {"agent_did": DID, "keys": [{"key_id": a["key_id"], "public_key": a["public_key"], "alg": "ES256"}],
               "anchors": [{k: v for k, v in a.items() if k != "public_key"}]}
    found, summary = E.verify(str(tmp_path / "export"), anchors=listing)
    assert found == [] and summary["anchors"]["checked"] == 1 and summary["anchors"]["manifest_as_anchored"] is True
    ed = E.public_key_of(a_file(tmp_path))
    listing["keys"][0]["public_key"] = ed               # a registry that pinned another key under this id
    assert any("its signature does not verify under that key" in p for p in problems(tmp_path, anchors=listing))


# ── the chip and the event loop ──────────────────────────────────────────────────────────────────────────────────────

async def test_a_chip_signs_beside_the_event_loop_and_the_lines_keep_their_order(tmp_path, chip):
    s = await filled(tmp_path, chip.pem, n=0)
    chip.takes, turns = 0.05, 0

    async def others():
        nonlocal turns
        while True:
            turns += 1
            await asyncio.sleep(0.001)
    beside = asyncio.ensure_future(others())
    out = await asyncio.gather(*(s.deliver(ev(n), key=f"k{n}", dry_run=False) for n in range(1, 7)), s.anchor())
    assert [x["key"] for x in lines(tmp_path)] == [f"k{n}" for n in range(1, 7)] and problems(tmp_path) == []
    assert out[-1]["seq"] == 6 and out[-1]["hash"] == lines(tmp_path)[-1]["hash"]
    assert chip.most == 1, "one signature after another"
    for what in (lambda: s.deliver(ev(7), key="k7", dry_run=False), s.anchor):
        turns = 0
        await what()
        assert turns > 4, f"the proxy stood still while the chip signed for 50 ms ({turns} turns)"
    beside.cancel()


async def test_a_signature_whose_task_was_cancelled_does_not_meet_the_next_one(tmp_path, chip):
    s = await filled(tmp_path, chip.pem, n=1)
    chip.takes = 0.1
    cut = asyncio.ensure_future(s.deliver(ev(2), key="k2", dry_run=False))
    for _ in range(2000):
        if chip.now:
            break
        await asyncio.sleep(0.001)
    assert chip.now == 1, "the chip signs beside the event loop"
    cut.cancel()                                        # the proxy stops while the chip signs, and then writes what waits
    await s.deliver(ev(3), key="k3", dry_run=False)
    with pytest.raises(asyncio.CancelledError):
        await cut
    assert chip.most == 1 and [x["key"] for x in lines(tmp_path)] == ["k1", "k2", "k3"] and problems(tmp_path) == []


async def test_a_line_the_chip_could_not_sign_is_kept_and_signed_later(tmp_path, chip):
    s = await filled(tmp_path, chip.pem, n=1)
    chip.goes("no token is in the reader")
    with pytest.raises(Retry, match="the evidence was not signed: .*no token is in the reader"):
        await s.deliver(ev(2), key="k2", dry_run=False)
    assert len(lines(tmp_path)) == 2 and manifest(tmp_path)["head"]["seq"] == 1
    assert "no token is in the reader" in await s.signed()
    with pytest.raises(Retry, match="the evidence was not signed: .*no token is in the reader"):
        await s.anchor()                                # no anchor names a line that is not signed
    chip.is_back()
    assert await s.signed() is None and problems(tmp_path) == [] and manifest(tmp_path)["head"]["seq"] == 2
    signed = chip.signed
    assert (await s.deliver(ev(2), key="k2", dry_run=False)).status == "done" and await s.signed() is None
    assert len(lines(tmp_path)) == 2 and chip.signed == signed, "nothing is signed twice"


async def test_an_anchor_the_chip_could_not_sign_is_made_the_next_time(tmp_path, chip):
    s = await filled(tmp_path, chip.pem, n=1)
    chip.goes("no token is in the reader")
    with pytest.raises(Retry, match="the anchor was not signed: no token is in the reader"):
        await s.anchor()
    chip.is_back()
    a = await s.anchor()
    assert a["seq"] == 1 and E.anchor_signature_ok(a, a["public_key"])


async def test_a_line_that_comes_while_the_chip_signs_the_one_before_is_not_taken_for_signed(tmp_path, chip):
    s = await filled(tmp_path, chip.pem, n=0)
    chip.takes, chip.left = 0.05, 1
    first = asyncio.ensure_future(s.deliver(ev(1), key="k1", dry_run=False))
    for _ in range(2000):
        if chip.now:
            break
        await asyncio.sleep(0.001)
    with pytest.raises(Retry, match="it went after that signature"):
        await s.deliver(ev(2), key="k2", dry_run=False)
    assert (await first).status == "done" and manifest(tmp_path)["head"]["seq"] == 1
    assert "it went after that signature" in await s.signed()
    chip.left = None
    chip.is_back()
    assert await s.signed() is None and manifest(tmp_path)["head"]["seq"] == 2 and problems(tmp_path) == []


async def test_a_line_delivered_again_is_signed_when_it_was_not(tmp_path, chip):
    s = await filled(tmp_path, chip.pem, n=0)
    chip.goes("away")
    with pytest.raises(Retry):
        await s.deliver(ev(1), key="k1", dry_run=False)
    chip.is_back()
    assert (await s.deliver(ev(1), key="k1", dry_run=False)).status == "done"
    assert len(lines(tmp_path)) == 1 and problems(tmp_path) == []


async def test_the_next_start_signs_the_proxys_own_last_line_and_no_other(tmp_path, chip):
    s = await filled(tmp_path, chip.pem, n=1)
    chip.goes("away")
    with pytest.raises(Retry):
        await s.deliver(ev(2), key="k2", dry_run=False)
    chip.is_back()                                    # the proxy was stopped here
    [f] = (tmp_path / "export").glob("evidence-*.jsonl")
    own = f.read_text()
    first, second = lines(tmp_path)
    other = E.entry_for(2, "k2", {**second["event"], "data": {"n": 99}}, second["received_at"], first["hash"])
    f.write_text(E.canonical(first) + "\n" + E.canonical(other) + "\n")
    await sink(tmp_path, chip.pem, s.ctx).start()
    assert manifest(tmp_path)["head"]["seq"] == 1, "somebody wrote this line while the proxy was stopped: it is not signed"
    f.write_text(own)
    await sink(tmp_path, chip.pem, s.ctx).start()
    assert manifest(tmp_path)["head"]["seq"] == 2 and problems(tmp_path) == []
    signed = chip.signed
    await sink(tmp_path, chip.pem, s.ctx).start()
    assert chip.signed == signed + 1, "a start with everything signed signs its check alone"


async def test_a_dry_run_asks_the_chip_and_writes_nothing(tmp_path, chip):
    s = sink(tmp_path, chip.pem, FakeContext(dry_run=True))
    await s.start()
    assert (await s.deliver(ev(1), key="k1", dry_run=True)).status == "dry_run" and await s.anchor() is None
    assert chip.signed == 1 and not (tmp_path / "export").exists()


# ── the proxy around it ──────────────────────────────────────────────────────────────────────────────────────────────

async def test_no_work_goes_out_while_the_chip_does_not_sign(tmp_path, chip, monkeypatch):
    from theprotocol.proxy import plugins
    from theprotocol.proxy.runtime import Proxy
    from theprotocol.proxy.spec import parse
    monkeypatch.setitem(plugins.BUILTINS["source"], "list_source", "proxy_fake:ListSource")
    (tmp_path / "evidence.pem").write_text(chip.pem)
    doc = F.spec_doc(tmp_path, items=[], sinks={"export": {"type": "evidence", "config": {
        "dir": str(tmp_path / "export"), "signing_key": "file:evidence.pem"}}},
        mappings=[{"name": "reading", "version": 1, "from": "feed", "to": "attest", "fields": {"value": "$.payload.v", "id": "$.record_id"}}])
    doc["evidence"] = {"sink": "export", "record": ["delivered", "spec", "breaker"], "hold_work": True}
    reg = F.FakeRegistry()
    p = Proxy(parse(doc, base=tmp_path), transport=reg.transport, service=False, poll_s=0.01)
    p.evidence_probe_s = (3600.0, 3600.0)
    await p.start()
    try:
        await p.evidence_tick()
        assert p.evidence_down is None and problems(tmp_path) == []
        chip.goes("no token is in the reader")
        p._evidence("breaker", {"mapping": "reading", "state": "stopped"})
        assert await p.evidence_flush() == 0 and "no token is in the reader" in p.evidence_down["why"]
        p._evidence_queue.clear()                       # nothing waits any more: the folder is fine, and a line is still unsigned
        await p.evidence_tick()
        await p.ingest("feed", Record(record_id="r1", payload={"v": 1}))
        assert "no token is in the reader" in p.evidence_down["why"] and await p.dispatch_once() == 0 and reg.effects == []
        chip.is_back()
        await p.evidence_tick()
        assert p.evidence_down is None and await p.dispatch_once() == 1 and len(reg.effects) == 1
    finally:
        await p.stop()
    p.close()
    assert problems(tmp_path) == []
