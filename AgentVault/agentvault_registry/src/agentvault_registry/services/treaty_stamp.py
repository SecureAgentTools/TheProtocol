"""V0686 86-AG: the stamp of an act this frame HOSTS for a party homed on a frame of a partner root.

Every receipt of a cross-root act carries {home_root, host_root, treaty, governing_policy} (design rule C3). The FX swap's stamp
(routers/teg_integration._cross_root_stamp) is oriented for a credit INTO the partner frame: its host is the partner. An act this
frame hosts (an audit grant on this frame's own records, a Guild order, a contract, an A2A payment) names the other orientation:

    host_root          this network's root: the root of the frame that hosts the act, whose policy governs it
    home_root          the root of the party's home frame: the partner root
    treaty             the hash of this network's partner certificate for that root (the way the licence verdict names the treaty)
    governing_policy   "host_frame"

for_partner_frame verifies what it names before it names it, as the swap's stamp does: this registry's root certificate, this network's
partner certificate for the root (signature, validity, state `active`), and this frame's own opt-in to the root (not draining, not withdrawn).
It raises StampRefusal, with the reason, when any of it cannot be named: the act then does not start (the caller answers 403; nothing was
written).
"""
from __future__ import annotations

import time
from typing import Any, Dict

GOVERNING_POLICY = "host_frame"


class StampRefusal(Exception):
    """The treaty an act would run under cannot be named here; `reason` says why."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


async def partner_root_of(db: Any, peer: Any) -> str:
    """The partner root a peer row belongs to, by the row or by the card it carries, when this network's list names it; '' otherwise."""
    from . import federation_licence as fl
    roots = await fl.partner_root_domains(db)
    home = fl.normalize_trust_domain(getattr(peer, "partner_root", None) or "") or fl.partner_root_of_card(
        getattr(peer, "cached_registry_card", None), roots)
    home = fl.normalize_trust_domain(home or "")
    return home if home in {fl.normalize_trust_domain(r) for r in (roots or ())} else ""


async def for_partner_frame(db: Any, peer: Any) -> Dict[str, str]:
    """The stamp of an act this frame hosts for a party homed on `peer`, a peer row of a frame of a partner root."""
    from . import federation_licence as fl
    host = fl.normalize_trust_domain(fl.genesis_trust_domain())
    if not host:
        raise StampRefusal("no network is configured on this registry")
    home = await partner_root_of(db, peer)
    if not home:
        raise StampRefusal("its row and its card name no partner root on this network's list")
    root_row = await fl.get_cert(db, "root")
    root_cert, why = fl.verify_root(root_row.jws if root_row is not None else None, genesis_td=host, pin=fl.genesis_cert_pin())
    if root_cert is None:
        raise StampRefusal(f"this registry's root does not verify ({why})")
    now_ts = int(time.time())
    ctx = (await fl.partner_roots(db, root=root_cert, now_ts=now_ts)).get(home)
    if ctx is None or not ctx.certificate:
        raise StampRefusal(f"this network's list holds no partner certificate for {home}")
    pc, why = fl.verify_partner_cert(ctx.certificate, root=root_cert, partner_td=home)
    if pc is None:
        raise StampRefusal(f"this network's partner certificate for {home} does not verify ({why})")
    if ctx.state != "active":
        raise StampRefusal(f"this network's list says {ctx.state or 'nothing'} for its partner certificate for {home}")
    # V0688 87-FU: the other network's word too. Its own verified list revoking its partner certificate for this network asks this treaty to
    # drain (the next treaty cycle writes that onto the opt-in row, and no act is opened from then on); until it has, the act is refused here
    due = fl.drain_due(ctx, root_td=host)
    if due is not None:
        raise StampRefusal(f"{due[1]}: it opens no new act")
    # the treaty's own state on this frame (its opt-in row), not the verdict copied onto the peer rows by the next licence cycle: a withdrawal opens
    # no new act from the moment it is made
    opted = fl.treaty_state_of((await fl.newest_opt_ins(db)).get(home))
    if opted != fl.TREATY_ACTIVE:
        raise StampRefusal(f"this frame's treaty with {home} is {opted or 'not opted in'}: it opens no new act")
    when = fl._temporal(pc, now_ts)
    if when:
        raise StampRefusal(f"this network's partner certificate for {home} is {when}")
    return {"home_root": home, "host_root": host, "treaty": pc.hash, "governing_policy": GOVERNING_POLICY}


__all__ = ["GOVERNING_POLICY", "StampRefusal", "for_partner_frame", "partner_root_of"]
