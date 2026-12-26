"""tp-proxy: run TheProtocol Proxy.

    tp-proxy init --from ./my-agent      onboard: a proxy.yaml beside the Agent Forge starter's .env and .env.secret,
                                         then the registry's checks (the credentials, the card, the bond, the roles)
    tp-proxy validate [proxy.yaml]       the spec as the proxy reads it, or every problem with its path
    tp-proxy run [proxy.yaml]            run it (--dry-run: map and print what it would send, sending nothing;
                                         --replay SOURCE=POINT: that source reads again from POINT)
    tp-proxy status [proxy.yaml]         the outbox, the switches, the breakers (also while it runs)
    tp-proxy dead [proxy.yaml]           the dead letters, with the other side's answer
    tp-proxy replay [proxy.yaml] --all   send dead letters again after a fix (--mapping M, --key K)
    tp-proxy pause [proxy.yaml] [M]      stop sending (all, or one mapping); records are still taken in
    tp-proxy resume [proxy.yaml] [M]     send again (a mapping's resume also closes its breaker)
    tp-proxy verify DIR                  check an evidence export offline (--key: the signer you expect;
                                         without it, any key that signed the manifest holds; --webhook-secret
                                         REF: the registry's signature on every delivery too; --anchors FILE or
                                         --anchors-from SPEC: the registry's anchors, every anchored head in the chain)
    tp-proxy keygen PATH                 a new Ed25519 key for the evidence export (PEM, 0600); prints its public key
    tp-proxy register-key [proxy.yaml]   hand the agent's own key (identity.private_key) over to its registry, with its client
                                         secret, and sign in with it once; a spec that says sign_in: key then needs no
                                         secret (--client-id, --client-secret REF: when the spec names none)
    tp-proxy keygen PATH --in tpm2       a P-256 key made inside this box's TPM 2.0, which never leaves it (--rsa 2048: an
                                         RSA key, for OPC UA); PATH then only names it, and goes wherever a spec names a key
    tp-proxy keygen PATH --in pkcs11     the same in a hardware token (--module LIBRARY --pin REF --token T --label L;
                                         --existing names a key the token's own tool made)
    tp-proxy csr KEY --name CN           a certificate request for a key, signed where the key is (--uri, --dns); with
                                         --self-signed DAYS the key's own OPC UA certificate instead

The spec defaults to ./proxy.yaml (or TP_PROXY_SPEC). Exit codes: 0 done, 1 failed, 2 the spec is refused, 3 the
registry refused the proxy's credentials.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import re
import signal
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

from .. import keys
from .identity import Identity, IdentityError
from .outbox import Outbox
from .plugins import PluginError, load
from .spec import Spec, SpecError, dotenv_value, is_ref, read, resolve

EXIT_FAILED, EXIT_SPEC, EXIT_CREDENTIALS = 1, 2, 3
MIGRATE_HINT = "Moving off a system instead of bridging it? tp-proxy migrate --help"


def _spec_path(arg: Optional[str]) -> str:
    return arg or os.environ.get("TP_PROXY_SPEC") or "proxy.yaml"


def _out(doc: Any) -> None:
    print(json.dumps(doc, indent=1, default=str, ensure_ascii=False))


def _read(path: str, *, plugins: bool = True) -> Spec:
    return read(path, check_plugins=plugins)


def _secret(option: str, ref: Optional[str]) -> Optional[str]:
    """The secret an option names by reference (env:NAME, file:/path), never written out in a command."""
    try:
        return resolve(ref, base=Path.cwd()) if ref else None
    except SpecError as e:
        raise SpecError([f"{option}: {p}" for p in e.problems]) from None


def _outbox(spec: Spec) -> Outbox:
    p = Path(spec.state_path)
    if not p.exists():
        raise SpecError([f"{p}: no outbox yet (the proxy has not run)"])
    return Outbox(str(p))


# ── init ─────────────────────────────────────────────────────────────────────────────────────────────────────────────

SKELETON = """\
# TheProtocol Proxy for {title}, written by tp-proxy init.
# The credentials stay in {secret_file}: this file only names them. Change the source, the action and the mapping
# for your system, then: tp-proxy validate, tp-proxy run --dry-run, tp-proxy run.
version: 1
name: {name}
registry: {registry}
identity:
  agent_did: {did}
  client_id: {client_id}
  client_secret: {client_secret}
  mtls: {{enabled: false, dir: ./certs}}
state: ./proxy-state.db
sources:
  inbox:
    type: webhook
    config: {{listen: "127.0.0.1:8711", path: /in, id_field: id}}
actions:
  attest:
    type: attestation
    config: {{attestation_type: example.reading}}
    limits: {{per_minute: 60}}
sinks: {{}}
mappings:
  - name: inbox-attest
    version: 1
    from: inbox
    to: attest
    fields: {{reading: $.payload}}
retry: {{first_s: 2, max_s: 300, attempts: 8}}
breaker: {{refusals: 5, failures: 10, cooldown_s: 30}}
service: {{listen: "127.0.0.1:9108", report_every_s: 300}}
"""


def _slug(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_.-]+", "-", name.strip()).strip("-._").lower()
    return (s or "proxy")[:63]


def write_skeleton(starter: Path, out: Path, *, force: bool = False) -> Dict[str, str]:
    """proxy.yaml from the starter's .env (its agent and registry) and the path of its .env.secret."""
    env_file, secret_file = starter / ".env", starter / ".env.secret"
    try:
        env = env_file.read_text(encoding="utf-8")
    except OSError as e:
        raise SpecError([f"{env_file}: {e.strerror or e} (tp-proxy init --from names the starter's folder)"])
    try:
        secret_text = secret_file.read_text(encoding="utf-8")
    except OSError as e:
        raise SpecError([f"{secret_file}: {e.strerror or e} (the starter's download carries it)"])
    did, registry = (dotenv_value(env, "AGENT_DID") or "").strip(), (dotenv_value(env, "REGISTRY_URL") or "").strip()
    problems = []
    if not did.startswith("did:"):
        problems.append(f"{env_file}: AGENT_DID is not a DID")
    if not re.match(r"^https?://", registry):
        problems.append(f"{env_file}: REGISTRY_URL is not an http(s) address")
    for key in ("CLIENT_ID", "CLIENT_SECRET"):
        if not (dotenv_value(secret_text, key) or "").strip():
            problems.append(f"{secret_file}: no {key}")
    if out.exists() and not force:
        problems.append(f"{out}: there is a spec already (--force writes over it)")
    if problems:
        raise SpecError(problems)
    rel = os.path.relpath(secret_file.resolve(), out.parent.resolve())
    title = (dotenv_value(env, "AGENT_NAME") or "").strip() or did
    text = SKELETON.format(title=title, secret_file=rel, name=json.dumps(_slug(title)), registry=json.dumps(registry),
                           did=json.dumps(did), client_id=json.dumps(f"file:{rel}#CLIENT_ID"),
                           client_secret=json.dumps(f"file:{rel}#CLIENT_SECRET"))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    return {"spec": str(out), "agent_did": did, "registry": registry, "credentials": str(secret_file)}


def _permissions(spec: Spec) -> Dict[str, List[str]]:
    out: Dict[str, List[str]] = {}
    for name, ps in spec.actions.items():
        try:
            cls = load("action", ps.type)
        except PluginError:
            continue
        out[name] = sorted(cls.needs)
    return out


async def onboard(spec: Spec, *, transport: Optional[httpx.AsyncBaseTransport] = None) -> Dict[str, Any]:
    """The registry's answers for this proxy's agent: its token (the credentials), its card, its bond, and what its
    actions need. Raises IdentityError when the registry does not issue the token."""
    ident = Identity.of(spec, transport=transport)
    did, token = ident.agent_did, await ident.token()
    report: Dict[str, Any] = {"credentials": f"the registry at {spec.registry} issued a token for {did}"}
    async with httpx.AsyncClient(transport=transport, timeout=20.0) as http:
        r = await http.get(f"{spec.registry}/api/v1/agent-cards/{did}")
        if r.status_code == 200:
            card = r.json() if r.content else {}
            report["card"] = {"active": bool(card.get("is_active", True)), "name": (card.get("card_data") or {}).get("name")}
        else:
            report["card"] = {"missing": f"the registry has no card for {did} (HTTP {r.status_code})"}
        r = await http.get(f"{spec.registry}/api/v1/agents/reputation-bond/status",
                           headers={"Authorization": f"Bearer {token}"})
        if r.status_code == 200:
            b = r.json()
            report["bond"] = {"status": b.get("status"), "amount": b.get("amount"), "currency": b.get("currency")}
        elif r.status_code == 404:
            d = (r.json() or {}).get("detail") if r.content else None
            need = d if isinstance(d, dict) else {}
            report["bond"] = {"status": "none", "required_for_a_provider": need.get("required_amount"),
                              "currency": need.get("currency"),
                              "note": "a proxy that only attests needs none; a provider is found and paid once bonded"}
        else:
            report["bond"] = {"unknown": f"HTTP {r.status_code}"}
    needs = _permissions(spec)
    report["permissions"] = {
        "needed": needs,
        "how": "the owner grants them in the console (the agent's access panel): the attestor role carries "
               "reputation.signal and nothing else",
    }
    return report


async def register_key(spec: Spec, *, client_id: Optional[str] = None, client_secret: Optional[str] = None,
                       transport: Optional[httpx.AsyncBaseTransport] = None) -> Dict[str, Any]:
    """V0688 87-KS: hand the spec's own key over to the agent's registry and sign in with it once. The registry takes a key with the
    agent's client secret: the one given, or the spec's. Raises IdentityError when the registry refuses either."""
    i = spec.identity
    if not (spec.registry and i.get("private_key")):
        raise SpecError(["register-key: the spec names no agent with a key of its own (registry, and identity.private_key)"])
    client_id, client_secret = client_id or spec.value(i.get("client_id")), client_secret or spec.value(i.get("client_secret"))
    if not (client_id and client_secret):
        raise SpecError(["register-key: the registry takes a key with the agent's client secret: --client-id and --client-secret, or "
                         "client_id and client_secret in the spec"])
    spec.use_keys()
    who = Identity(spec.registry, spec.value(i["agent_did"]), client_id, client_secret, transport=transport,
                   private_key=spec.value(i["private_key"]), key_password=spec.value(i.get("key_password")))
    held = (await who.hand_over())["own_key"]
    return {"own_key": {"key_id": held["key_id"], "public_key": held["public_key"], "in": who.own_key},
            "signed_in": f"{who.agent_did} signed in at {spec.registry} with this key",
            "next": ("" if i.get("sign_in") == "key" else "say sign_in: key in the spec, ") + "start the proxy again; the agent's owner "
                    "can then switch the client secret off, on the agent's page in the console"}


# ── the commands ─────────────────────────────────────────────────────────────────────────────────────────────────────

def cmd_init(a, transport=None) -> int:
    starter = Path(a.source or ".").resolve()
    out = Path(a.out).resolve() if a.out else starter / "proxy.yaml"
    written = write_skeleton(starter, out, force=a.force)
    _out({"written": written})
    if a.no_check:
        return 0
    spec = _read(str(out))
    try:
        report = asyncio.run(onboard(spec, transport=transport))
    except IdentityError as e:
        _out({"refused": e.detail})
        return EXIT_CREDENTIALS
    _out(report)
    return 0


def cmd_register_key(a, transport=None) -> int:
    spec = _read(_spec_path(a.spec), plugins=False)
    client_id = _secret("--client-id", a.client_id) if is_ref(a.client_id) else a.client_id
    try:
        _out(asyncio.run(register_key(spec, client_id=client_id, client_secret=_secret("--client-secret", a.client_secret),
                                      transport=transport)))
    except IdentityError as e:
        _out({"refused": e.detail})
        return EXIT_CREDENTIALS
    return 0


def cmd_validate(a) -> int:
    spec = _read(_spec_path(a.spec))
    _out({"valid": True, "name": spec.name, "registry": spec.registry,
          "sources": {n: p.type for n, p in spec.sources.items()},
          "actions": {n: p.type for n, p in spec.actions.items()},
          "sinks": {n: p.type for n, p in spec.sinks.items()},
          "mappings": [{"name": m.name, "version": m.version, "from": m.source, "to": m.action, "kind": m.kind}
                       for m in spec.mappings],
          "permissions": _permissions(spec)})
    return 0


def cmd_run(a, transport=None) -> int:
    from ..mtls import IronhandError, IronhandUnavailableError
    from .logs import setup
    from .runtime import Proxy
    spec = _read(_spec_path(a.spec))
    replays = []
    for item in a.replay or []:
        src, sep, point = item.partition("=")
        if not sep or src not in spec.sources:
            raise SpecError([f"--replay {item!r}: SOURCE=POINT, with one of the spec's sources ({', '.join(spec.sources)})"])
        replays.append((src, point))

    def report(doc: Dict[str, Any]) -> None:
        print(json.dumps(doc, default=str, ensure_ascii=False), flush=True)

    async def main() -> int:
        proxy = Proxy(spec, dry_run=a.dry_run, transport=transport, report=report if a.dry_run else None,
                      service=False if a.no_service else None)
        setup(secrets=lambda: (*spec.secret_values(), *(proxy.identity.secrets() if proxy.identity else ())), level=a.log_level)
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, stop.set)
            except (NotImplementedError, RuntimeError):  # pragma: no cover - not on this platform
                pass
        try:
            await proxy.start()
            for src, point in replays:
                await proxy.sources[src].rewind(point)
            await proxy.run(until_idle=a.once, stop=stop)
        except IdentityError as e:
            print(json.dumps({"refused": e.detail}), file=sys.stderr)
            return EXIT_CREDENTIALS
        except (IronhandError, IronhandUnavailableError) as e:
            print(f"tp-proxy: the agent has no certificate: {e}", file=sys.stderr)
            return EXIT_FAILED
        finally:
            await proxy.stop()
            proxy.close()
        return 0

    return asyncio.run(main())


def _status_doc(spec: Spec, o: Outbox) -> Dict[str, Any]:
    sw = o.switches()
    return {"name": spec.name, "state": spec.state_path, "outbox": o.counts(),
            "paused": bool(sw.get("pause")),
            "mappings": {m.name: {**o.counts_by_mapping().get(m.name, {"pending": 0, "done": 0, "dead": 0}),
                                  "paused": bool(sw.get(f"pause:{m.name}")), "breaker": sw.get(f"breaker:{m.name}")}
                         for m in spec.mappings}}


def cmd_status(a) -> int:
    spec = _read(_spec_path(a.spec), plugins=False)
    o = _outbox(spec)
    try:
        _out(_status_doc(spec, o))
    finally:
        o.close()
    return 0


def cmd_dead(a) -> int:
    spec = _read(_spec_path(a.spec), plugins=False)
    o = _outbox(spec)
    try:
        for r in o.dead_letters(mapping=a.mapping, limit=a.limit):
            print(json.dumps({"key": r.key, "mapping": r.mapping, "record_id": r.record_id, "attempts": r.attempts,
                              "why": r.last_error, "answer": r.answer}, default=str, ensure_ascii=False))
    finally:
        o.close()
    return 0


def _reads(node: Any) -> List[str]:
    """The record paths a field (or a group of fields) of a mapping reads."""
    from .mapping import is_value_node
    if isinstance(node, str):
        return [node]
    if is_value_node(node):
        if "path" in node:
            return [node["path"]]
        return [p for part in node.get("concat") or [] for p in _reads(part)]
    if isinstance(node, dict):
        return [p for v in node.values() for p in _reads(v)]
    if isinstance(node, list):
        return [p for v in node for p in _reads(v)]
    return []


def cmd_personal(a) -> int:
    """V0683 83-PH: the fields of a spec marked as identifying a person, with what each reads and its purpose: what leaves
    the box about people, for the site to show (a works council, a data protection officer). Reads only the spec."""
    spec = _read(_spec_path(a.spec), plugins=False)
    rows = []
    for m in spec.mappings:
        for name, why in m.personal.items():
            node: Any = m.fields
            for part in name.split("."):
                node = node[part]
            rows.append({"mapping": m.name, "to": m.action, "field": name, "reads": _reads(node), "purpose": why})
    _out({"spec": spec.name, "personal": rows, "count": len(rows),
          "note": "only the fields a mapping names leave the box; these are the ones the spec marks as about a person"})
    return 0


def cmd_ring(a) -> int:
    """V0683 83-PH: what a summarized mapping keeps on the box; with --summary, that summary's window proven against the
    ring (its messages' hashes and the root they make, `holds` when every message is still there and unchanged)."""
    from .summarize import prove
    spec = _read(_spec_path(a.spec), plugins=False)
    names = [m.name for m in spec.mappings if m.summarize]
    if a.mapping and a.mapping not in names:
        raise SpecError([f"--mapping: {a.mapping!r} is not a summarized mapping of this spec ({', '.join(names) or 'none'})"])
    ob = _outbox(spec)
    try:
        if a.summary:
            if not a.mapping:
                raise SpecError(["--summary needs --mapping"])
            doc = prove(ob, a.mapping, a.summary)
            _out(doc)
            return 0 if doc["holds"] else 1
        _out({"ring": {n: {"rows": ob.ring_count(n)} for n in names if not a.mapping or n == a.mapping}})
        return 0
    finally:
        ob.close()


def cmd_replay(a) -> int:
    if not (a.all or a.mapping or a.key):
        raise SpecError(["replay what: --all, --mapping M or --key K"])
    spec = _read(_spec_path(a.spec), plugins=False)
    o = _outbox(spec)
    try:
        n = o.replay(keys=a.key or (), mapping=a.mapping)
    finally:
        o.close()
    _out({"replayed": n})
    return 0


def cmd_switch(a, on: bool) -> int:
    spec = _read(_spec_path(a.spec), plugins=False)
    if a.mapping and a.mapping not in {m.name for m in spec.mappings}:
        raise SpecError([f"no mapping called {a.mapping!r} ({', '.join(m.name for m in spec.mappings)})"])
    o = _outbox(spec)
    try:
        if on:
            o.set_switch(f"pause:{a.mapping}" if a.mapping else "pause", True)
        elif getattr(a, "all", False):
            for name in list(o.switches()):
                o.set_switch(name, None)
        elif a.mapping:
            o.set_switch(f"pause:{a.mapping}", None)
            o.set_switch(f"breaker:{a.mapping}", None)
        else:
            o.set_switch("pause", None)
        _out(_status_doc(spec, o))
    finally:
        o.close()
    return 0


async def fetch_anchors(spec: Spec, *, transport: Optional[httpx.AsyncBaseTransport] = None) -> Any:
    """V0683 83-PH: the registry's evidence anchors for the spec's agent, read with the agent's own token
    (GET /api/v1/agents/me/evidence-anchors). Raises PluginError when the registry does not list them."""
    from .plugins import Refused, Retry
    from .registry import RegistryClient
    client = RegistryClient(Identity.of(spec, transport=transport), transport=transport)
    try:
        r = await client.call("GET", "/api/v1/agents/me/evidence-anchors")
    except (Refused, Retry) as e:
        raise PluginError(f"the anchors could not be read from {spec.registry}: {e.detail}") from None
    finally:
        await client.aclose()
    if r.status_code != 200:
        raise PluginError(f"the anchors could not be read from {spec.registry}: HTTP {r.status_code}")
    try:
        return r.json()
    except ValueError:
        raise PluginError(f"the anchors from {spec.registry} are not JSON") from None


def cmd_verify(a, transport=None) -> int:
    from .evidence import verify
    secret = _secret("--webhook-secret", a.webhook_secret)
    anchors = None
    if a.anchors and a.anchors_from:
        raise SpecError(["verify: --anchors (a file) or --anchors-from (a spec to read them with), not both"])
    if a.anchors:
        try:
            anchors = json.loads(Path(a.anchors).read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise PluginError(f"{a.anchors}: the anchors cannot be read ({e})") from None
    elif a.anchors_from:
        spec = _read(a.anchors_from, plugins=False)
        if not spec.identity or not spec.registry:
            raise SpecError([f"{a.anchors_from}: --anchors-from reads the anchors as the spec's agent, which this spec "
                             f"does not name"])
        anchors = asyncio.run(fetch_anchors(spec, transport=transport))
    problems, summary = verify(a.dir, public_key=a.key, webhook_secret=secret, anchors=anchors)
    _out({"holds": not problems, "problems": problems, **summary})
    return 0 if not problems else EXIT_FAILED


#: the options of keygen that belong to one kind of chip
_CHIP_OPTIONS = {"tpm2": ("tcti", "parent", "password"), "pkcs11": ("module", "pin", "token", "label", "id", "existing")}


def _chips_here(a) -> None:
    """Where this box's chips are: as a spec's `keys` says (--spec), or as the options do."""
    if a.spec:
        _read(a.spec, plugins=False).use_keys()
    keys.configure(tpm2_tcti=a.tcti, pkcs11_module=a.module, pkcs11_pin=_secret("--pin", a.pin))


def cmd_keygen(a) -> int:
    mine = _CHIP_OPTIONS.get(a.place, ())
    others = sorted({o for names in _CHIP_OPTIONS.values() for o in names if getattr(a, o) and o not in mine}
                    | ({o for o in ("rsa", "spec") if getattr(a, o)} if a.place == "file" else set()))
    if others:
        raise SpecError([f"keygen: --{o} does not go with a key in {'a file' if a.place == 'file' else a.place}" for o in others])
    if a.existing and a.rsa:
        raise SpecError(["keygen: --existing makes no key, so --rsa does not go with it"])
    if a.place == "file":
        from .evidence import keygen
        _out({"written": a.path, "public_key": keygen(a.path)})
        return 0
    if a.place == "pkcs11" and not (a.token and a.label):
        raise SpecError(["keygen: a key in a token needs --token (the token's label) and --label (the key's)"])
    _chips_here(a)

    def named() -> str:
        if a.existing:
            pem = keys.pkcs11_pem(a.token, a.label, a.id)
            keys.open_key(pem)                          # it is there, and it signs
            return pem
        return keys.make(a.place, rsa_bits=a.rsa, password=_secret("--password", a.password), parent=a.parent, token=a.token,
                         label=a.label, key_id=a.id)
    key = keys.open_key(keys.write_new(a.path, named), _secret("--password", a.password))
    _out({"written": a.path, "in": key.kind, "alg": key.alg, "public_key": base64.b64encode(key.public_raw).decode("ascii")})
    return 0


def cmd_csr(a) -> int:
    _chips_here(a)
    try:
        pem = Path(a.key).read_text(encoding="utf-8")
    except (OSError, ValueError) as e:
        raise PluginError(f"{a.key}: the key's file cannot be read ({type(e).__name__})") from None
    key = keys.open_key(pem, _secret("--password", a.password))
    if a.self_signed is None:
        sys.stdout.write(keys.certificate_request(key, common_name=a.name, uris=a.uri or [], dns=a.dns or []))
        return 0
    if len(a.uri or []) != 1:
        raise SpecError(["csr: an OPC UA certificate names one --uri, the application URI"])
    sys.stdout.write(keys.self_signed(key, common_name=a.name, uri=a.uri[0], days=a.self_signed, dns=a.dns or []))
    return 0


def cmd_quantum_card(a) -> int:
    """Print the quantum workload card extension for the backend this spec runs.

    Generated from the backend's own facts rather than typed, so a card cannot drift away from the machine
    it describes. The receipt's schema version and signing algorithm belong to the receipt builder; pass
    them until that module ships, and this refuses rather than inventing them."""
    from .quantum.backends import backend_from
    from .quantum.card import extension_for

    spec = _read(_spec_path(a.spec))
    sections = [p for p in list(spec.sinks.values()) + list(spec.sources.values())
                if p.type in ("quantum_submit", "quantum_results")]
    if not sections:
        _out({"error": "this spec runs no quantum backend: it has no quantum_submit sink and no "
                       "quantum_results source"})
        return EXIT_FAILED
    chosen = sections[0]
    if a.section:
        chosen = next((p for p in sections if p.name == a.section), None)
        if chosen is None:
            _out({"error": f"the spec has no quantum section named {a.section!r}",
                  "sections": [p.name for p in sections]})
            return EXIT_FAILED

    receipt = None
    if a.receipt_schema_version or a.receipt_signing_algorithm:
        receipt = {"schema_version": a.receipt_schema_version,
                   "signing_algorithm": a.receipt_signing_algorithm}
    try:
        ext = extension_for(backend_from(chosen.config.get("backend") or {}),
                            roles=[r.strip() for r in (a.roles or "provider,meter").split(",") if r.strip()],
                            receipt=receipt,
                            verification_rungs=[int(r) for r in (a.rungs or "1").split(",") if r.strip()],
                            residency=[r.strip() for r in (a.residency or "EU").split(",") if r.strip()])
    except Exception as exc:
        _out({"error": str(exc), "section": chosen.name})
        return EXIT_FAILED
    _out({"section": chosen.name, "extension": ext})
    return 0


def _chip_arguments(s: argparse.ArgumentParser) -> None:
    s.add_argument("--spec", help="a spec whose `keys` says where this box's chips are, instead of the next three")
    s.add_argument("--tcti", help="how the TPM is reached (device:/dev/tpmrm0); without it the system's own way")
    s.add_argument("--module", help="the token's PKCS#11 library (a path)")
    s.add_argument("--pin", help="the token's PIN (a reference: env:NAME, file:/path)")


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="tp-proxy", description="TheProtocol Proxy: a legacy system's agent identity "
                                "on TheProtocol, translating in both directions.",
                                epilog=MIGRATE_HINT)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("init", help="write proxy.yaml from the Agent Forge starter's .env and check it on the registry")
    s.add_argument("--from", dest="source", help="the starter's folder (default: here)")
    s.add_argument("--out", help="where to write the spec (default: <starter>/proxy.yaml)")
    s.add_argument("--force", action="store_true", help="write over an existing spec")
    s.add_argument("--no-check", action="store_true", help="write the spec only, ask the registry nothing")
    s = sub.add_parser("validate", help="check the spec and its plugins")
    s.add_argument("spec", nargs="?")
    s = sub.add_parser("register-key", help="hand the agent's own key over to its registry and sign in with it once")
    s.add_argument("spec", nargs="?")
    s.add_argument("--client-id", help="the agent's client id, when the spec names none (after a reset of its credentials: the new one)")
    s.add_argument("--client-secret", help="its client secret (a reference: env:NAME, file:/path)")
    s = sub.add_parser("run", help="run the proxy")
    s.add_argument("spec", nargs="?")
    s.add_argument("--dry-run", action="store_true", help="map and print what it would send; send nothing")
    s.add_argument("--once", action="store_true", help="stop once every source has finished and nothing is due")
    s.add_argument("--replay", action="append", metavar="SOURCE=POINT", help="read a source again from a point")
    s.add_argument("--no-service", action="store_true", help="no /health and /metrics listener")
    s.add_argument("--log-level", default=os.environ.get("TP_PROXY_LOG_LEVEL", "info"))
    s = sub.add_parser("status", help="the outbox, the switches, the breakers")
    s.add_argument("spec", nargs="?")
    s = sub.add_parser("dead", help="list the dead letters")
    s.add_argument("spec", nargs="?")
    s.add_argument("--mapping")
    s.add_argument("--limit", type=int, default=1000)
    s = sub.add_parser("personal", help="the fields marked as identifying a person, with their purpose")
    s.add_argument("spec", nargs="?")
    s = sub.add_parser("ring", help="the raw messages a summarized mapping keeps on the box; prove a summary's window")
    s.add_argument("spec", nargs="?")
    s.add_argument("--mapping")
    s.add_argument("--summary", help="a summary's record id (summary:FIRST-LAST): its window read back and its root made again")
    s = sub.add_parser("replay", help="send dead letters again")
    s.add_argument("spec", nargs="?")
    s.add_argument("--mapping")
    s.add_argument("--key", action="append")
    s.add_argument("--all", action="store_true")
    s = sub.add_parser("verify", help="check an evidence export offline")
    s.add_argument("dir")
    s.add_argument("--key", help="the signer's public key (base64) you expect; without it, any key that signed the "
                                 "manifest holds")
    s.add_argument("--webhook-secret", help="a reference (env:NAME, file:/path) to the registry webhook's secret")
    s.add_argument("--anchors", help="a file holding the registry's evidence anchors for the agent (what "
                                     "GET /api/v1/agents/me/evidence-anchors answers): every anchored head must be "
                                     "in the chain, and the manifest signed by a key an anchor pinned")
    s.add_argument("--anchors-from", help="a spec whose agent reads the anchors from its registry (the same check)")
    s = sub.add_parser("quantum-card", help="print the quantum workload card extension for this spec's backend")
    s.add_argument("spec", nargs="?")
    s.add_argument("--section", help="which quantum section to read, when the spec has several")
    s.add_argument("--roles", help="the roles the agent holds (default provider,meter)")
    s.add_argument("--rungs", help="the verification rungs offered (default 1)")
    s.add_argument("--residency", help="jurisdiction codes the data stays in (default EU)")
    s.add_argument("--receipt-schema-version", help="the receipt builder's schema version")
    s.add_argument("--receipt-signing-algorithm", help="the receipt builder's signing algorithm")
    from .migrate.cli import add as _add_migrate
    _add_migrate(sub)
    s = sub.add_parser("catalog", help="the built-in parts, the spec's schema and the mapping vocabulary (what a builder is made from)")
    s.add_argument("--json", action="store_true", help="print everything as one JSON document")
    s = sub.add_parser("keygen", help="make a private key: for the evidence export in a file, or any key of a spec in a chip")
    s.add_argument("path", help="the new file (0600): it holds the key, or it names the key in the chip")
    s.add_argument("--in", dest="place", choices=("file", *_CHIP_OPTIONS), default="file",
                   help="where the key is made and stays (default: the file)")
    s.add_argument("--rsa", type=int, choices=keys.RSA_BITS, help="an RSA key, for OPC UA (default: P-256)")
    s.add_argument("--password", help="tpm2: a password of the key's own (a reference: env:NAME, file:/path)")
    s.add_argument("--parent", help="tpm2: make it under a key that is kept in the TPM (a handle: 0x81000001)")
    s.add_argument("--token", help="pkcs11: the token's label")
    s.add_argument("--label", help="pkcs11: the key's label in the token")
    s.add_argument("--id", help="pkcs11: the key's id in the token, in hex (when two keys share a label)")
    s.add_argument("--existing", action="store_true", help="pkcs11: name a key that is in the token already, make none")
    _chip_arguments(s)
    s = sub.add_parser("csr", help="a certificate request for a key, signed where the key is (PEM, on stdout)")
    s.add_argument("key", help="the key's file")
    s.add_argument("--name", required=True, help="the subject's common name")
    s.add_argument("--uri", action="append", help="a URI in the certificate (OPC UA: the application URI)")
    s.add_argument("--dns", action="append", help="a host name in the certificate")
    s.add_argument("--password", help="the key's own password, when it has one (a reference)")
    s.add_argument("--self-signed", type=int, metavar="DAYS", help="a certificate for OPC UA instead, signed by the key itself")
    _chip_arguments(s)
    for name, help_ in (("pause", "stop sending (all mappings, or one)"), ("resume", "send again")):
        s = sub.add_parser(name, help=help_)
        s.add_argument("spec", nargs="?", help="the spec (default ./proxy.yaml)")
        s.add_argument("mapping", nargs="?")
        if name == "resume":
            s.add_argument("--all", action="store_true", help="every pause and every breaker")
    return p


def main(argv: Optional[List[str]] = None, *, transport: Optional[httpx.AsyncBaseTransport] = None) -> int:
    a = parser().parse_args(argv)
    if a.cmd in ("pause", "resume") and a.spec and not a.mapping and not re.search(r"\.(ya?ml|json)$", a.spec):
        a.spec, a.mapping = None, a.spec      # `tp-proxy pause gate-out`: one argument that is not a spec file
    try:
        if a.cmd == "init":
            try:
                return cmd_init(a, transport)
            finally:
                print(MIGRATE_HINT, file=sys.stderr)
        if a.cmd == "validate":
            return cmd_validate(a)
        if a.cmd == "register-key":
            return cmd_register_key(a, transport)
        if a.cmd == "run":
            return cmd_run(a, transport)
        if a.cmd == "status":
            return cmd_status(a)
        if a.cmd == "dead":
            return cmd_dead(a)
        if a.cmd == "replay":
            return cmd_replay(a)
        if a.cmd == "personal":
            return cmd_personal(a)
        if a.cmd == "ring":
            return cmd_ring(a)
        if a.cmd in ("pause", "resume"):
            return cmd_switch(a, a.cmd == "pause")
        if a.cmd == "verify":
            return cmd_verify(a, transport)
        if a.cmd == "keygen":
            return cmd_keygen(a)
        if a.cmd == "csr":
            return cmd_csr(a)
        if a.cmd == "quantum-card":
            return cmd_quantum_card(a)
        if a.cmd == "catalog":
            from . import catalog as _catalog
            doc = _catalog.build()
            sys.stdout.write(_catalog.dumps(doc) if a.json else _catalog.table(doc) + "\n")
            return 0
        if a.cmd == "migrate":
            from .migrate.cli import run as _run_migrate
            return _run_migrate(a, transport)
    except SpecError as e:
        print(str(e), file=sys.stderr)
        return EXIT_SPEC
    except (PluginError, keys.KeyUnavailable) as e:
        print(f"tp-proxy: {e}", file=sys.stderr)
        return EXIT_FAILED
    return EXIT_FAILED  # pragma: no cover


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
