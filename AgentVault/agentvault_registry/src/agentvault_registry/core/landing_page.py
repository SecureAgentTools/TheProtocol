"""V0685 85-LB1: which landing page this registry's console shows at its root.

`classic` is the page every registry showed before; `story` is the page built from section components. The choice is the
frame's own, read from its env (LANDING_PAGE) at each call; any other word, or none, reads `classic`. It picks a public
view and nothing else: no rail, gate or permission reads it.
"""
from __future__ import annotations

import os
from typing import Mapping, Optional

CLASSIC = "classic"
STORY = "story"
CHOICES = (CLASSIC, STORY)

# V0685 85-LC3: the built page a registry serves at its entry routes. The console's static step writes the classic landing page into
# index.html and the story landing page into index.story.html (scripts/static-pages/generate.mjs), so a reader without JavaScript, a
# crawler and a link preview get the landing page the frame shows.
CLASSIC_INDEX = "index.html"
STORY_INDEX = "index.story.html"


def landing_page(env: Optional[Mapping[str, str]] = None) -> str:
    """The landing page this registry's console shows: `story` where LANDING_PAGE says so (any case, trimmed), else `classic`."""
    value = ((env if env is not None else os.environ).get("LANDING_PAGE") or "").strip().lower()
    return value if value in CHOICES else CLASSIC


def index_file(env: Optional[Mapping[str, str]] = None) -> str:
    """The built file this registry serves at its entry routes: the story index where the landing page reads story, else index.html."""
    return STORY_INDEX if landing_page(env) == STORY else CLASSIC_INDEX
