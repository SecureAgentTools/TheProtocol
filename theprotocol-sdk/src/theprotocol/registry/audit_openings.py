"""ZKP openings under an audit grant (V0671 71-A7, order gwo_2a90f22d66d48e16ccbc7bd8): seal, open, and check one offline.

An attestation proves a rule held for figures its agent COMMITTED to: the circuit outputs a Poseidon2 commitment to them and a salt. Under an
audit grant the auditor asks the frame for the opening of one attestation's commitment; the attestation's agent answers with the private figures
and the salt, sealed to the key the grant names; the frame stores the sealed opening and never reads it.

The envelope is HPKE (RFC 9180), base mode, DHKEM(X25519, HKDF-SHA256), HKDF-SHA256, AES-256-GCM, through cryptography's single-shot API
(cryptography >= 47.0, which first shipped hazmat.primitives.hpke): {"alg": ALG, "enc": base64 32-byte encapsulated key, "ct": base64 ciphertext},
sealed under the info ``info_for(grant_id, attestation_id, agent_did)``, which binds the opening to its grant, its attestation and its agent (the
single-shot API takes no associated data; a different info derives a different key and the opening does not open).

  seal(opening, recipient_pub_b64, info)          the agent, for the frame's POST /api/v1/agent/audit-openings/{id}
  open_sealed(sealed, private_key, info)          the auditor; OpeningError if it does not open (another key, info, or an edited ciphertext)
  check_opening(opening, attestation, circuit_dir) the auditor, offline: re-runs the policy's own circuit with nargo, the attestation's public
                                                  inputs and the opening's private ones, and compares the commitment it outputs with the
                                                  attestation's. No hash is re-implemented here: the circuit's own Poseidon2 decides.

check_opening answers (ok, reason): ok; mismatch (the opening commits to other figures: refused); rule_fails (the circuit refuses the figures: they
do not satisfy the policy); missing_input (an input the circuit needs is in neither the attestation nor the opening); no_commitment (the
attestation states none); not_executed (nargo is not there or failed otherwise). Never raises for a bad opening.
"""
from __future__ import annotations

import base64
import json
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Union

ALG = "HPKE-base-X25519-HKDFSHA256-AES256GCM"
OPENING_KIND = "tp.audit.opening.v1"
# BN254's scalar field: the commitments are elements of it, and nargo prints a negative representative for the upper half
FIELD_ORDER = 21888242871839275222246405745257275088548364400416034343698204186575808495617
META_INPUTS = ("reference_label",)


class OpeningError(Exception):
    pass


@dataclass(frozen=True)
class OpeningResult:
    ok: bool
    reason: Optional[str] = None
    computed: Optional[int] = None
    stated: Optional[int] = None

    def __bool__(self) -> bool:
        return self.ok


def info_for(grant_id: str, attestation_id: str, agent_did: str) -> str:
    return f"tp.audit.opening.v1|{grant_id}|{attestation_id}|{agent_did}"


def _suite():
    from cryptography.hazmat.primitives import hpke
    return hpke.Suite(hpke.KEM.X25519, hpke.KDF.HKDF_SHA256, hpke.AEAD.AES_256_GCM)


def make_opening(attestation_id: str, circuit_id: str, private_inputs: Dict[str, Any]) -> Dict[str, Any]:
    return {"kind": OPENING_KIND, "attestation_id": str(attestation_id), "circuit_id": circuit_id,
            "private_inputs": {k: str(v) for k, v in private_inputs.items()}}


def seal(opening: Dict[str, Any], recipient_pub_b64: str, info: str) -> Dict[str, str]:
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PublicKey
    pub = X25519PublicKey.from_public_bytes(base64.b64decode(recipient_pub_b64, validate=True))
    plaintext = json.dumps(opening, sort_keys=True, separators=(",", ":")).encode("utf-8")
    out = _suite().encrypt(plaintext, pub, info=info.encode("utf-8"))
    return {"alg": ALG, "enc": base64.b64encode(out[:32]).decode(), "ct": base64.b64encode(out[32:]).decode()}


def open_sealed(sealed: Dict[str, Any], private_key: Union[str, bytes, Any], info: str) -> Dict[str, Any]:
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    if isinstance(private_key, str):
        private_key = base64.b64decode(private_key, validate=True)
    if isinstance(private_key, bytes):
        private_key = X25519PrivateKey.from_private_bytes(private_key)
    if not isinstance(sealed, dict) or sealed.get("alg") != ALG:
        raise OpeningError(f"not an opening sealed with {ALG}")
    try:
        blob = base64.b64decode(sealed["enc"], validate=True) + base64.b64decode(sealed["ct"], validate=True)
        opened = json.loads(_suite().decrypt(blob, private_key, info=info.encode("utf-8")))
    except Exception as e:  # noqa: BLE001 — one answer for every way it does not open
        raise OpeningError(f"the opening does not open with this key and info ({type(e).__name__})") from None
    if not isinstance(opened, dict) or opened.get("kind") != OPENING_KIND:
        raise OpeningError("not an opening")
    return opened


def _field(v: Any) -> Optional[int]:
    if v is None:
        return None
    s = str(v).strip()
    try:
        return int(s, 16) % FIELD_ORDER if s.lower().startswith(("0x", "-0x")) else int(s) % FIELD_ORDER
    except ValueError:
        return None


def stated_commitment(attestation: Dict[str, Any], name: Optional[str] = None) -> Optional[int]:
    """The attestation's commitment: by name in its public outputs or its stated public inputs, else the last of the proof's public values."""
    for where in ("public_outputs", "public_inputs"):
        d = attestation.get(where) or {}
        if name and name in d:
            return _field(d[name])
        if not name:
            hits = [v for k, v in d.items() if k.endswith("commitment")]
            if len(hits) == 1:
                return _field(hits[0])
    ppv = attestation.get("proof_public_values")
    return _field(ppv[-1]) if isinstance(ppv, list) and ppv else None


def _abi_names(circuit_dir: Path) -> list:
    """The circuit's inputs, in its own Prover.toml's order (every policy circuit ships one)."""
    names = []
    for line in (circuit_dir / "Prover.toml").read_text().splitlines():
        m = re.match(r"\s*([A-Za-z_][A-Za-z0-9_]*)\s*=", line)
        if m:
            names.append(m.group(1))
    return names


def _nargo_runner(nargo: str) -> Callable[[Path], str]:
    def run(work: Path) -> str:
        p = subprocess.run([nargo, "execute"], cwd=str(work), capture_output=True, text=True, timeout=120)
        return (p.stdout or "") + (p.stderr or "")
    return run


def check_opening(opening: Dict[str, Any], attestation: Dict[str, Any], circuit_dir: Union[str, Path], *, commitment_name: Optional[str] = None,
                  nargo: str = "nargo", runner: Optional[Callable[[Path], str]] = None) -> OpeningResult:
    stated = stated_commitment(attestation, commitment_name)
    if stated is None:
        return OpeningResult(False, "no_commitment")
    src = Path(circuit_dir)
    public = {k: v for k, v in (attestation.get("public_inputs") or {}).items() if k not in META_INPUTS}
    private = dict((opening or {}).get("private_inputs") or {})
    try:
        names = _abi_names(src)
    except OSError:
        return OpeningResult(False, "not_executed", stated=stated)
    values = {}
    for n in names:
        v = private.get(n, public.get(n))
        if v is None:
            return OpeningResult(False, "missing_input", stated=stated)
        values[n] = str(v)
    if runner is None:
        if shutil.which(nargo) is None:
            return OpeningResult(False, "not_executed", stated=stated)
        runner = _nargo_runner(nargo)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "circuit"
        shutil.copytree(src, work, ignore=shutil.ignore_patterns("target", "Prover.toml"))
        (work / "Prover.toml").write_text("".join(f'{n} = "{values[n]}"\n' for n in names))
        try:
            out = runner(work)
        except Exception:  # noqa: BLE001
            return OpeningResult(False, "not_executed", stated=stated)
    m = re.search(r"Circuit output:\s*Field\((-?(?:0x)?[0-9a-fA-F]+)\)", out or "")
    if m is None:
        return OpeningResult(False, "rule_fails" if "Assertion failed" in (out or "") else "not_executed", stated=stated)
    computed = _field(m.group(1))
    return OpeningResult(computed == stated, None if computed == stated else "mismatch", computed=computed, stated=stated)
