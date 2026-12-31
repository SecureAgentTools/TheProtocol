"""V0685 85-B2: a frame of a partner root reaches this TEG on the FX routes, and on nothing else.

Two roots that keep a bilateral treaty exchange one thing between their frames: a currency swap of one hop, paid out of
the receiving frame's FX reserve within the cap TEG_FX_PEERS gives the paying frame. A partner root's frames are not
frames of this network: no licence of this network's root names them, they are no partner TEG of the two-phase routes,
and no admin route but the FX pair is theirs. Each TEG names their trust domains:

    TEG_FX_PARTNERS = "<trust domain>,..."      (each one also in TEG_FX_PEERS, with its cap)

and then:
  - a forwarded certificate of a named domain is refused on every route but the FX routes (core/fx_peers FX_ROUTES: the
    reserve read, the move, and since V0686 86-TX the two routes of a reservation, core/fx_reservations): before any
    route runs (PartnerFence) and again in the one certificate reader (no identity off those routes), whatever TEG_ADMIN_SCOPE_MODE, the licence mode, CROSS_TEG_PARTNER_RULE_MODE or
    PARTNER_TEGS hold;
  - on the FX routes it is a peer whatever TEG_ADMIN_SCOPE_MODE holds: named in TEG_FX_PEERS, out of the reserve only,
    within its cap (core/internal_auth, core/fx_peers);
  - it moves and reads only while TEG_FX_PARTNERS names it and this TEG's live copy of its registry's partner list is
    fresh and names it (active_refusal);
  - a request carrying its certificate never authenticates by the shared admin key;
  - while any partner is named, a forwarded certificate counts only when a CA of its own trust domain, in this TEG's own
    trust bundle (SVID_CERT_DIR/bundle.0.pem), signed it directly (issuer_refusal); V0685 85-B3X: and only when the
    registry's view of the trust bundles by trust domain (core/licence_gate.bundle_view) lists that CA under the
    certificate's own trust domain, so the trust domain a CA counts for is the one SPIRE filed its bundle under. The
    terminators verify the chain against one bundle of every federated root, which says that some federated root signed
    the certificate, not that the root may speak for the trust domain the certificate names. A certificate behind an
    intermediate cannot be bound from the certificate alone and is refused while a partner is named. The TEG's own SPIRE
    entry federates with each partner domain, so its bundle holds that partner's CAs. V0685 85-B3X: the binding is on
    as well while the registry has held a trust domain here before importing a partner root's frame's bundle, and
    whenever this worker's copy of those holds is missing or stale (core/partner_hold; binding_on), so it is on before
    such a bundle reaches the trust bundle. Without the registry's view, a certificate of this frame's own trust domain
    counts under a CA of that trust domain from a source a partner cannot feed (the CA that signed this TEG's own SVID,
    or a CA the view listed under this frame's own trust domain when it last carried one), and a certificate of any other
    trust domain does not count.
Static: the list is an env read on every call, so no copy, store or peer row widens what a partner may do. A trust domain
the registry's verdicts call a partner (its live partner list, a verdict `partner` in the copy this TEG holds, or its
binding list: every trust domain it holds a partner root's frame row for, in any status) is fenced as well even when the
env does not name it, and the binding stays on with it: that only ever refuses more. Only a domain the env names passes the
licence copy's refused list, while the registry's live list holds it active (core/licence_gate.refusal). This TEG's own
trust domain is never a partner (an entry naming it is ignored and logged once). With no partner named or reported,
nothing here changes a request.
"""
from __future__ import annotations

import json
import logging
import os
import time
import urllib.parse
from typing import Dict, Iterable, Optional, Tuple

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.x509.oid import ExtensionOID

from . import fx_peers, partner_hold

logger = logging.getLogger(__name__)

ENV = "TEG_FX_PARTNERS"
_LOGGED: Dict[str, float] = {}
_LOG_WINDOW = 600.0
_BUNDLE: Dict[str, object] = {"key": None, "cas": ()}
_OWN_SVID: Dict[str, object] = {"key": None, "leaf": None}

try:
    from prometheus_client import Counter as _Counter

    TEG_PARTNER_FENCE_REFUSED_TOTAL = _Counter(
        "teg_partner_fence_refused_total",
        "Requests this TEG refused because of its partner list: a partner root's frame off the FX routes (route), "
        "or a certificate no CA of its own trust domain signed directly while a partner is named (issuer)",
        labelnames=["kind"],
    )
except Exception:  # pragma: no cover  (no metrics library: no counter)
    TEG_PARTNER_FENCE_REFUSED_TOTAL = None


def _count(kind: str) -> None:
    if TEG_PARTNER_FENCE_REFUSED_TOTAL is not None:
        try:
            TEG_PARTNER_FENCE_REFUSED_TOTAL.labels(kind=kind).inc()
        except Exception:  # noqa: BLE001  (a metric never decides a request)
            pass


def _log_once(key: str, level: int, message: str) -> None:
    now = time.monotonic()
    if now - _LOGGED.get(key, -1e9) > _LOG_WINDOW:
        _LOGGED[key] = now
        logger.log(level, message)


def _norm(value) -> str:
    return str(value or "").strip().lower().removeprefix("spiffe://").strip("/")


def _own_domains() -> set:
    return {_norm(os.environ.get("SPIRE_TRUST_DOMAIN")),
            fx_peers.domain_of((os.environ.get("TEG_OWN_SPIFFE_ID") or "").strip()) or ""} - {""}


def static_domains() -> frozenset:
    """The trust domains TEG_FX_PARTNERS names, read on every call. This TEG's own trust domain and an entry carrying a
    path name no partner (logged once)."""
    own = _own_domains()
    out = set()
    for item in (os.environ.get(ENV) or "").split(","):
        td = _norm(item)
        if not td:
            continue
        if td in own or "/" in td:
            _log_once(f"entry:{td}", logging.ERROR,
                      f"[TEG-PARTNER] {ENV} entry {item.strip()!r} names no partner: "
                      f"{'it is this TEG own trust domain' if td in own else 'write a trust domain, without a path'}")
            continue
        out.add(td)
    return frozenset(out)


def reported_domains() -> frozenset:
    """The trust domains the registry's verdicts call a partner, in the copy this TEG holds (its live partner list, every
    verdict `partner`, and its binding list of partner rows in any status). Never this TEG's own trust domain. Never
    raises."""
    try:
        from .licence_gate import _STATE
        out = {_norm(td) for td in (_STATE.get("partner") or ())}
        out |= {_norm(td) for td in (_STATE.get("binding") or ())}
        out |= {_norm(td) for td in (_STATE.get("draining") or ())}           # V0685 85-B3
        out |= {_norm(td) for td, verdict in dict(_STATE.get("verdicts") or {}).items()
                if verdict in ("partner", "draining")}
        out |= {_norm(td) for td in partner_hold.held_domains()}             # V0685 85-B3X
    except Exception:  # noqa: BLE001  (the env list still fences)
        return frozenset()
    return frozenset(out - _own_domains() - {""})


def domains() -> frozenset:
    """Every trust domain fenced as a partner root's frame: the env's, and the ones the registry reports."""
    return static_domains() | reported_domains()


def binding_on() -> bool:
    """V0685 85-B3X: does every forwarded certificate have to be bound to a CA of its own trust domain? While a partner
    is named or reported, and while the registry's holds say so (core/partner_hold.binding_held: a trust domain held, or
    this worker's copy of the holds missing or stale). Never raises (an error binds)."""
    try:
        return bool(domains()) or partner_hold.binding_held()
    except Exception:  # noqa: BLE001  fail closed
        return True


def is_partner_domain(trust_domain: Optional[str]) -> bool:
    td = _norm(trust_domain)
    return bool(td) and td in domains()


def is_partner(spiffe_id: Optional[str]) -> bool:
    return is_partner_domain(fx_peers.domain_of(spiffe_id))


def active_refusal(caller: Optional[str]) -> Optional[str]:
    """None only while TEG_FX_PARTNERS names the caller's trust domain (a SPIFFE id or a bare trust domain) and this
    TEG's live copy of its registry's partner list is fresh and names it (core/licence_gate.partner_refusal); else why
    that frame may not move or read here. The one answer for the FX routes and the licence copy's refused list. Never
    raises."""
    try:
        raw = str(caller or "")
        td = fx_peers.domain_of(raw) if raw.startswith("spiffe://") else _norm(raw)
        if not td:
            return "the caller names no trust domain"
        if td not in static_domains():
            return f"{td} is no partner that {ENV} names on this TEG"
        from .licence_gate import partner_refusal
        return partner_refusal(td)
    except Exception as exc:  # noqa: BLE001  fail closed
        return f"the partner list could not be checked ({type(exc).__name__})"


def draining_refusal(caller: Optional[str]) -> Optional[str]:
    """V0685 85-B3: None only while TEG_FX_PARTNERS names the caller's trust domain and this TEG's live copy of its
    registry's lists is fresh and names it as draining (core/licence_gate.draining_list_refusal): such a frame passes the
    licence copy's refused list to have a move it already made answered on the FX move; the FX routes refuse it every new
    move and every read (active_refusal). Never raises."""
    try:
        raw = str(caller or "")
        td = fx_peers.domain_of(raw) if raw.startswith("spiffe://") else _norm(raw)
        if not td:
            return "the caller names no trust domain"
        if td not in static_domains():
            return f"{td} is no partner that {ENV} names on this TEG"
        from .licence_gate import draining_list_refusal
        return draining_list_refusal(td)
    except Exception as exc:  # noqa: BLE001  fail closed
        return f"the draining list could not be checked ({type(exc).__name__})"


def route_refusal(spiffe_id: Optional[str], method: str, path: str) -> Optional[str]:
    """Why a partner root's frame may not call (method, path) here; None when the caller is no partner, or the route is
    one of the FX routes."""
    td = fx_peers.domain_of(spiffe_id)
    if not td or td not in domains() or fx_peers.is_fx_route(method, path):
        return None
    return (f"{td} is a frame of a partner root: on this TEG it may call GET /api/v1/admin/fx/reserve, "
            f"POST /api/v1/admin/fx/move, POST /api/v1/admin/fx/move/outcome and the two reservation routes beside them only")


def spiffe_uris(cert) -> Tuple[str, ...]:
    """The certificate's spiffe:// URI SANs (none when it has no SAN extension)."""
    try:
        san = cert.extensions.get_extension_for_oid(ExtensionOID.SUBJECT_ALTERNATIVE_NAME)
    except x509.ExtensionNotFound:
        return ()
    return tuple(e.value for e in san.value
                 if isinstance(e, x509.UniformResourceIdentifier) and e.value.startswith("spiffe://"))


def bundle_path() -> str:
    return os.path.join(os.getenv("SVID_CERT_DIR", "/certs"), "bundle.0.pem")


def _bundle_cas() -> Optional[Tuple[Tuple[object, str, str], ...]]:
    """(CA certificate, the trust domain it names, its SHA-256 hex) for every CA in this TEG's trust bundle that names
    exactly one trust domain, read again whenever the file changes. None when the file cannot be read."""
    path = bundle_path()
    try:
        st = os.stat(path)
        key = (path, st.st_mtime_ns, st.st_size)
        if _BUNDLE["key"] == key:
            return _BUNDLE["cas"]  # type: ignore[return-value]
        with open(path, "rb") as fh:
            certs = x509.load_pem_x509_certificates(fh.read())
    except Exception as exc:  # noqa: BLE001
        _log_once("bundle", logging.ERROR, f"[TEG-PARTNER] the trust bundle {path} cannot be read "
                                           f"({type(exc).__name__}): while a partner is named no certificate counts")
        return None
    cas = []
    for cert in certs:
        tds = {_norm(u[len("spiffe://"):].split("/", 1)[0]) for u in spiffe_uris(cert)} - {""}
        if len(tds) == 1:
            cas.append((cert, tds.pop(), cert.fingerprint(hashes.SHA256()).hex()))
    _BUNDLE.update(key=key, cas=tuple(cas))
    return _BUNDLE["cas"]  # type: ignore[return-value]


def own_svid_path() -> str:
    return os.path.join(os.getenv("SVID_CERT_DIR", "/certs"), "svid.0.pem")


def _own_svid_leaf():
    """This TEG's own SVID leaf (SVID_CERT_DIR/svid.0.pem), read again whenever the file changes; None when unreadable."""
    path = own_svid_path()
    try:
        st = os.stat(path)
        key = (path, st.st_mtime_ns, st.st_size)
        if _OWN_SVID["key"] == key:
            return _OWN_SVID["leaf"]
        with open(path, "rb") as fh:
            certs = x509.load_pem_x509_certificates(fh.read())
    except Exception:  # noqa: BLE001
        return None
    _OWN_SVID.update(key=key, leaf=(certs[0] if certs else None))
    return _OWN_SVID["leaf"]


def own_ca_fingerprints(cas) -> frozenset:
    """V0685 85-B3X: SHA-256 of this frame's own trust domain's CAs, from sources a partner cannot feed: each CA of this
    TEG's own trust domain in its trust bundle that signed this TEG's own SVID directly, and the CAs the registry's view
    listed under this frame's own trust domain when it last carried one (core/licence_gate.own_cas). Never raises."""
    out = set()
    try:
        from .licence_gate import own_cas
        out |= set(own_cas())
    except Exception:  # noqa: BLE001
        pass
    try:
        own = _own_domains()
        leaf = _own_svid_leaf()
        if leaf is not None:
            for ca, ca_td, fp in cas or ():
                if ca_td not in own:
                    continue
                try:
                    leaf.verify_directly_issued_by(ca)
                except Exception:  # noqa: BLE001  (another of this frame's CAs signed it)
                    continue
                out.add(fp)
    except Exception:  # noqa: BLE001
        pass
    return frozenset(out)


def issuer_refusal(cert) -> Optional[str]:
    """None when the binding is off (binding_on), or when a CA of the certificate's own trust domain in this TEG's trust
    bundle signed it directly and the registry's view lists that CA under that trust domain (V0685 85-B3X); a
    certificate of this frame's own trust domain counts as well under one of own_ca_fingerprints(), so a missing view
    never refuses this frame's own services. Else why the certificate does not count. Never raises."""
    try:
        if not binding_on():
            return None
        tds = {fx_peers.domain_of(u) for u in spiffe_uris(cert)} - {None, ""}
        if len(tds) != 1:
            return "the certificate names no single SPIFFE trust domain"
        td = tds.pop()
        cas = _bundle_cas()
        if cas is None:
            return f"this TEG's trust bundle cannot be read, so no certificate of {td} can be bound to its root"
        from .licence_gate import bundle_view
        view = bundle_view()
        own_bundle = frozenset((view or {}).get(td) or ())
        if td in _own_domains():
            own_bundle |= own_ca_fingerprints(cas)
            if view is None and not own_bundle:
                return (f"this TEG holds no view of its trust bundles by trust domain from its registry, and no CA of "
                        f"{td} that signed its own SVID, so no certificate of {td} can be bound to its root")
        elif view is None:
            return (f"this TEG holds no view of its trust bundles by trust domain from its registry, so no certificate "
                    f"of {td} can be bound to its root")
        filed_elsewhere = False
        for ca, ca_td, fp in cas:
            if ca_td != td:
                continue
            try:
                cert.verify_directly_issued_by(ca)
            except Exception:  # noqa: BLE001  (another CA of this domain may have signed it)
                continue
            if fp in own_bundle:
                return None
            filed_elsewhere = True
        if filed_elsewhere:
            return (f"the CA that signed this certificate names {td} but is not in the trust bundle SPIRE holds for "
                    f"{td}")
        return f"no CA of {td} in this TEG's trust bundle signed this certificate directly"
    except Exception as exc:  # noqa: BLE001  fail closed
        return f"the certificate could not be bound to its root ({type(exc).__name__})"


def note_issuer_refused(spiffe_hint: str, why: str) -> None:
    _count("issuer")
    _log_once(f"issuer:{spiffe_hint}", logging.WARNING, f"[TEG-PARTNER] REFUSED a certificate naming {spiffe_hint}: {why}")


def note_route_refused(why: str, method: str, path: str) -> None:
    _count("route")
    _log_once(f"route:{why}:{method} {path}", logging.WARNING, f"[TEG-PARTNER] REFUSED {method} {path}: {why}")


def _headers_get(headers: Iterable[Tuple[bytes, bytes]], name: bytes) -> Optional[str]:
    for k, v in headers:
        if k.lower() == name:
            return v.decode("latin-1")
    return None


class _ScopeHeaders:
    """The two lookups internal_auth.proxy_vouched makes, over the raw ASGI headers."""

    def __init__(self, raw):
        self._raw = list(raw or [])

    def get(self, name: str, default=None):
        value = _headers_get(self._raw, name.lower().encode("latin-1"))
        return default if value is None else value


def _fence(scope) -> Optional[Tuple[str, str]]:
    """(kind, why) of the refusal this request meets before any route runs, or None. `issuer`: the certificate this frame's terminator vouched for is
    not bound to a CA of the trust domain it names (V0688 87-TC: the same question core/internal_auth's one reader asks, here for every route, so that
    the two routes that read no certificate themselves, /health and /metrics, cannot be reached with a certificate of a partner root's CA that names this
    frame's own trust domain). `route`: a partner root's frame on a route that is not one of the FX routes."""
    if not binding_on():
        return None
    headers = _ScopeHeaders(scope.get("headers"))
    raw = headers.get("x-ssl-client-cert")
    if not raw:
        return None
    from .internal_auth import proxy_vouched
    if not proxy_vouched(headers):
        return None
    try:
        cert = x509.load_pem_x509_certificate(urllib.parse.unquote(raw).encode())
    except Exception:  # noqa: BLE001
        return None
    uris = spiffe_uris(cert)
    unbound = issuer_refusal(cert)
    if unbound:
        note_issuer_refused(uris[0] if uris else "no SPIFFE ID", unbound)
        return "issuer", unbound
    method = scope.get("method") or ("GET" if scope.get("type") == "websocket" else "")
    path = scope.get("path") or ""
    for uri in uris:
        why = route_refusal(uri, method, path)
        if why:
            return "route", why
    return None


def fenced_route(scope) -> Optional[str]:
    """Why this request may not run: a certificate this frame's terminator vouched for is not bound to the root it names, or it names a partner root's
    frame and the route is not one of the FX routes. None otherwise (no certificate, one the terminator did not vouch for, one that cannot be read:
    the certificate reader decides those; and no partner named or reported with no hold on a trust domain)."""
    found = _fence(scope)
    return found[1] if found else None


class PartnerFence:
    """Pure ASGI middleware: a partner root's frame reaches only the FX routes (403 elsewhere, before any route and
    any other check), and a forwarded certificate that is not bound to a CA of the trust domain it names reaches no route at all
    (V0688 87-TC). Without TEG_FX_PARTNERS and without a hold on a trust domain it passes every request through untouched."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        found = _fence(scope)
        if not found:
            await self.app(scope, receive, send)
            return
        kind, why = found
        method = scope.get("method") or "WEBSOCKET"
        if kind == "route":                                  # an issuer refusal was counted and logged where it was found
            note_route_refused(why, method, scope.get("path") or "")
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        body = json.dumps({"detail": f"{why}; nothing was run"}).encode()
        await send({"type": "http.response.start", "status": 403,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})


__all__ = ["ENV", "static_domains", "reported_domains", "domains", "binding_on", "is_partner_domain", "is_partner",
           "active_refusal", "draining_refusal",
           "route_refusal", "spiffe_uris", "bundle_path", "own_ca_fingerprints", "issuer_refusal", "fenced_route",
           "PartnerFence"]
