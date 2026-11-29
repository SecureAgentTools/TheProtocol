"""V0674 74-X2 (DESIGN_2026-11-21_DIRECTORY_REGISTRY_CARDS.md section 3.2, decided 2026-11-21 21:37Z): the registry-card fan-out's mode.

REGISTRY_CARD_FANOUT_MODE = full | own (default full: the behaviour before V0674; anything else reads as full).
  full  GET /api/v1/federation/registry-cards answers this registry's own card and every card it caches for an ACTIVE peer; the pull stores
        every card and inserts an unknown name as a `discovered` peer row (background_tasks/federation_sync._pull_registry_cards_via_fanout).
  own   the route answers this registry's own card only; the pull stores the dialled peer's own card only (into that peer's row, where the row
        takes fan-out cards) and inserts no name, whatever a peer still in mode full sends. Far registries come from the federated index
        (design 3, 3.1 and 3.3), never from a peer's cache. Existing `discovered` rows are left as they are (a deleted row starts the card GC).
Read at every call, so a frame switches it with an env change and a recreate, and undoes it the same way.
"""
from __future__ import annotations

import os

MODES = ("full", "own")


def mode() -> str:
    v = (os.getenv("REGISTRY_CARD_FANOUT_MODE", "full") or "full").strip().lower()
    return v if v in MODES else "full"
