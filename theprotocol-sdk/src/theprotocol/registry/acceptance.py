"""Offline check of an agreed test: the agreement, the delivery and the verdict (V0677 77-A7, order gwo_c8e0a15a562dcb8d88a68305;
DESIGN_2026-11-25_AGREED_TESTS.md).

A Guild order or a contract milestone may carry a machine test its poster named before the first bid (the agreement,
``theprotocol.acceptance/1``). A checker with no interest in the answer signs a verdict on a delivery (``theprotocol.acceptance-verdict/1``),
and the registry's verify step refuses a payout the verdict does not cover. This module checks the three documents with nothing but
themselves and the checker's public key: no account, no registry, no network.

The formats are the registry's (AgentVault services/acceptance.py):

  canonical JSON   ``theprotocol.quantum.receipts.canonical``, the registry's own function byte for byte (keys sorted, no spaces, UTF-8,
                   ASCII keys, no floating-point number); a digest is "sha256:" and the hex SHA-256 of a document's canonical JSON
  the agreement    {type, kind, params, checker, on_pass, verdict_within_hours, binding: {rail, ref, seq, spec_digest}}, recorded once;
                   the binding's spec_digest is the digest of {title, spec} (an order) or {title, terms} (a milestone)
  the delivery     the deliverable as the work holds it; its digest is the verdict's delivery_digest
  the verdict      {type, agreement_digest, delivery_digest, outcome, evidence_digest, reason?, checker, signed_at,
                    signature: {algorithm: Ed25519, public_key, value}}: value is Ed25519 over "theprotocol.acceptance-verdict/1\\n" and the
                   canonical JSON of the verdict without the value, so the algorithm and the key are signed too

``verify_acceptance(agreement, delivery, verdict, checker_keys=, work=, agreement_digest=, verdict_digest=)`` answers an
``AcceptanceReport``: one ``Check`` per rule (``CHECK_IDS``, in order), each passed, failed or not checked (``ok`` True, False or None, with
the reason), and ``ok`` only when no check failed. It never raises: a document it cannot read, or a member of a shape no registry writes
(a kind that is a list), fails the checks that need it.

  agreement         a theprotocol.acceptance/1 as a registry records it: its members, a kind of the closed list, the one kind of checker
                    of that kind, on_pass gate, verdict_within_hours 1 to 720, and the binding the registry wrote; a hash_match commits
                    {delivery_digest}, a schema test is {schema} (77-A2's params) and a tolerance test names numeric-tolerance/v1.0's
                    parameters (theprotocol.compute.tolerance)
  agreement_digest  the verdict names this agreement's digest (and the registry recorded that digest, when it is given)
  binding           the agreement binds this work: its rail, its reference, its milestone and its spec's digest (needs ``work``)
  delivery          the verdict names this delivery's digest
  verdict           a theprotocol.acceptance-verdict/1: an outcome passed, failed or could_not_check, and an evidence digest; a hash_match
                    outcome is recomputed from the delivery (passed exactly when its digest is the one the agreement commits); a schema
                    outcome is not (it needs the registry's JSON Schema subset and step bound): the registry's record decides it; a
                    tolerance verdict that passes or fails names the committed opening as its evidence, and with the opening given
                    (``opening=``) its outcome is recomputed from the delivery, exactly as the registry computed it
  checker           the verdict names the agreed checker
  independent       the checker is neither party of the work (needs the parties in ``work``; the registry's related-party rule, one
                    developer or one organization, at the agreement and at the verdict, is not repeated offline)
  signature         the verdict's Ed25519 signature verifies (a kind the registry recomputes carries none: the registry's own record)
  checker_key       it is signed with a key of the agreed checker (``checker_keys``): a signature by a key nobody vouched for proves nothing
  verdict_digest    the verdict is the one the registry recorded for this delivery (needs its recorded digest); for a kind the registry
                    recomputes it is required, as nothing else anchors an unsigned verdict: without it that verdict is not valid

Command line:
    python -m theprotocol.registry.acceptance --agreement TEST.json (--order ORDER.json | --delivery DELIVERY.json) --key KEY.json
        [--verdict VERDICT.json] [--opening OPENING.json]
TEST.json is the registry's read of the work's test (GET /api/v1/acceptance/{rail}/{ref}) or a bare agreement; ORDER.json the order as a
party reads it (GET /api/v1/guild/orders/{id}: the deliverable, the binding's work and the parties) and DELIVERY.json a bare deliverable;
KEY.json the checker's key (an attestor's GET /api/v1/agents/{did}/public-key answer, a JWK or a list of them). Without --verdict the
verdict is the read's for this delivery (the first one recorded, as the registry counts it). OPENING.json is a tolerance test's
opening, which the poster keeps (the registry records only its digest). Whether a verdict is the one the registry
recorded is read from TEST.json's verdicts only: a verdict_digest a --verdict file carries (a recorded {verdict, verdict_digest}) is never
taken for the registry's record. It reads only those files, prints one line
per check and the verdict, and exits 0 when the verdict is valid and says passed, 3 when it is valid and says failed or could_not_check,
1 when it is not valid, 2 for a usage error. Requires ``cryptography`` (pip install 'theprotocol-sdk[verify]').
"""
from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from ..compute import tolerance
from ..quantum.receipts import ReceiptError, _b64url, _jwk_bytes, _unb64url, canonical, digest_of, same_key
from ._needs import MISSING, cryptography_missing

AGREEMENT_TYPE = "theprotocol.acceptance/1"
VERDICT_TYPE = "theprotocol.acceptance-verdict/1"
VERDICT_PREFIX = b"theprotocol.acceptance-verdict/1\n"
RAILS = ("guild_work_order", "contract_milestone")
KINDS = ("schema", "hash_match", "ci", "attested", "tolerance")
CHECKER_OF_KIND = {"schema": "registry", "hash_match": "registry", "ci": "host_checker", "attested": "agent", "tolerance": "registry"}
SIGNED_CHECKERS = ("agent", "host_checker")           # the registry's own verdict (a kind it recomputes) carries no signature
OUTCOMES = ("passed", "failed", "could_not_check")
MAX_VERDICT_HOURS = 720
_AGREEMENT_MEMBERS = {"type", "kind", "params", "checker", "on_pass", "verdict_within_hours", "binding"}
_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")

CHECK_IDS = ("agreement", "agreement_digest", "binding", "delivery", "verdict", "checker", "independent", "signature", "checker_key",
             "verdict_digest")

SAYS = {
    "agreement": "the agreement is a theprotocol.acceptance/1 as a registry records it",
    "agreement_digest": "the verdict names this agreement",
    "binding": "the agreement binds this work and its spec",
    "delivery": "the verdict names this delivery",
    "verdict": "the verdict is a theprotocol.acceptance-verdict/1",
    "checker": "the verdict names the agreed checker",
    "independent": "the checker is neither party of the work",
    "signature": "the verdict's Ed25519 signature verifies",
    "checker_key": "it is signed with a key of the agreed checker",
    "verdict_digest": "the verdict is the one the registry recorded",
}
OUTCOME_WORDS = {"passed": "PASSED", "failed": "FAILED", "could_not_check": "COULD NOT BE CHECKED (the poster's own check decides)"}


@dataclass
class Check:
    id: str
    ok: Optional[bool]          # True passed, False failed, None not checked (the detail says why)
    detail: str = ""


@dataclass
class AcceptanceReport:
    ok: bool
    checks: List[Check]
    kind: Optional[str] = None
    outcome: Optional[str] = None
    digests: Dict[str, Optional[str]] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        """The verdict is valid and says the delivery passed its agreed test."""
        return self.ok and self.outcome == "passed"

    def check(self, check_id: str) -> Check:
        return next(c for c in self.checks if c.id == check_id)

    def lines(self) -> List[str]:
        mark = {True: "ok  ", False: "FAIL", None: "--  "}
        out = [f"{mark[c.ok]} {SAYS[c.id]}" + (f" ({c.detail})" if c.detail else "") for c in self.checks]
        made = [c for c in self.checks if c.ok is not None]
        bad = [c.id for c in self.checks if c.ok is False]
        skipped = [c.id for c in self.checks if c.ok is None]
        if bad:
            out.append(f"NOT VALID ({len(made) - len(bad)} of {len(made)} checks held): {', '.join(bad)}")
        else:
            who = "the agreed checker's" if (self.kind and CHECKER_OF_KIND.get(self.kind) in SIGNED_CHECKERS) else "the registry's own"
            out.append(f"VALID: {who} verdict on this delivery: the test ({self.kind}) {OUTCOME_WORDS.get(self.outcome, self.outcome)} "
                       f"({len(made)} of {len(self.checks)} checked" + (f"; not checked: {', '.join(skipped)}" if skipped else "") + ")")
        return out


# ── the documents' own rules ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def _short(digest: Any) -> str:
    return str(digest)[:23]


def spec_digest_of(work: Mapping[str, Any]) -> str:
    """What the work is, as the binding commits to it: the order's {title, spec}, or the milestone's {title, terms}."""
    if work.get("rail", "guild_work_order") == "guild_work_order":
        return digest_of({"title": work.get("title") or "", "spec": work.get("spec") or ""})
    terms = work.get("terms")
    return digest_of({"title": work.get("title") or "", "terms": terms if isinstance(terms, dict) else {}})


def signed_bytes(verdict: Mapping[str, Any]) -> bytes:
    """The bytes a verdict's signature value signs: the prefix and the verdict without the value."""
    sig = dict(verdict.get("signature") or {})
    sig.pop("value", None)
    unsigned = dict(verdict)
    unsigned["signature"] = sig
    return VERDICT_PREFIX + canonical(unsigned)


def sign_verdict(verdict: Mapping[str, Any], private_key) -> Dict[str, Any]:
    """The verdict with its Ed25519 signature, as a checker signs it (`private_key`: cryptography's Ed25519PrivateKey)."""
    from cryptography.hazmat.primitives import serialization
    raw = private_key.public_key().public_bytes(encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw)
    out = {k: v for k, v in verdict.items() if k != "signature"}
    out["signature"] = {"algorithm": "Ed25519", "public_key": {"kty": "OKP", "crv": "Ed25519", "x": _b64url(raw)}}
    out["signature"]["value"] = _b64url(private_key.sign(signed_bytes(out)))
    return out


def _agreement_problems(a: Any) -> List[str]:
    if not isinstance(a, dict):
        return ["the agreement is not a JSON object"]
    out = []
    if set(a) != _AGREEMENT_MEMBERS:
        out.append(f"its members are {', '.join(sorted(_AGREEMENT_MEMBERS))}")
    if a.get("type") != AGREEMENT_TYPE:
        out.append(f"type is {AGREEMENT_TYPE}")
    kind = a.get("kind") if isinstance(a.get("kind"), str) else None        # never a lookup keyed by a list or an object of the document
    if kind not in KINDS:
        out.append(f"kind is one of {', '.join(KINDS)}")
    params = a.get("params")
    if not isinstance(params, dict):
        out.append("params is an object")
    elif kind == "hash_match" and not (set(params) == {"delivery_digest"} and isinstance(params["delivery_digest"], str)
                                       and _DIGEST.match(params["delivery_digest"])):
        out.append("a hash_match test commits {delivery_digest: sha256:<hex>} and nothing else")
    elif kind == "schema" and not (set(params) == {"schema"} and isinstance(params["schema"], dict)):
        out.append("a schema test is {schema: an object} and nothing else")
    elif kind == "tolerance":
        out.extend(f"a tolerance test's {p}" for p in tolerance.params_problems(params))
    checker = a.get("checker")
    want = CHECKER_OF_KIND.get(kind)
    if want and not (isinstance(checker, dict) and checker.get("kind") == want
                     and set(checker) == ({"kind", "did"} if want == "agent" else {"kind"})
                     and (want != "agent" or (isinstance(checker.get("did"), str) and checker["did"].startswith("did:")))):
        out.append(f"a {kind} test is checked by {want}" + (" (an agent: {kind: agent, did})" if want == "agent" else ""))
    if a.get("on_pass") != "gate":
        out.append("on_pass is gate")
    h = a.get("verdict_within_hours")
    if not isinstance(h, int) or isinstance(h, bool) or not 1 <= h <= MAX_VERDICT_HOURS:
        out.append(f"verdict_within_hours is a whole number from 1 to {MAX_VERDICT_HOURS}")
    b = a.get("binding")
    if not (isinstance(b, dict) and set(b) == {"rail", "ref", "seq", "spec_digest"} and b.get("rail") in RAILS
            and isinstance(b.get("ref"), str) and b["ref"] and isinstance(b.get("spec_digest"), str) and _DIGEST.match(b["spec_digest"])
            and ((b.get("rail") == "guild_work_order" and b.get("seq") is None)
                 or (b.get("rail") == "contract_milestone" and isinstance(b.get("seq"), int) and not isinstance(b.get("seq"), bool)))):
        out.append("the binding is {rail, ref, seq, spec_digest} as the registry writes it")
    return out


def recomputed_outcome(agreement: Any, delivery_digest: Optional[str]) -> Tuple[Optional[str], str]:
    """(the outcome, why) a test gives on a delivery whose digest is `delivery_digest`, where it can be recomputed offline: hash_match passes
    exactly when that digest is the one the agreement commits (DESIGN_2026-11-25_AGREED_TESTS.md rung 1; the registry's
    services/acceptance_recompute.verdict_of). (None, "") for every other kind, and where the agreement commits no well-formed digest."""
    if not isinstance(agreement, dict) or agreement.get("kind") != "hash_match" or not delivery_digest:
        return None, ""
    params = agreement.get("params") if isinstance(agreement.get("params"), dict) else {}
    committed = params.get("delivery_digest")
    if not (isinstance(committed, str) and _DIGEST.match(committed)):
        return None, ""
    if delivery_digest == committed:
        return "passed", "the delivery's digest is the one the agreement commits"
    return "failed", "the delivery's digest is not the one the agreement commits"


def tolerance_outcome(agreement: Any, delivery: Any, opening: Any) -> Tuple[Optional[str], str]:
    """(the outcome, why) of a tolerance test on a delivery, computed with the opening the poster showed, as the registry
    computes it (theprotocol.compute.tolerance, its bytes). (None, why) where it cannot be: the agreement is not a tolerance
    test, or the opening is not the one it commits."""
    if not isinstance(agreement, dict) or agreement.get("kind") != "tolerance":
        return None, "not a tolerance test"
    params = agreement.get("params") if isinstance(agreement.get("params"), dict) else {}
    try:
        if tolerance.params_problems(params):
            return None, "the agreement's parameters are not a tolerance test's"
        wrong = tolerance.opening_problems(params, opening)
        if wrong:
            return None, "the opening given: " + "; ".join(wrong)
        outcome, reason, _counts = tolerance.outcome(params, opening, delivery)
    except Exception as e:  # noqa: BLE001: never an exception out of a check
        return None, f"the opening or the delivery cannot be read: {type(e).__name__}"
    return outcome, reason


def _digest(doc: Any) -> Tuple[Optional[str], str]:
    try:
        return digest_of(doc), ""
    except ReceiptError as e:
        return None, f"it cannot be put in canonical form: {e}"
    except Exception as e:  # noqa: BLE001: never an exception out of a check
        return None, f"it cannot be read: {type(e).__name__}"


def _keys(value: Any) -> List[Dict[str, Any]]:
    """The Ed25519 JWKs a caller named: a JWK, a list of them, {"keys": [...]} or a public-key route's answer {"public_key_jwk": {...}}."""
    if isinstance(value, dict):
        if isinstance(value.get("public_key_jwk"), dict):
            return [value["public_key_jwk"]]
        if isinstance(value.get("keys"), list):
            return [k for k in value["keys"] if isinstance(k, dict)]
        return [value] if value.get("kty") else []
    if isinstance(value, (list, tuple)):
        return [k for v in value for k in _keys(v)]
    return []


def _signature_problem(verdict: Mapping[str, Any]) -> Optional[str]:
    sig = verdict.get("signature")
    if not isinstance(sig, Mapping) or set(sig) != {"algorithm", "public_key", "value"} or sig.get("algorithm") != "Ed25519":
        return "the signature is {algorithm: Ed25519, public_key, value}"
    raw, value = _jwk_bytes(sig.get("public_key")), _unb64url(sig.get("value"))
    if raw is None or value is None or len(value) != 64:
        return "the signature is not an Ed25519 signature"
    if cryptography_missing():
        return MISSING
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    try:
        message = signed_bytes(verdict)
    except ReceiptError as e:
        return f"the verdict cannot be put in canonical form: {e}"
    except Exception as e:  # noqa: BLE001: never an exception out of a check (a verdict nested too deeply)
        return f"the verdict cannot be read: {type(e).__name__}"
    try:
        Ed25519PublicKey.from_public_bytes(raw).verify(value, message)
    except InvalidSignature:
        return "the signature does not verify"
    except ValueError:
        return "the public key is not a valid Ed25519 key"
    return None


def _parties(work: Mapping[str, Any]) -> List[str]:
    names = ("poster_did", "worker_did") if work.get("rail", "guild_work_order") == "guild_work_order" else ("client_did", "provider_did")
    return [work[n] for n in names if isinstance(work.get(n), str) and work[n]]


# ── the check ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def verify_acceptance(agreement: Any, delivery: Any, verdict: Any, *, checker_keys: Any = None, work: Optional[Mapping[str, Any]] = None,
                      agreement_digest: Optional[str] = None, verdict_digest: Optional[str] = None,
                      opening: Any = None) -> AcceptanceReport:
    """Check an agreed test's verdict on a delivery offline (the module's text names each check). `work` is the work as its registry holds
    it: rail, ref, seq, title and spec (an order) or terms (a milestone), and the parties (work_of_order builds it from an order's read).
    `opening`: a tolerance test's opening, to recompute its verdict's outcome (an opening that is not the committed one fails the
    verdict check: the recompute asked for cannot be made)."""
    checks: List[Check] = []

    def chk(cid: str, ok: Optional[bool], detail: str = "") -> None:
        checks.append(Check(cid, ok, detail))

    a = agreement if isinstance(agreement, dict) else {}
    v = verdict if isinstance(verdict, dict) else {}
    problems = _agreement_problems(agreement)
    kind = a.get("kind") if a.get("kind") in KINDS else None
    agreed = a.get("checker") if isinstance(a.get("checker"), dict) else {}
    agreed_kind = agreed.get("kind") if isinstance(agreed.get("kind"), str) else None
    who = {"agent": f"checked by the agent {agreed.get('did')}", "host_checker": "checked by the host checker",
           "registry": "recomputed by the registry"}.get(agreed_kind, "")
    chk("agreement", not problems, "; ".join(problems) if problems else f"{kind}, {who}")

    ad, why = _digest(agreement) if isinstance(agreement, dict) else (None, "no agreement")
    if ad is None:
        chk("agreement_digest", False, why)
    elif v.get("agreement_digest") != ad:
        chk("agreement_digest", False, f"the verdict names {_short(v.get('agreement_digest'))}, this agreement is {_short(ad)}")
    elif agreement_digest is not None and agreement_digest != ad:
        chk("agreement_digest", False, f"the registry recorded {_short(agreement_digest)}, this agreement is {_short(ad)}")
    else:
        chk("agreement_digest", True, _short(ad))

    b = a.get("binding") if isinstance(a.get("binding"), dict) else {}
    if work is None:
        chk("binding", None, "no work given: pass the order")
    elif not isinstance(work, Mapping):
        chk("binding", False, "the work given is not an object")
    else:
        rail = work.get("rail", "guild_work_order")
        seq = work.get("seq")
        where = f"{rail} {work.get('ref')}" + (f" milestone {seq}" if seq is not None else "")
        try:
            spec = spec_digest_of(work)
        except ReceiptError as e:
            spec = None
            where = f"the work's spec cannot be put in canonical form: {e}"
        except Exception as e:  # noqa: BLE001: never an exception out of a check
            spec = None
            where = f"the work's spec cannot be read: {type(e).__name__}"
        if (b.get("rail"), b.get("ref"), b.get("seq")) != (rail, work.get("ref"), seq):
            chk("binding", False, f"the agreement binds {b.get('rail')} {b.get('ref')}" + (f" milestone {b.get('seq')}" if b.get("seq") else "")
                + f", not {where}")
        elif spec is None or b.get("spec_digest") != spec:
            chk("binding", False, f"the spec's digest is not the one the agreement binds ({where})")
        else:
            chk("binding", True, where)

    if not isinstance(delivery, dict) or not delivery:
        dd, why = None, "the delivery is a non-empty JSON object (the work's deliverable)"
    else:
        dd, why = _digest(delivery)
    if dd is None:
        chk("delivery", False, why)
    elif v.get("delivery_digest") != dd:
        chk("delivery", False, f"the verdict names {_short(v.get('delivery_digest'))}, this delivery is {_short(dd)}")
    else:
        chk("delivery", True, _short(dd))

    vp = []
    if not v:
        vp.append("the verdict is not a JSON object")
    else:
        if v.get("type") != VERDICT_TYPE:
            vp.append(f"type is {VERDICT_TYPE}")
        if v.get("outcome") not in OUTCOMES:
            vp.append(f"outcome is one of {', '.join(OUTCOMES)}")
        if not (isinstance(v.get("evidence_digest"), str) and v["evidence_digest"].startswith("sha256:")):
            vp.append("evidence_digest is sha256:<hex> of what the checker examined")
    truth, because = recomputed_outcome(a, dd) if not problems else (None, "")
    if kind == "tolerance" and not problems and v:
        committed = a["params"].get("opening_digest")
        if v.get("outcome") in ("passed", "failed") and v.get("evidence_digest") != committed:
            vp.append(f"a tolerance verdict that passes or fails names the committed opening {_short(committed)} as its evidence, "
                      f"not {_short(v.get('evidence_digest'))}")
        if opening is not None:
            got, why_got = tolerance_outcome(a, delivery, opening)
            if got is None:
                vp.append(f"not recomputed: {why_got}")
            elif v.get("outcome") in ("passed", "failed"):
                truth, because = got, why_got
            else:
                because = f"with the opening it gives {got}; the registry checks one delivery per opening"
    if truth and v.get("outcome") in OUTCOMES and v.get("outcome") != truth:
        vp.append(f"its outcome is {v.get('outcome')}, and the agreed test recomputed on this delivery gives {truth} ({because})")
    chk("verdict", not vp, "; ".join(vp) if vp else str(v.get("outcome")) + (f", recomputed: {because}" if truth else
                                                                         (f" ({because})" if because else "")))

    named = v.get("checker")
    chk("checker", bool(agreed) and named == agreed, "" if (agreed and named == agreed) else f"the verdict names {named}, the agreement {agreed}")

    if agreed_kind in ("registry", "host_checker"):
        chk("independent", True, f"the {'registry' if agreed_kind == 'registry' else 'host checker'} is no party")
    elif not isinstance(work, Mapping) or not _parties(work):
        chk("independent", None, "the work's parties were not given")
    else:
        party = agreed.get("did") in _parties(work)
        chk("independent", not party, "the attestor is a party of the work" if party else "")

    registry_own = agreed_kind == "registry"
    if registry_own:
        chk("signature", None, "not needed: the registry's own verdict carries no signature; it counts only as the registry's record")
        chk("checker_key", None, "not needed: the registry's own verdict")
    else:
        why = _signature_problem(v) if v else "no verdict"
        chk("signature", why is None, why or "")
        keys = _keys(checker_keys)
        if not keys:
            chk("checker_key", False, "no key of the agreed checker was given")
        else:
            pub = (v.get("signature") or {}).get("public_key") if isinstance(v.get("signature"), dict) else None
            chk("checker_key", any(same_key(pub, k) for k in keys), "" if any(same_key(pub, k) for k in keys) else
                "signed with a key the agreed checker's keys do not include")

    vd, _why = _digest(verdict) if v else (None, "")
    if verdict_digest is None and registry_own:
        chk("verdict_digest", False, "the registry's own verdict carries no signature, so it counts only as the one the registry recorded, and "
                                     "the registry's digest of it was not given (check it beside the registry's read of the test)")
    elif verdict_digest is None:
        chk("verdict_digest", None, "the registry's digest of it was not given")
    else:
        chk("verdict_digest", vd is not None and vd == verdict_digest,
            _short(vd) if vd == verdict_digest else f"the registry recorded {_short(verdict_digest)}, this verdict is {_short(vd)}")

    ok = not any(c.ok is False for c in checks)
    return AcceptanceReport(ok=ok, checks=checks, kind=kind, outcome=v.get("outcome") if v.get("outcome") in OUTCOMES else None,
                            digests={"agreement": ad, "delivery": dd, "verdict": vd})


# ── what a party saves from the registry, read ───────────────────────────────────────────────────────────────────────────────────────

def agreement_from(doc: Any) -> Tuple[Any, Optional[str], List[Dict[str, Any]]]:
    """(the agreement, the digest the registry recorded, the verdicts recorded) out of the registry's read of a work's test
    (GET /api/v1/acceptance/{rail}/{ref}), a recorded test_agreed payload {agreement, agreement_digest}, or a bare agreement."""
    if isinstance(doc, dict) and "verdicts" in doc and "agreement" in doc:
        inner = doc.get("agreement")
        verdicts = [x for x in doc["verdicts"] if isinstance(x, dict)] if isinstance(doc.get("verdicts"), list) else []
        if isinstance(inner, dict) and isinstance(inner.get("agreement"), dict):
            return inner["agreement"], inner.get("agreement_digest"), verdicts
        return None, None, verdicts
    if isinstance(doc, dict) and isinstance(doc.get("agreement"), dict):
        return doc["agreement"], doc.get("agreement_digest"), []
    return doc, None, []


def verdict_from(doc: Any) -> Tuple[Any, Optional[str]]:
    """(the verdict, the digest the registry recorded) out of a recorded test_verdict payload {verdict, verdict_digest} or a bare verdict."""
    if isinstance(doc, dict) and isinstance(doc.get("verdict"), dict):
        return doc["verdict"], doc.get("verdict_digest")
    return doc, None


def work_of_order(doc: Any) -> Tuple[Optional[Dict[str, Any]], Any]:
    """(the work, the deliverable) out of a Guild order as a party reads it (GET /api/v1/guild/orders/{id}: {"order": {...}}, or the order)."""
    order = doc.get("order") if isinstance(doc, dict) and isinstance(doc.get("order"), dict) else doc
    if not isinstance(order, dict):
        return None, None
    work = {"rail": "guild_work_order", "ref": order.get("id") or order.get("order_id"), "seq": None, "title": order.get("title"),
            "spec": order.get("spec"), "poster_did": order.get("poster_did"), "worker_did": order.get("worker_did")}
    return work, order.get("deliverable")


def _first_for(verdicts: Iterable[Mapping[str, Any]], delivery_digest: Optional[str]) -> Tuple[Any, Optional[str]]:
    """The first verdict recorded for this delivery (the registry counts one per delivery), with its recorded digest."""
    for p in verdicts:
        got = p.get("verdict") if isinstance(p.get("verdict"), dict) else None
        if got is not None and delivery_digest and got.get("delivery_digest") == delivery_digest:
            return got, p.get("verdict_digest")
    return None, None


# ── the command line: the saved files read, everything checked here ──────────────────────────────────────────────────────────────────

def _load(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def main(argv: Optional[List[str]] = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m theprotocol.registry.acceptance",
                                 description="Check an agreed test's agreement, delivery and verdict offline.")
    ap.add_argument("--agreement", required=True, help="the registry's read of the work's test (GET /api/v1/acceptance/{rail}/{ref}), "
                                                       "or the agreement itself")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--order", help="the order as a party reads it (GET /api/v1/guild/orders/{id}): deliverable, work and parties")
    src.add_argument("--delivery", help="the deliverable itself (the binding and the parties are then not checked)")
    ap.add_argument("--verdict", help="the verdict (else the read's verdict for this delivery)")
    ap.add_argument("--key", action="append", default=[], help="the agreed checker's public key: an attestor's "
                                                                "GET /api/v1/agents/{did}/public-key answer, a JWK or a list of JWKs")
    ap.add_argument("--opening", help="a tolerance test's opening, which the poster keeps: its outcome is recomputed here")
    a = ap.parse_args(sys.argv[1:] if argv is None else argv)
    if cryptography_missing():
        print(MISSING)
        return 2
    try:
        agreement, recorded_digest, recorded = agreement_from(_load(a.agreement))
        if a.order:
            order = _load(a.order)
            body = order.get("order") if isinstance(order, dict) and isinstance(order.get("order"), dict) else order
            if isinstance(body, dict) and body.get("deliverable_withheld"):
                print("NOT VALID: the deliverable is withheld from this read of the order (deliverable_withheld): read the order as a "
                      "party (the poster's or the worker's agent)")
                return 1
            work, delivery = work_of_order(order)
        else:
            work, delivery = None, _load(a.delivery)
        keys = [k for path in a.key for k in _keys(_load(path))]
        opening = _load(a.opening) if a.opening else None
    except (OSError, ValueError) as e:
        print(f"NOT VALID: {e}")
        return 1
    except RecursionError:
        print("NOT VALID: a file is nested too deeply to be read")
        return 1
    if agreement is None:
        print("NOT VALID: the read names no agreed test for this work")
        return 1
    dd = _digest(delivery)[0] if isinstance(delivery, dict) and delivery else None
    recorded_verdict, recorded_vd = _first_for(recorded, dd)
    if a.verdict:
        try:
            verdict, _carried = verdict_from(_load(a.verdict))
        except (OSError, ValueError, RecursionError) as e:
            print(f"NOT VALID: {e if not isinstance(e, RecursionError) else 'the verdict is nested too deeply to be read'}")
            return 1
        # whether it is the one the registry recorded is the READ's to say: a digest the file carries about itself proves nothing
        verdict_digest = recorded_vd
    elif recorded_verdict is None:
        print("NOT VALID: the read holds no verdict for this delivery (pass the verdict with --verdict)")
        return 1
    else:
        verdict, verdict_digest = recorded_verdict, recorded_vd
    try:
        report = verify_acceptance(agreement, delivery, verdict, checker_keys=keys, work=work, agreement_digest=recorded_digest,
                                   verdict_digest=verdict_digest, opening=opening)
    except Exception as e:  # noqa: BLE001: verify_acceptance never raises; should it, the line says so, never a traceback
        print(f"NOT VALID: the documents could not be checked ({type(e).__name__})")
        return 1
    print("\n".join(report.lines()))
    if not report.ok:
        return 1
    return 0 if report.passed else 3


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
