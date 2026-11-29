"""The one identity a peer that authenticates with its federation licence wears, and how its readers read it back.

V0677 77-XP (order gwo_f5cffb10ec1f3bb98d251a00). A licence key authenticates a peer (core/federation_auth
.get_federation_identity, Mode 3) but carries no SPIFFE id of its own, so this registry gives the peer a synthetic one,
in a namespace no lane but the licence one can present: spiffe://theprotocol.cloud/service/... . That host is RESERVED,
not assumed free: core/mtls_auth.is_trusted_spiffe_id never trusts an id under it (so neither a client certificate nor
the internal lane can wear one, whatever the env list or a peer row says), and the frame invitation rail refuses it as a
trust domain at approve and finalize (routers/frame_invitations._refuse_bad_namespace).

Up to V0676 every licence wore `.../service/registry-<licensee DID>`. An operator's DID (`did:theprotocol:...`) read
fine; a FRAME's DID is its trust domain's URI (`spiffe://<td>`, routers/frame_invitations._issue_frame_license), so a
frame wore one URI nested inside another, `.../service/registry-spiffe://sandbox-r.theprotocol.cloud`, and
services/contract_xframe.resolve_peer_name mapped it to no peer row: that frame's contract mirrors were never addressed
and xframe_peer_unresolved_total counted it (XFramePeerUnresolved on Sandbox Alpha, work room seq 2217).

The rule (the mint, `licence_identity`):
  * a FRAME licence (licensee_type 'frame', the type the frame's network-licence check in _verify_license_key keys on)
    whose licensee DID is exactly `spiffe://<td>`, <td> a trust domain as the frame approve admits one (lower case,
    DNS-shaped, the WHOLE string, not reserved, not the licence namespace's host), wears
    `spiffe://theprotocol.cloud/service/frame-registry/<td>`;
  * every other licence wears what it always wore, byte for byte: `spiffe://theprotocol.cloud/service/registry-<DID>`.
    That includes an operator-typed licence whose DID looks like a frame's, and a frame licence whose DID is not exactly
    canonical (a trailing slash, a newline, upper case): none of them wears the frame spelling, so none binds as a frame.

Why the frame spelling is not under `registry-`: an operator licence's identity is `registry-` followed by its DID, and
the admin route takes any DID, so every spelling under `registry-` is some operator licence's identity too. Nothing
`registry-<DID>` spells starts `frame-registry/`, and the frame spelling is minted from exactly one DID shape, so one
identity names exactly one licence row (operator_did is UNIQUE, byte for byte).

The readers read back ONLY what is minted, exactly: no strip, no case folding, no trailing slash, the trust domain
checked as the mint checks it (`parse_frame_licence_identity`). The nested spelling is read too, because identities
minted before V0677 are still in flight (stored as a card's source, as a contract's home); since V0677 the nested
spelling of a canonical trust domain is minted only for a licence that is NOT a frame's, so it never widens to the frame
spelling (`licence_identity_forms` is one-way), and services/contract_xframe asks the licence row before it binds one.

What the spelling keeps for the code that reads it, so each reader decides as it did: the namespace's host (a reader
that takes the trust domain from the authority still reads theprotocol.cloud, no peer's), the trust domain as the last
path segment and literally in the string, a service name that names a registry (require_peer_registry_identity's class
check), and no `/operator/` (the operator licence bite).
"""
from __future__ import annotations

from typing import FrozenSet, NamedTuple, Optional

from ..identifiers import ISSUER_RE, RESERVED_ISSUERS

LICENCE_NAMESPACE_HOST = "theprotocol.cloud"
LICENCE_NAMESPACE = f"spiffe://{LICENCE_NAMESPACE_HOST}/service/"
OPERATOR_LICENCE_PREFIX = LICENCE_NAMESPACE + "registry-"            # + the licensee DID (every licence up to V0676)
FRAME_LICENCE_PREFIX = LICENCE_NAMESPACE + "frame-registry/"         # + a frame licence's trust domain (since V0677)
NESTED_FRAME_LICENCE_PREFIX = OPERATOR_LICENCE_PREFIX + "spiffe://"  # + a trust domain: the nested spelling (to V0676)
FRAME_LICENSEE_TYPE = "frame"


def is_frame_trust_domain(td) -> bool:
    """A trust domain exactly as a frame approve admits one: the WHOLE string lower case and DNS-shaped
    (identifiers.ISSUER_RE, matched in full: its `$` alone would also pass a trailing newline), not a reserved word,
    and never the licence namespace's host."""
    return (isinstance(td, str) and ISSUER_RE.fullmatch(td) is not None and td not in RESERVED_ISSUERS
            and td != LICENCE_NAMESPACE_HOST)


def frame_licensee_trust_domain(licensee_did, licensee_type) -> Optional[str]:
    """The trust domain a licence row names as a FRAME licence: licensee_type 'frame' and the DID exactly
    `spiffe://<td>` with <td> as is_frame_trust_domain reads it. None for every other row."""
    if licensee_type != FRAME_LICENSEE_TYPE or not isinstance(licensee_did, str):
        return None
    if not licensee_did.startswith("spiffe://"):
        return None
    td = licensee_did[len("spiffe://"):]
    return td if is_frame_trust_domain(td) else None


def licence_identity(licensee_did, licensee_type) -> str:
    """The identity the licence row (its operator_did, its licensee_type) wears."""
    td = frame_licensee_trust_domain(licensee_did, licensee_type)
    if td:
        return FRAME_LICENCE_PREFIX + td
    return OPERATOR_LICENCE_PREFIX + str(licensee_did)


class FrameLicenceIdentity(NamedTuple):
    trust_domain: str
    nested: bool    # True: the spelling minted up to V0676 (registry-spiffe://<td>); False: V0677's (frame-registry/<td>)


def parse_frame_licence_identity(value) -> Optional[FrameLicenceIdentity]:
    """A frame licence's identity, exactly as minted, in either spelling; None for anything else (an operator licence's
    identity, a real SVID of any trust domain, a name, a URL, and any spelling that differs from a minted one by a byte:
    a trailing slash or space, another case, another authority)."""
    if not isinstance(value, str):
        return None
    for prefix, nested in ((FRAME_LICENCE_PREFIX, False), (NESTED_FRAME_LICENCE_PREFIX, True)):
        if value.startswith(prefix):
            td = value[len(prefix):]
            return FrameLicenceIdentity(td, nested) if is_frame_trust_domain(td) else None
    return None


def frame_licence_trust_domain(value) -> Optional[str]:
    """The trust domain a frame licence's identity names, in either spelling, exactly as minted; else None."""
    parsed = parse_frame_licence_identity(value)
    return parsed.trust_domain if parsed else None


def licence_identity_forms(value) -> FrozenSet[str]:
    """Every spelling the licence that wears `value` today has worn. From a frame licence's identity (V0677's spelling,
    exactly), that and the nested spelling it wore up to V0676: both name the one licence row whose DID is exactly
    spiffe://<td>. From anything else, `value` alone. One-way on purpose: since V0677 the nested spelling is minted
    only for a licence that is not a frame's (an operator-typed licence whose DID is spiffe://<td>), so it never
    widens to the frame's spelling."""
    if not isinstance(value, str) or not value:
        return frozenset()
    parsed = parse_frame_licence_identity(value)
    if parsed and not parsed.nested:
        return frozenset({value, NESTED_FRAME_LICENCE_PREFIX + parsed.trust_domain})
    return frozenset({value})


def in_licence_namespace(value) -> bool:
    """Is `value` an id under the licence namespace's host (any case, any path)? Only the licence lane may wear one, so
    the readers that REFUSE it (the trust set, the trust-domain readers) read it loosely on purpose."""
    v = str(value or "").strip()
    if not v.lower().startswith("spiffe://"):
        return False
    return v[len("spiffe://"):].split("/", 1)[0].strip().rstrip(".").lower() == LICENCE_NAMESPACE_HOST
