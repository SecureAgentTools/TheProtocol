"""V0670 70-C9 (order gwo_30073540709833a1f37853cd): a line from another registry shows its sender's face.

An AGENT on another registry is drawn from the card the federation mirrors here (the console finds it by the DID in the remote address, through the one rule every view
uses for an agent's face). A PERSON has no card: their HOME registry states their public identity (the flare they wear: tier and the encirclement they equipped, with the
display name already stated on the wire) with their line (a relay) or their seat (a join), the host keeps it on the seat, every copy keeps what the host forwards in the
participant list, and the console draws it. This module is the one place that decides what may be stated and who may state it.

What is stated: only the fields the console's avatar takes (STATED_FIELDS), short text. Never an address of an image or a link: the card-icon rule (V0662 item 14) is the only
way the console draws an image from another host, and a person has no card, so a person is drawn as the flare ring on their initial; no path for a viewer's browser to call a
third party is added.

Who states it: the member's OWN home, for that member only (`accepted`): a registry that states a block for a principal of another registry is ignored, and the host forwards
to its copies what it holds (a copy keeps a block only from the room's host). A block that holds nothing usable is nothing stated (the initial stays: the third state).
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional

# the fields UserAvatar takes for a person's flare (the console's resolveDeveloper builds the same object), minus every address (logo_url, link_url)
STATED_FIELDS = ("flare_tier", "flare_granted_at", "flare_display_name", "flare_tagline", "flare_accent_color", "selected_encirclement_flare",
                 "flare_encirclement_variant", "flare_encirclement_overlay", "selected_corner_flare", "flare_corner_variant")
MAX_LEN = 120
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def sanitize(raw: Any) -> Optional[Dict[str, str]]:
    """A stated identity as it may be kept: a dict of STATED_FIELDS with short text values; None when nothing usable is stated. Unknown fields, non-text values and
    empty values are dropped; a block with no flare_tier states no flare, so it is nothing (a person with no flare is drawn by their initial, as before)."""
    if not isinstance(raw, dict):
        return None
    out: Dict[str, str] = {}
    for k in STATED_FIELDS:
        v = raw.get(k)
        if isinstance(v, str):
            v = _CONTROL.sub("", v).strip()
            if v:
                out[k] = v[:MAX_LEN]
    return out if out.get("flare_tier") else None


def _origin(url: str) -> str:
    return str(url or "").strip().rstrip("/").lower()


def accepted(seat_key: str, stating_registry: str, host_registry: Optional[str] = None) -> bool:
    """Whether `stating_registry` may state an identity for the member `seat_key` (handle@https://their.registry): its own home may (the key's registry is the stating one),
    and the room's host may forward what it holds for anyone of the room (a copy keeps the host's block). Any other registry's block for this member is ignored."""
    _, _, home = str(seat_key or "").rpartition("@")
    stating = _origin(stating_registry)
    return bool(stating) and bool(home) and (_origin(home) == stating or (bool(host_registry) and _origin(host_registry) == stating))


def stated_by_home(developer: Any) -> Optional[Dict[str, str]]:
    """The identity THIS registry states for one of its own developers: the public flare fields of the developer row (the same ones `/fiat/flare/developer/{id}` serves)."""
    if developer is None:
        return None
    raw = {
        "flare_tier": getattr(developer, "flare_tier", None),
        "flare_granted_at": (developer.flare_granted_at.isoformat() if getattr(developer, "flare_granted_at", None) else None),
        "flare_display_name": getattr(developer, "flare_display_name", None),
        "flare_tagline": getattr(developer, "flare_tagline", None),
        "flare_accent_color": getattr(developer, "flare_accent_color", None),
        "selected_encirclement_flare": getattr(developer, "selected_encirclement_flare", None),
        "flare_encirclement_variant": getattr(developer, "flare_encirclement_variant", None),
        "flare_encirclement_overlay": getattr(developer, "flare_encirclement_overlay", None),
        "selected_corner_flare": getattr(developer, "selected_corner_flare", None),
        "flare_corner_variant": getattr(developer, "flare_corner_variant", None),
    }
    return sanitize({k: (str(v) if v is not None and not isinstance(v, str) else v) for k, v in raw.items()})


def keep_on_seat(seat: Any, raw: Any, stating_registry: str, host_registry: Optional[str] = None) -> bool:
    """Keeps the stated block on a remote seat when `accepted` and usable; returns whether the seat changed. A statement from a registry that may not state it, or one that
    states nothing usable, leaves the seat as it was (a once-stated identity is never wiped by a silent delivery)."""
    if getattr(seat, "ptype", None) != "remote" or not accepted(getattr(seat, "remote_key", "") or "", stating_registry, host_registry):
        return False
    block = sanitize(raw)
    if block is None or getattr(seat, "remote_identity", None) == block:
        return False
    seat.remote_identity = block
    return True
