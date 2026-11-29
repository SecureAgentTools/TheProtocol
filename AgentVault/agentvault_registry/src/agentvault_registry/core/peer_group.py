"""§RESIDUES C1 (2026-09-13) — a peer FRAME is grouped as a frame, never as an operator.

Measured on the flagship's public status page after V0356: "ASIA" sat under the `operator` heading on EU's
page (and "EU" under ASIA's), because stack-health stamped every discovered peer `"group": "operator"`.
One rule, shared by stack-health and the status page: the peer row's `peer_type` decides.
"""
from __future__ import annotations

from typing import Any, Dict, Optional


def peer_group(item: Optional[Dict[str, Any]]) -> str:
    """`frame` for a peer frame (peer_type == "frame"), `operator` for everything else (operators, discovered)."""
    t = str(((item or {}).get("peer_type") or (item or {}).get("type") or "")).strip().lower()
    return "frame" if t == "frame" else "operator"


PEER_GROUPS = ("operator", "frame")


def is_peer_group(group: Optional[str]) -> bool:
    """A peer's tile (an operator's or a frame's) as opposed to this frame's own spine."""
    return str(group or "").strip().lower() in PEER_GROUPS


def tier_for_group(group: Optional[str]) -> str:
    """stack-health's tier: a peer of either kind is `federation`; everything else is the frame's own `spine`.
    (V0357 grouped a peer frame as `frame` and the tier rule still asked `== "operator"`, so the peer frame
    moved INTO the spine and the roll's spine gate read 4 of 3: the group and the tier are one rule now.)"""
    return "federation" if is_peer_group(group) else "spine"


# ---------------------------------------------------------------------------------------------------------------
# E11 (2026-09-13): three more halves of the same rule, measured on the flagship after the
# V0359 roll. The trusted-registries rail carried an UNTYPED twin per frame ("ASIA" beside the peer row "asia", "eu"
# beside "EU": the fan-out's card-name ghost, kept forever by a cache that never regresses), stack-health named the
# twin first and so grouped the peer FRAME `operator`; and a peer frame's TEG and Event Store tiles read `sandbox`
# because the 2026-09-07 standup wrote `"group": "sandbox"` into FRESH_NETWORK_JSON and the page honoured the label
# over the entry's `"role": "frame"`. One identity per registry, the role over the label, a known group over a label.
# ---------------------------------------------------------------------------------------------------------------
from urllib.parse import urlparse as _urlparse

FRAME_ROW_GROUP = "frame"
OPERATOR_ROW_GROUP = "operator"
_GROUP_RANK = {"core": 0, "frame": 1, "operator": 1}


def identity_key(item: Optional[Dict[str, Any]]) -> str:
    """What makes two trusted-registry entries the SAME registry: the public HOST (the port dropped: the ghost carried
    the bare card URL, the peer row the :8443 federation address), else the trust domain, else the lowercased name.
    ⚠ Not the trust domain first: an OPERATOR carries its PARENT's trust domain (amsterdam: eu.theprotocol.cloud), and
    a domain-first key folded every operator into its frame (the test wrote the hazard down and then caught it)."""
    it = item or {}
    for k in ("public_url", "url"):
        u = str(it.get(k) or "").strip().lower()
        if u:
            host = _urlparse(u if "://" in u else "http://" + u).hostname or u
            return "host:" + host
    td = str(it.get("trust_domain") or "").strip().lower()
    if td:
        return "td:" + td
    return "name:" + str(it.get("name") or "").strip().lower()


def _typed(item: Dict[str, Any]) -> bool:
    return bool(str(item.get("peer_type") or item.get("type") or "").strip())


def collapse_twins(regs: list) -> list:
    """One entry per registry identity: an untyped twin of a typed entry is dropped, and of several typed entries the
    first is kept. Entries that are alone under their identity pass through whatever they carry (an untyped lone
    entry is still an entry: the rule removes twins, never peers). Order is preserved."""
    groups: Dict[str, list] = {}
    for it in regs or []:
        if isinstance(it, dict):
            groups.setdefault(identity_key(it), []).append(it)
    out: list = []
    for it in regs or []:
        if not isinstance(it, dict):
            continue
        sibs = groups[identity_key(it)]
        typed = [s for s in sibs if _typed(s)]
        keep = typed[0] if typed else sibs[0]
        if it is keep:
            out.append(it)
    return out


def fresh_entry_groups(entry: Optional[Dict[str, Any]]) -> tuple:
    """(the group of a FRESH_NETWORK_JSON entry's own rows, the group of its operators' rows). The entry's ROLE
    decides for a frame (its own rows `frame`, its operators `operator`) whatever tier label the standup wrote; an
    entry that declares no role keeps a declared group for both (a control the tests hold), and no declaration at
    all is a frame."""
    e = entry or {}
    role = str(e.get("role") or "").strip().lower()
    declared = str(e.get("group") or "").strip().lower()
    if role == "frame":
        return FRAME_ROW_GROUP, OPERATOR_ROW_GROUP
    if declared:
        return declared, declared
    return FRAME_ROW_GROUP, OPERATOR_ROW_GROUP


def group_rank(group: Optional[str]) -> int:
    """For a dedupe between two rows of one job: a known group (core, frame, operator) beats a label (sandbox, peer,
    none). Lower is better."""
    return _GROUP_RANK.get(str(group or "").strip().lower(), 2)


# ---------------------------------------------------------------------------------------------------------------
# §FRAMETWIN (2026-09-29): which of two peer-FRAME rows of one trust domain survives is decided, never drawn. The
# topology reconcile in main.py (`_run_topology_bfs`, pass 2) keeps the FIRST ACTIVE frame row it meets per trust
# domain and parks the rest as `duplicate_frame`; it met them in unordered SELECT order. Measured: on all six production
# nodes a frame's 443 card-name twin sat beside the row the invitation or provisioner wrote, and the 2026-09-07 reconcile
# kept the right row on four and the 443 twin on shenzhen and hochiminh (EU's card feed answers 401 there), so their EU
# corridor carried nothing for three weeks until the rows were swapped by hand (2026-09-28). A parked row stays parked
# (the revival prober leaves a reasoned row alone), so an order that chose wrong once chose for good.
# ---------------------------------------------------------------------------------------------------------------
from urllib.parse import urlparse as _urlparse_ft


def _dial_address(url: Any) -> str:
    """scheme://host[:port]/path, lowercased scheme and host, the default port dropped, no trailing slash."""
    u = str(url or "").strip()
    if not u:
        return ""
    try:
        p = _urlparse_ft(u if "://" in u else "https://" + u)
        scheme, host, port = (p.scheme or "https").lower(), (p.hostname or "").lower(), p.port
    except ValueError:
        return u.rstrip("/").lower()
    if port and not ((scheme == "https" and port == 443) or (scheme == "http" and port == 80)):
        host = f"{host}:{port}"
    return f"{scheme}://{host}{(p.path or '').rstrip('/')}"


def frame_row_keep_rank(row: Any) -> tuple:
    """Sort key for peer rows; of several frame rows of one trust domain, the reconcile keeps the one that sorts first:
      1. the row that dials the address the frame's own signed card declares (`identity.federation_base_url`),
      2. then a row that has synced, the most recent sync first,
      3. then the oldest row (the one somebody wrote before a discovery path added its twin).
    Reads attributes only (an ORM row or anything shaped like one) and never raises on a missing or junk card."""
    card = getattr(row, "cached_registry_card", None)
    ident = card.get("identity") if isinstance(card, dict) else None
    lane = _dial_address(ident.get("federation_base_url")) if isinstance(ident, dict) else ""
    on_lane = bool(lane) and _dial_address(getattr(row, "base_url", None)) == lane
    synced = getattr(row, "last_synced_at", None)
    try:
        synced_ts = float(synced.timestamp()) if synced is not None else None
    except (AttributeError, TypeError, ValueError, OverflowError):
        synced_ts = None
    try:
        row_id = int(getattr(row, "id", None) or 0)
    except (TypeError, ValueError):
        row_id = 0
    return (0 if on_lane else 1, 0 if synced_ts is not None else 1, -(synced_ts or 0.0), row_id)


def reconcile_frame_rows(rc_rows, *, local_td: str, local_is_mainframe: bool) -> int:
    """The sovereign-mesh reconcile's passes 1 to 3 over the peer rows `rc_rows` (moved from main.py's `_run_topology_bfs`, V0674
    74-H2, so the passes run on real rows in a test): (1) the frame rows whose card claims sovereign-mainframe get their hop, (2) the
    self-echo and duplicate dedup (one frame row per trust domain, kept by frame_row_keep_rank), (3) the chain backfill of NULL-parent
    operators under their frame. Mutates the rows in place and returns how many changes it made; the caller commits.

    V0674 74-H2: it never RAISES a row. Until V0674 pass 1 retyped every ACTIVE row whose card claimed sovereign-mainframe to `frame`, so
    a registry's own card (relayed by the fan-out to every peer of whoever held it) put its trust domain into the live trust set. A row
    that is not a frame keeps its type whatever its card says; only lowering happens here."""
    import logging as _logging
    logger = _logging.getLogger("agentvault_registry.main")
    _frame_row_keep_rank = frame_row_keep_rank
    _local_td, _local_is_mainframe = local_td, local_is_mainframe

    def _row_is_mainframe(r) -> bool:
        rc = r.cached_registry_card if isinstance(r.cached_registry_card, dict) else None
        return bool(rc and (((rc.get("identity") or {}).get("tier")) == "sovereign-mainframe"))

    _rc_changed = 0
    frame_by_td: dict = {}
    seen_frame_td: set = set()
    # Pass 1+2: frame reclassify, self-echo + duplicate dedup.
    # §FRAMETWIN (2026-09-29): the dedup keeps the FIRST frame row it meets per trust domain, so the
    # iteration order decides which twin survives. It was the unordered SELECT's order, and on 09-07
    # the 443 twin won on shenzhen and hochiminh. The keep rule lives in core/peer_group.py.
    for r in sorted(rc_rows, key=_frame_row_keep_rank):
        if (r.status or "").upper() != "ACTIVE":
            continue
        td = (r.trust_domain or "").strip().lower()
        if not _row_is_mainframe(r):
            continue
        # self-echo dedup is MAINFRAME-only: a mainframe can mis-ingest its
        # OWN sovereign identity as a peer (drop it). A cloud-op SHARES its
        # parent frame's trust_domain, so a same-td sovereign-mainframe row is
        # its LEGITIMATE parent — required for WS-C cross-TEG currency
        # resolution. §pass78.2: the un-gated check deactivated cloud-op
        # parent-frame rows → the FX guard then 409'd every cross-TEG transfer
        # to that frame (prod incident 2026-06-04). Gate on is_mainframe so a
        # cloud-op falls through → reclassify to frame + keep ACTIVE.
        if td and td == _local_td:
            if _local_is_mainframe:
                r.status = "INACTIVE"; _rc_changed += 1
                r.deactivated_reason = "self_echo"  # guard-set (RCA 2026-07-10)
                import datetime as _dt_rc; r.deactivated_at = _dt_rc.datetime.now(_dt_rc.timezone.utc)
                continue
            # cloud-op: legit parent frame — fall through to reclassify + keep.
        if not td:
            continue
        if r.peer_type != "frame":
            # V0674 74-H2: a card never makes a frame. The live trust set takes every ACTIVE frame row's trust domain
            # (core/mtls_auth.domains_from_peer_rows), and this row's card is the peer's own word, relayed by whoever holds it
            # (the registry-card fan-out). Retyping to frame is the federation rail's act (the invitation approval, the
            # provisioners, an admin); here a card may only lower a row (the self-echo above, the duplicate below).
            logger.warning("[topology] peer row #%s %r (%s, trust domain %s) carries a card claiming sovereign-mainframe: a card does "
                           "not make a frame, the row stays %s", r.id, r.name, r.peer_type, td, r.peer_type)
            continue
        if r.hop_distance is None:
            r.hop_distance = 1; _rc_changed += 1
        if td in seen_frame_td:
            # duplicate frame (name variant of the same trust_domain)
            r.status = "INACTIVE"; _rc_changed += 1
            r.deactivated_reason = "duplicate_frame"  # guard-set (RCA 2026-07-10)
            import datetime as _dt_rc; r.deactivated_at = _dt_rc.datetime.now(_dt_rc.timezone.utc)
            _kept_fr = frame_by_td.get(td)
            logger.warning(
                "[topology] duplicate frame row #%s %r (%s) parked as duplicate_frame; kept #%s %r (%s) "
                "for trust domain %s", r.id, r.name, r.base_url, getattr(_kept_fr, "id", None),
                getattr(_kept_fr, "name", None), getattr(_kept_fr, "base_url", None), td)
            continue
        seen_frame_td.add(td)
        frame_by_td[td] = r
    # Pass 3: chain NULL-parent cross-frame operators under their frame.
    for r in rc_rows:
        if (r.status or "").upper() != "ACTIVE":
            continue
        if r.peer_type == "frame" or r.parent_registry_id is not None:
            continue
        td = (r.trust_domain or "").strip().lower()
        if not td or td == _local_td:
            continue
        fr = frame_by_td.get(td)
        if fr is not None and fr.id != r.id:
            r.parent_registry_id = fr.id
            if r.hop_distance is None:
                r.hop_distance = (fr.hop_distance or 1) + 1
            _rc_changed += 1
    return _rc_changed
