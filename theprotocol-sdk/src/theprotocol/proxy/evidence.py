"""The evidence export: TheProtocol's events, delivered as files anyone can check offline (tp-proxy verify).

    sinks:
      evidence:
        type: evidence
        config:
          dir: /data/evidence                        # one JSONL file per UTC day, and manifest.json
          signing_key: file:/run/secrets/evidence.pem  # tp-proxy keygen writes one: Ed25519 in this file, or, with
                                                     #   --in tpm2 or --in pkcs11, a P-256 key in a chip, which it names
          registry_card: true                        # embed the registry's signed card and its keys
          mirror: {type: sftp, host: ..., path: /in/evidence, username: ..., private_key: file:...,
                   known_hosts: /data/known_hosts}   # or {type: s3, bucket: ..., prefix: ..., access_key: env:...}

Each event becomes one line: {"v": 1, "seq", "key", "event": {...}, "received_at", "prev", "hash"}, where `hash` is
the SHA-256 of the line's canonical JSON without it and `prev` is the hash of the line before, across the files, so a
line removed, changed or put out of order breaks the chain. The event keeps what makes it verifiable: its ledger
references and, for an event the registry's webhook delivered, the signed body and its HMAC signature. manifest.json
names every file (its lines, its SHA-256, its last hash), the chain's head, the proxy's public key, and the registry's
signed card with its keys when asked for; the proxy signs it, with `alg` Ed25519 or ES256 (without `alg` it is Ed25519:
every export made before this field). `tp-proxy verify DIR` checks all of it without a network: the signature, every
file, every line, the chain, the card's signature as of the time it was fetched, and with --webhook-secret every
delivery's HMAC. A delivery repeated with the same key appends nothing.

With `mirror`, a copy follows every line: the day's file (and the days before it that the mirror lacks) and the manifest, as
they were at that line. It is made beside the event loop (_copies): other lines and the anchors do not wait for it. The line
counts as delivered once the mirror has it, and a copy that failed is made again with the line's next delivery.

V0688 87-KS, a mirror that may lag. Every line is in the folder here and under the signature before anything is copied, also while
the mirror is away (`record`), so a stop loses none. By default a line still counts as delivered only once the mirror has it, and a
mirror that cannot be written holds the work like a folder that cannot. With `mirror: {allow_lag: true}` a line counts once it is
here: the copy is made at every line and at every check (`catch_up`), a failed copy is noted and not a failure, the work goes on
(hold_work looks at the folder here alone), and the status says how many lines the mirror is behind and since when it has been away.

V0683 83-PH, anchors. `EvidenceSink.anchor()` signs the chain's head {seq, hash, the manifest's SHA-256, the key id, when,
the proxy's measured clock offset} with the export's key, in the registry's format (theprotocol-evidence-anchor/1; it
names `alg` only when that is not Ed25519); the runtime sends it to the registry (`service.anchors`), which keeps it with
its own receive time. `tp-proxy verify DIR --anchors FILE` (the listing GET /api/v1/agents/me/evidence-anchors answers, or
the owner's GET /api/v1/agents/{did}/evidence-anchors) then requires every anchored head in the chain at its seq, every anchor's
signature under its key, and the manifest signed by a key the registry pinned at an anchor (the first anchor pins one;
a new key is pinned only by an anchor sent with the agent's token).
"""
from __future__ import annotations

import asyncio
import base64
import functools
import hashlib
import hmac
import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple, Union

from .. import keys
from . import _copies
from .plugins import Event, Outcome, PluginError, Retry, Sink

FORMAT = "theprotocol-proxy-evidence/1"
MANIFEST = "manifest.json"
# V0683 83-PH: an evidence anchor, as the registry keeps it (services/evidence_anchors): the fields signed, in canonical
# JSON, and the optional ones signed when present
ANCHOR_FORMAT = "theprotocol-evidence-anchor/1"
ANCHOR_SIGNED = ("format", "agent_did", "seq", "hash", "manifest_sha256", "key_id", "written_at", "offset_ms")
ANCHOR_SIGNED_OPTIONAL = ("machine", "park", "alg")


def canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def event_doc(event: Event) -> Dict[str, Any]:
    return {"event_id": event.event_id, "event_type": event.event_type, "aggregate_id": event.aggregate_id,
            "data": dict(event.data), "occurred_at": event.occurred_at.isoformat() if event.occurred_at else None,
            "ledger": dict(event.ledger)}


def entry_for(seq: int, key: str, event: Mapping[str, Any], received_at: str, prev: str) -> Dict[str, Any]:
    body = {"v": 1, "seq": seq, "key": key, "event": dict(event), "received_at": received_at, "prev": prev}
    return {**body, "hash": sha256_hex(canonical(body))}


def file_for(received_at: str) -> str:
    return f"evidence-{received_at[:10]}.jsonl"


# ── keys ─────────────────────────────────────────────────────────────────────────────────────────────────────────────

def signing_key(pem: str, password: Optional[str] = None) -> keys.Key:
    """The key that signs an export: Ed25519 in a file, P-256 in a TPM 2.0 or a hardware token (neither has Ed25519)."""
    try:
        key = keys.open_key(pem, password)
    except keys.KeyUnavailable as e:
        raise PluginError(f"the evidence signing key cannot be used: {e}") from None
    want, said = (keys.ED25519, "an Ed25519 key") if key.kind == keys.FILE else (keys.ES256, "a P-256 key")
    if key.alg != want:
        raise PluginError(f"the evidence signing key is not {said}")
    return key


def _signer(key: Union[str, keys.Key]) -> keys.Key:
    return key if isinstance(key, keys.Key) else signing_key(key)


def keygen(path: str) -> str:
    """Write a new Ed25519 private key (PEM, mode 0600) to `path`; answers the public key (base64)."""
    try:
        from cryptography.hazmat.primitives import serialization as s
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    except ImportError:  # pragma: no cover - the [proxy] extra brings it
        raise PluginError("the evidence export needs the cryptography package (theprotocol-sdk[proxy])") from None
    pem = Ed25519PrivateKey.generate().private_bytes(s.Encoding.PEM, s.PrivateFormat.PKCS8, s.NoEncryption()).decode("ascii")
    try:
        keys.write_new(path, pem)
    except keys.KeyUnavailable as e:
        raise PluginError(str(e)) from None
    return public_key_of(pem)


def public_key_of(key: Union[str, keys.Key]) -> str:
    """The public key as the manifest and the anchors name it: Ed25519's 32 bytes, or a P-256 key's compressed point."""
    return _b64(_signer(key).public_raw)


def sign_manifest(doc: Dict[str, Any], key: Union[str, keys.Key]) -> Dict[str, Any]:
    body = {k: v for k, v in doc.items() if k != "signature"}
    return {**body, "signature": _b64(_signer(key).sign(canonical(body).encode("utf-8")))}


def key_id_of(public_key_b64: str) -> str:
    """The first 16 hex characters of the SHA-256 of the raw public key (the manifest's and the registry's key id)."""
    return hashlib.sha256(base64.b64decode(public_key_b64)).hexdigest()[:16]


def _signature_ok(doc: Mapping[str, Any], public_key_b64: Any, signature: Any, body: Mapping[str, Any]) -> bool:
    """Whether the signature verifies under the key, with the algorithm `doc` names. A document that names none is signed with
    Ed25519; an algorithm that does not fit the key is refused."""
    try:
        return keys.verify(str(doc.get("alg", keys.ED25519)), base64.b64decode(str(public_key_b64)), base64.b64decode(str(signature)),
                           canonical(body).encode("utf-8"))
    except (ValueError, TypeError):
        return False


def anchor_signature_ok(anchor: Mapping[str, Any], public_key_b64: Any) -> bool:
    """Whether an evidence anchor's `sig` verifies under the key: over the canonical JSON of the signed fields only."""
    if any(k not in anchor for k in ("sig", *ANCHOR_SIGNED)):
        return False
    return _signature_ok(anchor, public_key_b64, anchor["sig"],
                         {k: anchor[k] for k in ANCHOR_SIGNED + ANCHOR_SIGNED_OPTIONAL if k in anchor})


def make_anchor(key: Union[str, keys.Key], *, agent_did: str, seq: int, head_hash: str, manifest_sha256: str, written_at: str,
                offset_ms: Optional[int] = None, machine: Optional[Mapping[str, Any]] = None,
                park: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """An evidence anchor in the registry's format (theprotocol-evidence-anchor/1): the signed fields, `sig` (over their
    canonical JSON) and `public_key` (which the registry pins at the first anchor). It names `alg` only when that is not
    Ed25519. `written_at` is YYYY-MM-DDTHH:MM:SSZ."""
    signer = _signer(key)
    pub = public_key_of(signer)
    body: Dict[str, Any] = {"format": ANCHOR_FORMAT, "agent_did": agent_did, "seq": int(seq), "hash": head_hash,
                            "manifest_sha256": manifest_sha256, "key_id": key_id_of(pub), "written_at": written_at,
                            "offset_ms": offset_ms}
    if machine is not None:
        body["machine"] = dict(machine)
    if park is not None:
        body["park"] = dict(park)
    if signer.alg != keys.ED25519:
        body["alg"] = signer.alg
    return {**body, "sig": _b64(signer.sign(canonical(body).encode("utf-8"))), "public_key": pub}


def manifest_signature_ok(doc: Mapping[str, Any]) -> bool:
    if "public_key" not in doc or "signature" not in doc:
        return False
    return _signature_ok(doc, doc["public_key"], doc["signature"], {k: v for k, v in doc.items() if k != "signature"})


# ── writing ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _read_lines(path: Path) -> List[str]:
    try:
        return [ln for ln in path.read_text(encoding="utf-8").split("\n") if ln.strip()]
    except FileNotFoundError:
        return []


class EvidenceSink(Sink):
    name = "evidence"
    description = "Each event as one hash-chained JSON line, in files and a signed manifest anyone can check offline"
    config_schema = {
        "type": "object",
        "required": ["dir", "signing_key"],
        "additionalProperties": False,
        "properties": {
            "dir": {"type": "string", "minLength": 1},
            "signing_key": {"type": "string", "x-secret": True, "description":
                            "The key that signs the evidence, by reference: the PEM file tp-proxy keygen wrote (Ed25519), or "
                            "the file it wrote for a key in a chip (P-256)."},
            "key_password": {"type": "string", "x-secret": True, "description": "That key's password, if it has one."},
            "registry_card": {"type": "boolean"},
            # V0683 83-PH: the room kept free on the evidence's disk; under it the evidence counts as not writable
            "min_free_mb": {"type": "integer", "minimum": 0},
            "mirror": {"type": "object", "required": ["type"], "properties": {
                "type": {"enum": ["sftp", "s3"]},
                "allow_lag": {"type": "boolean", "description":
                              "True: a line counts as delivered once it is in the folder here, and a mirror that is away lags "
                              "instead of holding the work (the status says how far behind it is). Default false."},
                "host": {"type": "string"}, "port": {"type": "integer"}, "username": {"type": "string"},
                "password": {"type": "string", "x-secret": True},
                "private_key": {"type": "string", "x-secret": True}, "known_hosts": {"type": "string"},
                "path": {"type": "string"}, "bucket": {"type": "string"}, "prefix": {"type": "string"},
                "region": {"type": "string"}, "endpoint": {"type": "string"},
                "access_key": {"type": "string", "x-secret": True},
                "secret_key": {"type": "string", "x-secret": True}}},
        },
    }

    def __init__(self, config, ctx):
        super().__init__(config, ctx)
        self.dir = Path(self.config["dir"])
        self._pem: Optional[str] = None
        self._key: Optional[keys.Key] = None
        self._registry: Optional[Dict[str, Any]] = None
        # the manifest and the anchors are made in a thread, beside the event loop (a chip takes its time, and so do many days):
        # they and the lines take turns (_turn), and one whose task was cancelled meanwhile still ends before the next one
        # begins (_signing)
        self._turn, self._signing = asyncio.Lock(), threading.Lock()
        self._unsigned = False                                     # a line is in the files and not under the signature
        self._days: Dict[str, Tuple[Tuple[int, int], Optional[Dict[str, Any]]]] = {}     # per file: its size and time, its entry (_day)
        self._copies = _copies.Copies()
        self._head_seq, self._mirrored_seq = 0, 0                  # the newest line here, and the newest the mirror has (V0688 87-KS)
        self._mirror_down: Optional[Dict[str, Any]] = None         # why and since when the last copy failed

    def _signs_with(self) -> keys.Key:
        if self._key is None:
            password = self.config.get("key_password")
            self._key = signing_key(self._pem or "", self.ctx.secret(password) if password else None)
        return self._key

    async def start(self) -> None:
        self._pem, self._key = self.ctx.secret(self.config["signing_key"]), None
        if keys.kind_of(self._pem) == keys.FILE:
            self._signs_with()                                     # refuse a key that cannot sign, at start
        else:
            try:
                took_ms = await asyncio.to_thread(self._time_a_signature)
            except keys.KeyUnavailable as e:
                raise PluginError(f"the evidence signing key cannot be used: {e}") from None
            key = self._signs_with()
            self.ctx.logger.info("the evidence is signed in a chip, once after every line", extra={"proxy": {
                "chip": key.kind, "key_id": key_id_of(public_key_of(key)), "signature_ms": took_ms}})
        if self.ctx.dry_run:
            return
        self.dir.mkdir(parents=True, exist_ok=True)
        await self._recover()
        self._head_seq = int((await self.ctx.state.get("head") or {}).get("seq") or 0)
        self._mirrored_seq = int(await self.ctx.state.get("mirrored_seq") or 0)
        if self.config.get("registry_card"):
            self._registry = await self._fetch_card()

    def _time_a_signature(self) -> int:
        key = self._signs_with()
        began = time.perf_counter()
        key.sign(b"theprotocol evidence key check")
        return round((time.perf_counter() - began) * 1000)

    async def _sign(self) -> None:
        """The manifest over the files as they are now. A chip that does not sign at this moment is a Retry, with its reason:
        the line stays, and is signed when the line is delivered again, at the next check (`signed`) or at the next start."""
        self._unsigned = True
        try:
            await asyncio.to_thread(self._write_manifest)
        except (keys.KeyUnavailable, PluginError) as e:
            self._key = None                                       # opened anew next time
            raise Retry(f"the evidence was not signed: {e}") from None
        self._unsigned = False

    async def signed(self) -> Optional[str]:
        """None while every line is under the manifest's signature; otherwise it is tried again: None, or why not."""
        if not self._unsigned:
            return None
        async with self._turn:
            try:
                await self._sign()
            except Retry as e:
                return e.detail
        return None

    async def _fetch_card(self) -> Optional[Dict[str, Any]]:
        try:
            card = await self.ctx.call("GET", "/.well-known/registry-card.json")
            jwks = await self.ctx.call("GET", "/.well-known/registry-jwks.json")
        except Retry as e:
            self.ctx.logger.warning("the registry card could not be read: the manifest goes without it",
                                    extra={"proxy": {"why": e.detail}})
            return None
        if card.status_code != 200 or jwks.status_code != 200:
            return None
        return {"url": self.ctx.registry_url, "fetched_at": datetime.now(timezone.utc).isoformat(),
                "card": card.json(), "jwks": jwks.json()}

    async def _recover(self) -> None:
        """A line written before a crash took its state with it: take the files' last line as the head (and drop a
        torn one, which nobody was told was kept)."""
        files = sorted(self.dir.glob("evidence-*.jsonl"))
        if not files:
            return
        last = files[-1]
        raw = last.read_text(encoding="utf-8")
        if raw and not raw.endswith("\n"):
            keep = raw[: raw.rfind("\n") + 1]
            _atomic_write(last, keep)
            raw = keep
        lines = [ln for ln in raw.split("\n") if ln.strip()]
        if not lines:
            return
        entry = json.loads(lines[-1])
        head = await self.ctx.state.get("head") or {}
        if int(entry["seq"]) > int(head.get("seq") or 0):
            await self.ctx.state.set("head", {"seq": entry["seq"], "hash": entry["hash"]})
            await self.ctx.state.set(f"key:{entry['key']}", entry["hash"])
            await self._sign()
        elif (entry["seq"], entry["hash"]) == (head.get("seq"), head.get("hash")) and self._signed_seq() < int(entry["seq"]):
            await self._sign()                                     # this proxy's own line, and the manifest never came to it

    def _signed_seq(self) -> int:
        try:
            return int(json.loads((self.dir / MANIFEST).read_text(encoding="utf-8"))["head"]["seq"])
        except (OSError, ValueError, KeyError, TypeError):
            return 0

    async def _record_locked(self, event: Event, key: str) -> str:
        """The line in the folder and under the signature (self._turn is held). A key already kept appends nothing."""
        kept = await self.ctx.state.get(f"key:{key}")
        if kept is None:
            doc = event_doc(event)
            head = await self.ctx.state.get("head") or {"seq": 0, "hash": ""}
            now = datetime.now(timezone.utc).isoformat()
            entry = entry_for(int(head["seq"]) + 1, key, doc, now, head["hash"])
            path = self.dir / file_for(now)
            with open(path, "a", encoding="utf-8") as f:
                f.write(canonical(entry) + "\n")
                f.flush()
                os.fsync(f.fileno())
            await self.ctx.state.set("head", {"seq": entry["seq"], "hash": entry["hash"]})
            await self.ctx.state.set(f"key:{key}", entry["hash"])
            kept, self._unsigned, self._head_seq = entry["hash"], True, int(entry["seq"])
        if self._unsigned:
            await self._sign()
        return kept

    async def record(self, event: Event, *, key: str) -> str:
        """V0688 87-KS: the line in the folder here and under the signature, before anything is copied. It is what a line costs
        while the mirror is away; delivering the same key afterwards appends nothing and only copies."""
        async with self._turn:
            return await self._record_locked(event, key)

    def may_lag(self) -> bool:
        """True where the recipe lets the mirror lag: a line counts once it is here (mirror.allow_lag)."""
        return bool((self.config.get("mirror") or {}).get("allow_lag"))

    def behind(self) -> int:
        """How many lines the mirror lacks (0 without a mirror)."""
        return max(0, self._head_seq - self._mirrored_seq) if self.config.get("mirror") else 0

    def mirror_status(self) -> Optional[Dict[str, Any]]:
        m = self.config.get("mirror")
        if not m:
            return None
        return {"type": m["type"], "allow_lag": self.may_lag(), "behind": self.behind(),
                "down": dict(self._mirror_down) if self._mirror_down else None}

    async def deliver(self, event: Event, *, key: str, dry_run: bool) -> Outcome:
        doc = event_doc(event)
        if dry_run:
            return Outcome.dry(f"would append {event.event_type} {event.event_id} to the evidence", event=doc)
        async with self._turn:
            kept = await self._record_locked(event, key)
            copy = await self._for_the_mirror() if self.config.get("mirror") else ({}, 0)
        if copy[0]:
            await self._mirror(*copy)
        behind = self.behind()
        return Outcome.done(kept, f"in the evidence, the mirror is {behind} lines behind" if behind and self.may_lag() else "in the evidence")

    async def catch_up(self) -> None:
        """V0688 87-KS: copy what the mirror lacks, when it lacks any (the check that runs while the mirror may lag; a line is
        copied when it is delivered, and a mirror that came back would otherwise wait for the next line)."""
        if not self.config.get("mirror") or self.ctx.dry_run or (self.behind() == 0 and self._mirror_down is None):
            return
        async with self._turn:
            copy = await self._for_the_mirror()
        if copy[0]:
            await self._mirror(*copy)

    def writable(self) -> Optional[str]:
        """None while a line can be written here; otherwise why not (the folder cannot be written, or its disk has less
        room than min_free_mb, default 16). A small file written, synced and removed is the proof."""
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            if hasattr(os, "statvfs"):
                st = os.statvfs(self.dir)
                free, want = st.f_bavail * st.f_frsize, int(self.config.get("min_free_mb", 16)) * 1024 * 1024
                if free < want:
                    return f"{free} bytes free for {self.dir}, under the {want} the evidence keeps in reserve"
            probe = self.dir / ".tp-proxy-writable"
            with open(probe, "w", encoding="utf-8") as f:
                f.write("ok\n")
                f.flush()
                os.fsync(f.fileno())
            probe.unlink()
        except OSError as e:
            return f"{self.dir} cannot be written: {e.strerror or e}"
        return None

    def _day(self, path: Path) -> Optional[Dict[str, Any]]:
        """A day's entry in the manifest; None for a file without a line. It is made again when the file has changed, so a line
        reads the day it went into, and the days that are over are read once."""
        try:
            st = path.stat()
        except FileNotFoundError:
            return None
        made_of, (known, day) = (st.st_size, st.st_mtime_ns), self._days.get(path.name, (None, None))
        if known != made_of:
            lines, day = _read_lines(path), None
            if lines:
                first, last = json.loads(lines[0]), json.loads(lines[-1])
                day = {"name": path.name, "lines": len(lines), "first_seq": first["seq"], "last_seq": last["seq"],
                       "last_hash": last["hash"], "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
            self._days[path.name] = (made_of, day)
        return day

    def manifest(self) -> Dict[str, Any]:
        files = [day for day in map(self._day, sorted(self.dir.glob("evidence-*.jsonl"))) if day]
        head = {"seq": files[-1]["last_seq"], "hash": files[-1]["last_hash"]} if files else {"seq": 0, "hash": ""}
        key = self._signs_with()
        pub = public_key_of(key)
        doc: Dict[str, Any] = {"format": FORMAT, "proxy": self.ctx.proxy_name, "agent_did": self.ctx.agent_did,
                               "registry_url": self.ctx.registry_url, "files": files, "head": head,
                               "public_key": pub, "key_id": key_id_of(pub), "alg": key.alg,
                               "written_at": datetime.now(timezone.utc).isoformat()}
        if self._registry:
            doc["registry"] = self._registry
        return sign_manifest(doc, key)

    async def anchor(self, *, offset_ms: Optional[int] = None, machine: Optional[Mapping[str, Any]] = None,
                     park: Optional[Mapping[str, Any]] = None) -> Optional[Dict[str, Any]]:
        """The chain's head as an evidence anchor for the registry (V0683 83-PH), signed with this export's key; None
        before the first line (or in a dry run). `machine` {state, read_at} and `park` {outcome, at} are the status
        report's own fields, signed with it for a registry that takes the anchor without a token."""
        if self.ctx.dry_run or not self._pem:
            return None
        async with self._turn:
            head = await self.ctx.state.get("head") or {}
            if not head.get("seq"):
                return None
            if self._unsigned or not (self.dir / MANIFEST).exists():
                await self._sign()
            key = self._signs_with()

            def made() -> Dict[str, Any]:
                with self._signing:
                    return make_anchor(key, agent_did=str(self.ctx.agent_did), seq=int(head["seq"]), head_hash=str(head["hash"]),
                                       manifest_sha256=hashlib.sha256((self.dir / MANIFEST).read_bytes()).hexdigest(),
                                       written_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                       offset_ms=offset_ms, machine=machine, park=park)
            try:
                return await asyncio.to_thread(made)
            except keys.KeyUnavailable as e:
                self._key = None
                raise Retry(f"the anchor was not signed: {e}") from None

    def _write_manifest(self) -> None:
        with self._signing:
            _atomic_write(self.dir / MANIFEST, json.dumps(self.manifest(), indent=1, sort_keys=True, ensure_ascii=False))

    async def _for_the_mirror(self) -> Tuple[Dict[str, Union[bytes, Path]], int]:
        """What the mirror is to have now: the days since the last one it got, and the manifest that signs them, with the seq of
        the newest line they hold. The day that still grows is taken as it is at this moment; the others are read when they go out."""
        days = sorted(self.dir.glob("evidence-*.jsonl"))
        if not days:
            return {}, 0
        since = str(await self.ctx.state.get("mirrored") or days[-1].name)
        seq = int((await self.ctx.state.get("head") or {}).get("seq") or 0)
        day, manifest = await asyncio.to_thread(lambda: (days[-1].read_bytes(), (self.dir / MANIFEST).read_bytes()))
        return {**{d.name: d for d in days[:-1] if d.name >= since}, days[-1].name: day, MANIFEST: manifest}, seq

    async def _mirror(self, files: Mapping[str, Union[bytes, Path]], seq: int) -> None:
        m = self.config["mirror"]
        try:
            await self._copies.make(_copy_to(m, self.ctx, files))
        except PluginError:
            raise
        except Exception as e:  # noqa: BLE001 - the lines are kept here; the next attempt copies them again
            why = f"the {m['type']} mirror could not be written: {type(e).__name__}: {e}"
            self._mirror_down = {"why": why, "since": (self._mirror_down or {}).get("since") or datetime.now(timezone.utc).isoformat()}
            if self.may_lag():
                self.ctx.logger.warning("the evidence mirror is away: lines wait for it here", extra={"proxy": {
                    "why": why, "behind": self.behind()}})
                return
            raise Retry(why) from None
        self._mirror_down = None
        newest = max(name for name in files if name != MANIFEST)
        if newest != await self.ctx.state.get("mirrored"):
            await self.ctx.state.set("mirrored", newest)
        if seq > self._mirrored_seq:
            self._mirrored_seq = seq
            await self.ctx.state.set("mirrored_seq", seq)


def _copy_to(m: Mapping[str, Any], ctx: Any, files: _copies.Files) -> Callable[[threading.Event], None]:
    """The copy of `files` to the mirror `m`, with its credentials as they are now."""
    def secret(name: str) -> Optional[str]:
        return ctx.secret(m[name]) if m.get(name) else None
    if m["type"] == "s3":
        return functools.partial(_copies.s3, "the s3 mirror", m["bucket"], (m.get("prefix") or "").strip("/"), files,
                                 endpoint=m.get("endpoint"), region=m.get("region"), access_key=secret("access_key"),
                                 secret_key=secret("secret_key"))
    session = functools.partial(_copies.sftp, "the sftp mirror", m.get("path") or ".", host=m["host"], port=m.get("port"),
                                username=m.get("username"), key=secret("private_key"), password=secret("password"),
                                known_hosts=m.get("known_hosts"))

    def copy(off: threading.Event) -> None:
        with session(off) as put:
            put(files)
    return copy


# ── checking, offline ────────────────────────────────────────────────────────────────────────────────────────────────

def _after(when: Any, than: Any) -> bool:
    """Whether the time `when` is after `than` (ISO 8601 texts); False when either cannot be read."""
    try:
        w = datetime.fromisoformat(str(when).replace("Z", "+00:00"))
        t = datetime.fromisoformat(str(than).replace("Z", "+00:00"))
        return w.astimezone(timezone.utc) > t.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return False


def check_anchors(listing: Any, manifest: Mapping[str, Any], chain: Mapping[int, str]) -> Tuple[List[str], Dict[str, Any]]:
    """V0683 83-PH: an export against the registry's anchors for its agent (the listing of
    GET /api/v1/agents/me/evidence-anchors). Every anchor's signature verifies under its key; every anchored head is the
    chain's line at that seq (a chain cut short or rewritten after an anchor fails); the manifest is signed by a key the
    registry pinned at an anchor, and not after its owner or an administrator retired it."""
    if not (isinstance(listing, Mapping) and isinstance(listing.get("anchors"), list)
            and isinstance(listing.get("keys"), list)):
        return ["anchors: not an anchor listing (agent_did, keys, anchors: what GET /api/v1/agents/me/evidence-anchors "
                "answers)"], {}
    problems: List[str] = []
    did = listing.get("agent_did")
    if manifest.get("agent_did") and did != manifest.get("agent_did"):
        problems.append(f"anchors: they are {did}'s, the export is {manifest.get('agent_did')}'s")
    keys = [k for k in listing["keys"] if isinstance(k, Mapping)]
    by_id = {str(k.get("key_id")): k for k in keys}
    checked = 0
    for a in listing["anchors"]:
        if not isinstance(a, Mapping):
            problems.append("anchors: an entry that is not an anchor")
            continue
        where = f"anchors: seq {a.get('seq')} under key {a.get('key_id')}"
        k = by_id.get(str(a.get("key_id")))
        if k is None:
            problems.append(f"{where}: its key is not in the listing")
            continue
        if a.get("agent_did") != did or not anchor_signature_ok(a, k.get("public_key")):
            problems.append(f"{where}: its signature does not verify under that key")
            continue
        got = chain.get(a.get("seq")) if isinstance(a.get("seq"), int) else None
        if got is None:
            problems.append(f"{where}: the chain has no line at that seq (it was cut short after the anchor)")
        elif got != a.get("hash"):
            problems.append(f"{where}: the chain's line at that seq is not the anchored one (it was rewritten)")
        else:
            checked += 1
    mk = str(manifest.get("key_id"))
    if keys:
        km = by_id.get(mk)
        if km is None:
            problems.append(f"{MANIFEST}: signed by key {mk}, which no anchor pinned (the registry holds "
                            f"{', '.join(str(k.get('key_id')) for k in keys)})")
        elif km.get("retired_by") not in (None, "rotated") and _after(manifest.get("written_at"), km.get("retired_at")):
            problems.append(f"{MANIFEST}: signed by key {mk} at {manifest.get('written_at')}, after it was retired "
                            f"({km.get('retired_by')}, {km.get('retired_at')})")
    pinned = sorted(keys, key=lambda k: str(k.get("pinned_at") or ""))
    return problems, {"anchors": len(listing["anchors"]), "checked": checked,
                      "keys": [str(k.get("key_id")) for k in pinned]}


def verify(path: str, *, public_key: Optional[str] = None, webhook_secret: Optional[str] = None,
           anchors: Any = None) -> Tuple[List[str], Dict[str, Any]]:
    """Check an export with no network. Answers (problems, summary); no problems means it holds. With `anchors` (the
    registry's listing for the export's agent), every anchored head must be in the chain (check_anchors)."""
    base = Path(path)
    problems: List[str] = []
    try:
        man = json.loads((base / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return [f"{MANIFEST}: cannot be read ({e})"], {}
    if man.get("format") != FORMAT:
        problems.append(f"{MANIFEST}: format {man.get('format')!r}, not {FORMAT}")
    if not manifest_signature_ok(man):
        problems.append(f"{MANIFEST}: the signature does not verify with its public key")
    elif man.get("key_id") != key_id_of(man["public_key"]):
        problems.append(f"{MANIFEST}: it names key {man.get('key_id')} and is signed by {key_id_of(man['public_key'])}")
    if public_key and man.get("public_key") != public_key:
        problems.append(f"{MANIFEST}: signed by {man.get('key_id')}, not by the key you named")
    prev, seq, count, delivered, checked = "", 0, 0, 0, 0
    chain: Dict[int, str] = {}
    listed = [f.get("name") for f in man.get("files", [])]
    on_disk = sorted(p.name for p in base.glob("evidence-*.jsonl"))
    for extra in sorted(set(on_disk) - set(listed)):
        problems.append(f"{extra}: a file the manifest does not name")
    for f in man.get("files", []):
        name = f.get("name", "")
        p = base / name
        try:
            raw = p.read_bytes()
        except OSError:
            problems.append(f"{name}: missing")
            continue
        if hashlib.sha256(raw).hexdigest() != f.get("sha256"):
            problems.append(f"{name}: its SHA-256 is not the manifest's (the file was changed)")
        lines = [ln for ln in raw.decode("utf-8", "replace").split("\n") if ln.strip()]
        if len(lines) != f.get("lines"):
            problems.append(f"{name}: {len(lines)} lines, the manifest says {f.get('lines')}")
        for i, ln in enumerate(lines, 1):
            where = f"{name}:{i}"
            try:
                e = json.loads(ln)
            except ValueError:
                problems.append(f"{where}: not JSON")
                continue
            body = {k: v for k, v in e.items() if k != "hash"}
            if sha256_hex(canonical(body)) != e.get("hash"):
                problems.append(f"{where}: its hash does not match its content")
            if e.get("prev") != prev:
                problems.append(f"{where}: its prev is not the line before's hash (a line was removed or moved)")
            if e.get("seq") != seq + 1:
                problems.append(f"{where}: seq {e.get('seq')} after {seq}")
            prev, seq, count = e.get("hash", ""), int(e.get("seq") or 0), count + 1
            chain.setdefault(seq, prev)
            led = ((e.get("event") or {}).get("ledger") or {})
            if webhook_secret is not None and led.get("signed_body") is not None:
                delivered += 1
                want = hmac.new(webhook_secret.encode(), str(led["signed_body"]).encode(), hashlib.sha256).hexdigest()
                if not hmac.compare_digest(want, str(led.get("signature") or "")):
                    problems.append(f"{where}: the registry's webhook signature does not verify")
                else:
                    checked += 1
    head = man.get("head") or {}
    if (head.get("seq"), head.get("hash")) != (seq, prev):
        problems.append(f"{MANIFEST}: its head is seq {head.get('seq')}, the files end at seq {seq}")
    card_ok = None
    reg = man.get("registry")
    if reg:
        try:
            from ..registry.card_verify import verify_registry_card
            at = datetime.fromisoformat(str(reg.get("fetched_at")).replace("Z", "+00:00"))
            card_ok = verify_registry_card(reg.get("card") or {}, reg.get("jwks") or {}, now=at)
        except (ValueError, TypeError):
            card_ok = False
        if not card_ok:
            problems.append(f"{MANIFEST}: the registry card's signature does not verify (as of when it was read)")
    summary = {"lines": count, "files": len(listed), "head": head, "key_id": man.get("key_id"), "alg": man.get("alg", keys.ED25519),
               "agent_did": man.get("agent_did"), "registry_card": card_ok,
               "webhook_signatures": {"checked": checked, "of": delivered} if webhook_secret is not None else None}
    if anchors is not None:
        found, summary["anchors"] = check_anchors(anchors, man, chain)
        problems.extend(found)
        if summary["anchors"]:
            try:
                now_sha = hashlib.sha256((base / MANIFEST).read_bytes()).hexdigest()
            except OSError:
                now_sha = None
            newest = next((x for x in anchors.get("anchors") or [] if isinstance(x, Mapping)
                           and x.get("key_id") == man.get("key_id")), None)
            # the export exactly as the newest anchor under its key saw it (False: lines were added since, or it changed)
            summary["anchors"]["manifest_as_anchored"] = bool(newest and newest.get("manifest_sha256") == now_sha)
            if not summary["anchors"]["anchors"]:
                summary["anchors"]["note"] = "the registry holds no anchor for this agent: nothing outside the export pins it"
    return problems, summary
