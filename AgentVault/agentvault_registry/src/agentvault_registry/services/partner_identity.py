"""V0691 91-PA: a partner network's identity, read again after a long absence.

Two networks trust each other because each holds a copy of the other's identity authorities, and their identity servers
renew that copy over a connection that needs the copy. This module reads what a person compares before a copy is put in
place again: the check code of an identity document, what the partner's address answers now, and whether the copy we hold
still opens that connection.

The address is the one our own identity server renews from, never one from a call. The certificate at the address is not
checked for the plain read, as at the pairing: the code is what proves the identity.
"""
from __future__ import annotations

import base64
import binascii
import datetime as _dt
import hashlib
import ipaddress
import json
import logging
import ssl
from typing import Any, List, NamedTuple, Optional, Tuple
from urllib.parse import urlsplit

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import serialization

from . import frame_trust_manager as _ftm

logger = logging.getLogger(__name__)

# the members RFC 7638 names for a key's thumbprint, by key type
_JWK_MEMBERS = {"EC": ("crv", "kty", "x", "y"), "RSA": ("e", "kty", "n"), "OKP": ("crv", "kty", "x")}
MAX_DOCUMENT = 256 * 1024
READ_TIMEOUT_SECONDS = 10.0


class TrustDocumentError(ValueError):
    """An identity document that cannot be read as one: it has no code, never an empty one."""


class Authority(NamedTuple):
    kind: str                           # "x509" or "jwt"
    thumbprint: str                     # sha-256, hex
    entry: dict                         # the document's own entry: what an install takes, and nothing else
    der: Optional[bytes] = None         # x509: the certificate
    ends: Optional[_dt.datetime] = None  # x509: its end


def authorities(document: str) -> List[Authority]:
    """Every authority of a SPIFFE bundle document. Entries of another use are no authority and are left out; what an
    install takes is built from the entries returned here, so nothing outside the check code is ever put in place."""
    if not document or len(document) > MAX_DOCUMENT:
        raise TrustDocumentError("no document, or one far too large")
    try:
        keys = json.loads(document)["keys"]
        assert isinstance(keys, list)
    except (ValueError, KeyError, TypeError, AssertionError) as exc:
        raise TrustDocumentError("not a bundle document") from exc
    out: List[Authority] = []
    for entry in keys:
        if not isinstance(entry, dict):
            raise TrustDocumentError("an entry that is no object")
        use = entry.get("use")
        try:
            if use == "x509-svid":
                chain = entry["x5c"]
                if not isinstance(chain, list) or len(chain) != 1:
                    raise TrustDocumentError("an x509 authority carries exactly one certificate")
                der = base64.b64decode(chain[0], validate=True)
                cert = x509.load_der_x509_certificate(der)
                ends = getattr(cert, "not_valid_after_utc", None) or cert.not_valid_after.replace(tzinfo=_dt.timezone.utc)
                out.append(Authority("x509", hashlib.sha256(der).hexdigest(), entry, der, ends))
            elif use == "jwt-svid":
                members = _JWK_MEMBERS[entry["kty"]]
                named = {m: entry[m] for m in members}
                if not all(isinstance(v, str) and v for v in named.values()):
                    raise TrustDocumentError("a key with an empty member")
                canonical = json.dumps(named, separators=(",", ":"), sort_keys=True)
                out.append(Authority("jwt", hashlib.sha256(canonical.encode()).hexdigest(), entry))
        except TrustDocumentError:
            raise
        except (KeyError, TypeError, ValueError, binascii.Error) as exc:
            raise TrustDocumentError(f"an authority that cannot be read ({type(exc).__name__})") from exc
    if not any(a.kind == "x509" for a in out):
        raise TrustDocumentError("no x509 authority")
    return out


def trust_check_code(document: str) -> str:
    """The code two people compare: sha-256 over the sorted thumbprints of every authority, each with its kind in front,
    as 16 groups of four. Over the keys and not over the document: its running number and renewal hint change without a
    new key."""
    lines = sorted({f"{a.kind}:{a.thumbprint}" for a in authorities(document)})
    digest = hashlib.sha256("\n".join(lines).encode()).hexdigest().upper()
    return " ".join(digest[i:i + 4] for i in range(0, len(digest), 4))


def same_certificates(pem: str, document: str) -> bool:
    """Whether the PEM certificates are exactly the x509 authorities of the document: two readings of one identity, not
    one from before a change and one from after it."""
    try:
        certificates = x509.load_pem_x509_certificates(pem.encode())
    except ValueError as exc:
        raise TrustDocumentError("no certificates") from exc
    return ({c.public_bytes(serialization.Encoding.DER) for c in certificates}
            == {a.der for a in authorities(document) if a.kind == "x509"})


def same_code(typed: str, code: str) -> bool:
    """A typed code against a computed one, whole: spaces and case do not count, a part of a code never does."""
    plain = lambda s: "".join((s or "").split()).lower()  # noqa: E731
    return len(plain(code)) == 64 and plain(typed) == plain(code)


def ends_at(document: str) -> _dt.datetime:
    """When the last x509 authority of a document ends: the copy opens no connection after that."""
    return max(a.ends for a in authorities(document) if a.kind == "x509")


def never_seen(held: Optional[str], answered: str) -> bool:
    """The address answers no authority that we hold, however young our copy is: a partner restored from nothing looks
    like this, and so does somebody else at its address."""
    if not held:
        return False
    return not ({(a.kind, a.thumbprint) for a in authorities(held)} & {(a.kind, a.thumbprint) for a in authorities(answered)})


def administrators_address(url: str) -> bool:
    """A host without a dot (an inner name of this server) or a private address written out. Only an administrator or the
    setup script can have put such an address into the identity server: an outside invitation with one is refused when it
    arrives. Every other address is dialled as an outside one, public only."""
    host = (urlsplit(url).hostname or "").strip()
    if not host:
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return "." not in host
    return address.is_private and not address.is_link_local


async def renewal_address(mgr: Any, trust_domain: str) -> Tuple[Optional[str], str]:
    """(the address our identity server renews this partner's identity from, "") or (None, why)."""
    rc, out, err = await mgr._spire([_ftm.SPIRE_BIN_PATH, "federation", "list"])
    if rc != 0:
        return None, f"federation list failed: {(err or out).strip()[:200]}"
    url = (_ftm.parse_federation_list(out).get(_ftm._normalize_trust_domain(trust_domain)) or {}).get("url") or ""
    return (url, "") if url.startswith("https://") else (None, "no entry for this partner")


async def held_copy(mgr: Any, trust_domain: str) -> Optional[str]:
    """The copy of the partner's identity our identity server holds, or None."""
    td = _ftm._normalize_trust_domain(trust_domain)
    rc, out, _err = await mgr._spire([_ftm.SPIRE_BIN_PATH, "bundle", "list", "-id", f"spiffe://{td}", "-format", "spiffe"])
    if rc != 0 or not (out or "").strip():
        return None
    try:
        authorities(out)
    except TrustDocumentError:
        return None
    return out


async def read_partner(url: str, *, timeout: float = READ_TIMEOUT_SECONDS) -> Tuple[Optional[str], str]:
    """(what the partner's address answers now, "") or (None, why). The reason is for the log, never for a person."""
    try:
        async with _ftm._bundle_client(timeout) as client:
            r, refusal = await _ftm._dial_checked(client, "GET", url, administrators_address(url),
                                                  headers={"Accept": "application/json"})
            if refusal:
                return None, refusal
            if not 200 <= r.status_code < 300:
                return None, f"HTTP {r.status_code}"
            authorities(r.text)
            return r.text, ""
    except (httpx.HTTPError, TrustDocumentError, OSError) as exc:
        return None, f"{type(exc).__name__}: {exc}"


def _only(held: str) -> ssl.SSLContext:
    """A TLS client that accepts the held authorities and nothing else; the name is checked by the SPIFFE ID, not by host."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_REQUIRED
    context.load_verify_locations(cadata=b"".join(a.der for a in authorities(held) if a.kind == "x509"))
    return context


async def renews_itself(url: str, held: str, trust_domain: str, *, timeout: float = READ_TIMEOUT_SECONDS) -> bool:
    """The check our identity server makes at every renewal, made once more: the address is dialled with the copy we hold
    as the only authority it accepts, and its certificate has to name the partner's identity server. An age says neither:
    a copy still valid by its dates may already open nothing."""
    want = f"spiffe://{_ftm._normalize_trust_domain(trust_domain)}/spire/server"
    try:
        context = _only(held)
        async with _ftm.peer_reader.client("frame_trust_bundle", cls="D1", mode="operator", timeout=timeout,
                                           verify=context) as client:
            r, refusal = await _ftm._dial_checked(client, "GET", url, administrators_address(url))
            if refusal:
                return False
            tls = r.extensions["network_stream"].get_extra_info("ssl_object")
            names = tls.getpeercert().get("subjectAltName") or ()
            return ("URI", want) in names
    except (httpx.HTTPError, ssl.SSLError, TrustDocumentError, OSError, KeyError, AttributeError) as exc:
        logger.info("partner identity: the held copy does not open %s: %s: %s", url, type(exc).__name__, exc)
        return False


# -- the first act: look (changes nothing) -----------------------------------------------------------------------------
NO_ANSWER = "The partner's address did not answer with an identity. Is the other network running?"
NOT_RENEWED = "This registry does not renew this partner's identity. Pair the two networks again."
HEALTHY = "This connection renews itself. There is nothing to do."
ENDED = "The partner's address answers an identity that has ended."
MISMATCH = "This is not the code the partner's address answers now. Ask for it again and compare again."
NOT_TAKEN = "The identity server did not take the new copy. Look at the partner again before you try again."
NOT_HELD = "The new copy was put in, but the identity server holds none now. Look at the partner again."
ALREADY_RIGHT = "This copy is already the right one. The other side has to read our identity again."
NO_COPY = "This registry holds no copy of this identity."
OPERATOR = "An operator has no identity of its own to compare: its parent's network does this."
NOT_THE_NETWORKS_ROW = "This row is not the network's own: do this on the network's own row."


# a short word beside each of these sentences, so that the page can say it in the reader's language
REASONS = {NO_ANSWER: "no_answer", NOT_RENEWED: "not_renewed", HEALTHY: "healthy", ENDED: "ended", MISMATCH: "mismatch",
           NOT_TAKEN: "not_taken", NOT_HELD: "not_held", ALREADY_RIGHT: "already_right", OPERATOR: "operator",
           NOT_THE_NETWORKS_ROW: "not_the_networks_row"}


class Refused(Exception):
    """An act that does not happen: `status` and the sentence a person reads; `extra` goes beside it."""

    def __init__(self, status: int, sentence: str, **extra):
        super().__init__(sentence)
        if sentence in REASONS:
            extra = {**extra, "reason": REASONS[sentence]}
        self.status, self.sentence, self.extra = status, sentence, extra


async def never_back_in(db: Any, peer: Any, local_trust_domain: str) -> Optional[str]:
    """Why nothing at all is read about this partner, or None. These acts never bring anybody back in."""
    from sqlalchemy import select

    from .. import models
    from . import federation_licence as fl
    from .federation_license_gate import QUARANTINE_STATES, licence_withdrawn, network_of, quarantined_network

    if (peer.status or "").upper() != "ACTIVE":
        return "This partner is not active."
    td = _ftm._normalize_trust_domain(peer.trust_domain or "")
    if not td:
        return "This partner has no identity of its own to read."
    if td == _ftm._normalize_trust_domain(local_trust_domain):
        return "This is this registry's own network."
    # one place per network: only a row that stands for it
    if not await network_of(db, peer):
        return NOT_THE_NETWORKS_ROW
    # this row's state, and the state of any other row of the same network
    state = (await db.execute(select(models.FederatedRegistryCompliance.federation_status).where(
        models.FederatedRegistryCompliance.peer_registry_id == peer.id))).scalar_one_or_none()
    if (state or "").lower() in QUARANTINE_STATES or await quarantined_network(db, td):
        return "This partner is in quarantine."
    withdrawn = await licence_withdrawn(db, peer)
    if withdrawn:
        return f"This partner's licence is {withdrawn.lower()}."
    root = fl.normalize_trust_domain(peer.partner_root or "")
    if root or (peer.peer_type or "").lower() == fl.PARTNER:
        row = (await fl.newest_opt_ins(db)).get(root)
        if fl.treaty_state_of(row) not in (fl.TREATY_ACTIVE, fl.TREATY_DRAINING):
            return "The treaty with this partner has ended."
    return None


def _shown(document: str) -> dict:
    return {"code": trust_check_code(document), "ends_at": ends_at(document).isoformat()}


class _Seen(NamedTuple):
    """What both acts read once everything that may refuse has not: nothing was changed to get it."""
    ours: str                           # our own code
    url: str                            # the address our identity server renews from
    answered: str                       # what that address answers now
    held: Optional[str]                 # the copy we hold
    read_at: _dt.datetime


async def _read_both(db: Any, peer: Any, mgr: Any) -> _Seen:
    from ..background_tasks.compliance_poller import is_operator

    if is_operator():
        raise Refused(409, OPERATOR)
    why = await never_back_in(db, peer, mgr.local_trust_domain)
    if why:
        raise Refused(409, why)
    own, why = await mgr.read_own_bundle("spiffe")
    if own is None:
        logger.warning("partner identity: our own identity is unreadable: %s", why)
        raise Refused(503, "This registry cannot read its own identity right now.")
    ours = trust_check_code(own)
    url, why = await renewal_address(mgr, peer.trust_domain)
    if url is None:
        logger.info("partner identity: %s: %s", peer.trust_domain, why)
        raise Refused(409, NOT_RENEWED, our_code=ours)
    answered, why = await read_partner(url)
    if answered is None:
        logger.info("partner identity: %s at %s did not answer: %s", peer.trust_domain, url, why)
        raise Refused(502, NO_ANSWER, our_code=ours)
    now = _dt.datetime.now(_dt.timezone.utc)
    if ends_at(answered) <= now:
        raise Refused(409, ENDED, our_code=ours)
    held = await held_copy(mgr, peer.trust_domain)
    # the other side may need our code even when our own copy of theirs still works
    if held and await renews_itself(url, held, peer.trust_domain):
        raise Refused(409, HEALTHY, our_code=ours)
    return _Seen(ours, url, answered, held, now)


async def look(db: Any, peer: Any, mgr: Any) -> dict:
    """What a person compares: the copy we hold, what the partner's address answers now, and our own code."""
    seen = await _read_both(db, peer, mgr)
    same = bool(seen.held) and trust_check_code(seen.held) == trust_check_code(seen.answered)
    return {
        "peer_id": peer.id,
        "trust_domain": _ftm._normalize_trust_domain(peer.trust_domain),
        "held": _shown(seen.held) if seen.held else None,
        "partner": {**_shown(seen.answered), "read_at": seen.read_at.isoformat()},
        "ours": {"code": seen.ours},
        "same": same,
        "never_seen": never_seen(seen.held, seen.answered),
        # what there is to say when there is nothing to put in place here, or nothing held to compare with
        "note": ALREADY_RIGHT if same else NO_COPY if seen.held is None else None,
    }


# -- the second act: use (the one that changes something) --------------------------------------------------------------
async def use(db: Any, peer: Any, mgr: Any, typed: str, *, actor_id: int) -> dict:
    """Put the partner's current identity in place, after a person has entered the whole code the other side gave. The
    address is read again and that reading is what is compared and what is put in: only the authorities the code covers."""
    seen = await _read_both(db, peer, mgr)
    code = trust_check_code(seen.answered)
    if not same_code(typed, code):
        raise Refused(409, MISMATCH, our_code=seen.ours)
    if seen.held and trust_check_code(seen.held) == code:
        raise Refused(409, ALREADY_RIGHT, our_code=seen.ours)
    # read the row before anything commits
    td, peer_id, name = _ftm._normalize_trust_domain(peer.trust_domain), peer.id, peer.name
    before = trust_check_code(seen.held) if seen.held else None
    copy = json.dumps({"keys": [a.entry for a in authorities(seen.answered)]})
    result = await mgr.add_peer_bundle(td, copy, "spiffe")
    if not result.ok:
        logger.warning("partner identity: %s: the copy was not taken: %s", td, result.message)
        raise Refused(502, NOT_TAKEN, our_code=seen.ours)
    # said in the log before anything else: if the record fails, the copy is in place and this line still says so
    logger.warning("partner identity: %s (%s): a new copy was taken; check code before: %s; now: %s", name, td, before or "none", code)
    await _record(db, actor_id=actor_id, peer_id=peer_id, name=name, trust_domain=td, before=before, after=code)
    renews, detail = await mgr.ensure_federation_relationship(td, seen.url)
    if not renews:
        logger.warning("partner identity: %s: the renewal is not set up: %s", td, detail)
    held = await held_copy(mgr, td)
    if held is None:
        raise Refused(502, NOT_HELD, our_code=seen.ours)
    return {
        "peer_id": peer_id,
        "trust_domain": td,
        # what the identity server holds now, not what was sent to it
        "held": _shown(held),
        "as_compared": trust_check_code(held) == code,
        "renewal_set_up": bool(renews),
        "ours": {"code": seen.ours},
    }


async def _record(db: Any, *, actor_id: int, peer_id: int, name: str, trust_domain: str, before: Optional[str], after: str) -> None:
    """The administrators' record with the old and the new code, and a notice to the other administrators."""
    from ..background_tasks import push_notify
    from .admin_audit import log_admin_action

    await log_admin_action(db, action="peer_registry.identity.replaced", actor_id=str(actor_id), target_type="peer_registry",
                           target_id=str(peer_id), severity="warning",
                           details={"peer": name, "trust_domain": trust_domain, "code_before": before, "code_now": after})
    await db.commit()
    try:
        others = sorted(set(await push_notify.resolve_audience_developer_ids("admin")) - {actor_id})
        if others:
            await push_notify.notify(
                "federation.identity_replaced", others, title="A partner network's identity was put in place",
                message=(f"{str(name)[:120]} ({trust_domain[:120]}): an administrator compared the check code and put the "
                         f"partner's current identity in place. New code: {after}."),
                tags="key", click="/ui#/federation")
    except Exception as exc:  # noqa: BLE001 - the act has happened; a notice that could not be sent is said in the log
        logger.error("partner identity: the notice was not sent (%s)", type(exc).__name__)
