"""V0685 85-LC3: a story frame serves the story index, every other frame index.html.

The console's static step writes the classic landing page into index.html and the story landing page into index.story.html
(scripts/static-pages/generate.mjs). A frame whose landing page reads story (LANDING_PAGE, core/landing_page.py) serves the story
index at its entry routes, so a reader without JavaScript, a crawler and a link preview get the page the frame shows. The frame's own
head (core/frame_head.py) applies to either file; a story index that is missing or unreadable serves index.html and says so once.
RED on 6c4816664: no core.landing_page.index_file, and every frame served index.html.
"""
from __future__ import annotations

import asyncio
import inspect
import logging

import pytest
from fastapi import HTTPException
from starlette.requests import Request

CLASSIC_PAGE = ('<!DOCTYPE html><html><head><title>TheProtocol</title><meta name="description" content="built"><link rel="canonical" '
                'href="https://theprotocol.cloud/"></head><body><div id="app"><div data-static-landing="classic">CLASSIC-BLOCK</div></div></body></html>')
STORY_PAGE = CLASSIC_PAGE.replace("CLASSIC-BLOCK", "STORY-BLOCK").replace('"classic"', '"story"')
SELF = {"display_name": "Frame One", "console_url": "https://frame-one.example.org", "public_url": "https://frame-one.example.org",
        "role": "registry", "currency_name": "Units"}


@pytest.fixture
def served(monkeypatch, tmp_path):
    """serve(files, route='/ui') -> the page text an entry route answers, for a build holding `files` (name -> text or bytes)."""
    from agentvault_registry import main as M
    from agentvault_registry.core import federation_view as fv

    async def manifest():
        return {"manifest_version": 1, "self": SELF, "peers": [], "multi_frame": False}
    monkeypatch.setattr(fv, "manifest_now", manifest)
    monkeypatch.delenv("APEX_HOSTS", raising=False)

    ui = next(r for r in M.app.routes if getattr(r, "path", "") == "/ui")
    nonlocals = inspect.getclosurevars(ui.endpoint).nonlocals
    cache = inspect.getclosurevars(nonlocals["_frame_index_html"]).nonlocals["_frame_head_cache"]
    cache.update(key=None, html=None, story_missing_logged=False)     # this worker's memory of an earlier test

    def serve(files, route="/ui"):
        for child in tmp_path.iterdir():
            child.unlink()
        for name, body in files.items():
            (tmp_path / name).write_bytes(body if isinstance(body, bytes) else body.encode("utf-8"))
        reader = M.StaticFileReader(tmp_path)
        scope = {"type": "http", "method": "GET", "path": route, "headers": [(b"host", b"frame-one.example.org")]}
        endpoint = next(r for r in M.app.routes if getattr(r, "path", "") == route).endpoint
        args = (Request(scope), "", reader) if route == "/ui" else (reader,)
        return asyncio.run(endpoint(*args)).body.decode("utf-8")
    serve.cache = cache
    return serve


BOTH = {"index.html": CLASSIC_PAGE, "index.story.html": STORY_PAGE}


@pytest.mark.parametrize("value", ["story", "STORY", " Story \n"])
def test_a_story_frame_serves_the_story_index(served, monkeypatch, value):
    monkeypatch.setenv("LANDING_PAGE", value)
    page = served(BOTH)
    assert "STORY-BLOCK" in page and "CLASSIC-BLOCK" not in page


@pytest.mark.parametrize("value", [None, "", "classic", "Classic", "stories", "new", "true"])
def test_every_other_frame_serves_index_html(served, monkeypatch, value):
    if value is None:
        monkeypatch.delenv("LANDING_PAGE", raising=False)
    else:
        monkeypatch.setenv("LANDING_PAGE", value)
    page = served(BOTH)
    assert "CLASSIC-BLOCK" in page and "STORY-BLOCK" not in page


def test_the_frames_own_head_applies_to_either_file(served, monkeypatch):
    for value, block in (("story", "STORY-BLOCK"), ("classic", "CLASSIC-BLOCK")):
        monkeypatch.setenv("LANDING_PAGE", value)
        page = served(BOTH)
        assert block in page
        assert "<title>Frame One — TheProtocol</title>" in page, value
        assert '<link rel="canonical" href="https://frame-one.example.org/">' in page, value


def test_the_head_cache_keys_on_the_file_it_rendered(served, monkeypatch):
    monkeypatch.setenv("LANDING_PAGE", "story")
    served(BOTH)
    assert served.cache["key"][0] == "index.story.html"
    monkeypatch.setenv("LANDING_PAGE", "classic")
    served(BOTH)
    assert served.cache["key"][0] == "index.html"


def test_the_other_entry_routes_follow_the_same_choice(served, monkeypatch):
    for route in ("/mission-control", "/discovery"):
        monkeypatch.setenv("LANDING_PAGE", "story")
        assert "STORY-BLOCK" in served(BOTH, route), route
        monkeypatch.setenv("LANDING_PAGE", "classic")
        assert "CLASSIC-BLOCK" in served(BOTH, route), route


def test_a_missing_story_index_falls_back_and_says_so_once(served, monkeypatch, caplog):
    monkeypatch.setenv("LANDING_PAGE", "story")
    with caplog.at_level(logging.INFO):
        pages = [served({"index.html": CLASSIC_PAGE}) for _ in range(4)]
    assert all("CLASSIC-BLOCK" in p and "STORY-BLOCK" not in p for p in pages)
    said = [r for r in caplog.records if "[LandingPage]" in r.getMessage()]
    assert len(said) == 1 and "index.story.html" in said[0].getMessage() and said[0].levelno == logging.WARNING
    assert not [r for r in caplog.records if "not found" in r.getMessage()], "the reader's own per-request error line"


def test_an_unreadable_story_index_falls_back_too(served, monkeypatch, caplog):
    monkeypatch.setenv("LANDING_PAGE", "story")
    with caplog.at_level(logging.INFO):
        page = served({"index.html": CLASSIC_PAGE, "index.story.html": b"\xff\xfe not utf-8"})
    assert "CLASSIC-BLOCK" in page
    assert len([r for r in caplog.records if "[LandingPage]" in r.getMessage()]) == 1


def test_a_present_story_index_and_a_classic_frame_say_nothing(served, monkeypatch, caplog):
    with caplog.at_level(logging.INFO):
        monkeypatch.setenv("LANDING_PAGE", "story")
        served(BOTH)
        monkeypatch.setenv("LANDING_PAGE", "classic")
        served({"index.html": CLASSIC_PAGE})                       # a classic frame never looks for the story index
    assert not [r for r in caplog.records if "[LandingPage]" in r.getMessage()]


def test_a_build_with_no_page_to_serve_still_answers_404(served, monkeypatch):
    monkeypatch.setenv("LANDING_PAGE", "classic")
    with pytest.raises(HTTPException) as e:
        served({"index.story.html": STORY_PAGE})                   # a classic frame has no use for the story index
    assert e.value.status_code == 404
    monkeypatch.setenv("LANDING_PAGE", "story")
    with pytest.raises(HTTPException) as e:
        served({})                                                 # neither file: the fallback has nothing either
    assert e.value.status_code == 404
    assert "STORY-BLOCK" in served({"index.story.html": STORY_PAGE})   # and a story frame needs only its own file


def test_index_file_names_the_file_by_the_switch():
    from agentvault_registry.core import landing_page as lp
    assert lp.index_file({"LANDING_PAGE": "story"}) == "index.story.html" == lp.STORY_INDEX
    assert lp.index_file({"LANDING_PAGE": "classic"}) == "index.html" == lp.CLASSIC_INDEX
    assert lp.index_file({}) == "index.html"
    assert lp.index_file({"LANDING_PAGE": "other"}) == "index.html"
