"""V0677 77-K1: the registry card's versions, named once.

The card's version was typed in three places of the builder, and it said "0.6" through four revisions of what the card
carried. From this release every shape the registry can serve is named here, and every added field steps the newest one.

Three shapes are served (design 7, sessionlogs2026/DESIGN_2026-11-25_REGISTRY_CARD.md, "The step to 0.7, and older peers"):
- 0.6, frozen exactly as it was, stays what /.well-known/registry-card.json serves by default: a peer on an older release
  is never served a field it does not know.
- 0.7 (identity.environment, the signed posture block, the derived links, status and residency, the corrected counts) is
  served to a reader that asks for it by version (?version=0.7), byte for byte as V0677 served it.
- 0.8 (V0679 79-JS, session-lead's ruling of 2026-11-28 21:36Z) is 0.7 with exactly one addition: compliance.regulators, per
  issuer of the certificates the card publishes, the regulator's name, its demonstration mark and its console address. A
  release that knows 0.8 asks for it on every pull; an older peer answers its own default, which the puller accepts.
Each shape has its own signed paths, its own signature and its own ETag. The default flips to 0.7 by one switch,
REGISTRY_CARD_DEFAULT_VERSION, once every peer this registry federates with runs a release that knows 0.7.
"""
from __future__ import annotations

import os
from typing import Optional

REGISTRY_CARD_VERSION_FROZEN = "0.6"   # the shape every older release reads; the default until the switch flips
REGISTRY_CARD_VERSION_07 = "0.7"       # V0677's shape, still served by ?version, byte for byte
REGISTRY_CARD_VERSION = "0.8"          # the newest shape; any field added to the card steps this
REGISTRY_CARD_VERSIONS_SERVED = (REGISTRY_CARD_VERSION_FROZEN, REGISTRY_CARD_VERSION_07, REGISTRY_CARD_VERSION)
# the first shape that carries compliance.regulators (V0679 79-JS)
REGISTRY_CARD_VERSION_REGULATORS = "0.8"

# What this release asks a peer for on every pull: the newest shape. A peer that does not know the parameter answers its
# default (0.6), which the puller accepts too.
REGISTRY_CARD_PULL_VERSION = REGISTRY_CARD_VERSION


def default_card_version() -> str:
    """The shape served when a reader names none: REGISTRY_CARD_DEFAULT_VERSION if it names a served shape, else 0.6."""
    v = (os.environ.get("REGISTRY_CARD_DEFAULT_VERSION") or "").strip()
    return v if v in REGISTRY_CARD_VERSIONS_SERVED else REGISTRY_CARD_VERSION_FROZEN


def versions_served_by(shape: str) -> list:
    """What a card of this shape lists as served (capabilities.registry_card_versions_served): every shape up to its own, so a
    shape names exactly what it named when it was the newest (0.6 [0.6], 0.7 [0.6, 0.7], 0.8 all three)."""
    i = REGISTRY_CARD_VERSIONS_SERVED.index(shape) if shape in REGISTRY_CARD_VERSIONS_SERVED else 0
    return list(REGISTRY_CARD_VERSIONS_SERVED[:i + 1])


def carries_regulators(shape: str) -> bool:
    """Whether a card of this shape carries compliance.regulators (0.8 and later)."""
    if shape not in REGISTRY_CARD_VERSIONS_SERVED:
        return False
    return REGISTRY_CARD_VERSIONS_SERVED.index(shape) >= REGISTRY_CARD_VERSIONS_SERVED.index(REGISTRY_CARD_VERSION_REGULATORS)


def requested_card_version(asked: Optional[str]) -> str:
    """The shape to serve for a reader's request: the one it names when this registry serves it, else the default."""
    v = (asked or "").strip()
    return v if v in REGISTRY_CARD_VERSIONS_SERVED else default_card_version()


__all__ = ["REGISTRY_CARD_VERSION_FROZEN", "REGISTRY_CARD_VERSION_07", "REGISTRY_CARD_VERSION", "REGISTRY_CARD_VERSIONS_SERVED",
           "REGISTRY_CARD_VERSION_REGULATORS", "REGISTRY_CARD_PULL_VERSION", "default_card_version", "requested_card_version",
           "versions_served_by", "carries_regulators"]
