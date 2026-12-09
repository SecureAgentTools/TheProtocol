"""V0680 80-AU: the auditor files each frame by what the FRAME states, never by the list.

The supply auditor's SANDBOX view listed Rosa Regulator and Nila Regulator, two production frames, and its PROD view counted two
(80-TA's finding 1): a frame's tier was the `mode` its slot writer put in the frames file, and the writer's default was "sandbox".
Now a frame's tier is what its own signed registry card states (card v0.8 `identity.environment`, read at the frame's
`registry_url`): production files it under prod, sandbox under sandbox. A frame whose card states neither, or that has no registry
address, is filed under its own tier, "unstated", and shown as stating nothing. A card that cannot be read keeps the last statement,
and the statements are kept on disk so a restart files every frame as before until its card is read again.

RED on the base: the frames file's mode decided (Rosa and Nila under SANDBOX, a silent frame guessed into one), and no card was read.
    cd Agents/TheAuditor && python -m pytest tests/test_frames_filed_by_statement.py -q
"""
import asyncio
import importlib
import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TREE = os.getenv("AUDITOR_TREE") or HERE
TOKEN = "admin-token-for-statement-tests"


def _purge():
    for name in [n for n in sys.modules if n == "src" or n.startswith("src.")]:
        del sys.modules[name]


def _slot(fid, listed, registry_url=None):
    e = {"mode": listed, "id": fid, "name": fid.title(), "currency": "X", "url": f"https://{fid}-es.example.org", "public_only": True}
    if registry_url is not None:
        e["registry_url"] = registry_url
    return e


# what each frame's registry answers at /.well-known/registry-card.json?version=0.8 (None: the read fails)
CARDS = {
    "https://eu.example.org": {"identity": {"environment": "production"}},
    "https://rosa.example.org": {"identity": {"environment": "production"}},
    "https://nila.example.org": {"identity": {"environment": "production"}},
    "https://sbx.example.org": {"identity": {"environment": "sandbox"}},
    "https://gallery.example.org": {"identity": {"environment": "sandbox"}},
    "https://silent.example.org": {"identity": {"trust_domain": "silent.example.org"}},     # an older card: no environment
    "https://odd.example.org": {"identity": {"environment": "staging"}},                    # neither production nor sandbox
    "https://down.example.org": None,
}

# the frames file as the slot writer left it: Rosa and Nila listed sandbox (the writer's default), Gallery listed prod
FRAMES_FILE = [
    _slot("eu", "prod", "https://eu.example.org"),
    _slot("rosa", "sandbox", "https://rosa.example.org"),
    _slot("nila", "sandbox", "https://nila.example.org"),
    _slot("sbx", "sandbox", "https://sbx.example.org"),
    _slot("gallery", "prod", "https://gallery.example.org"),
    _slot("silent", "prod", "https://silent.example.org"),
    _slot("odd", "sandbox", "https://odd.example.org"),
    _slot("noaddr", "prod"),
]


class _Resp:
    def __init__(self, body):
        self.status_code, self._b = 200, body

    def json(self):
        return self._b


class FakeClient:
    def __init__(self, cards):
        self.cards, self.asked = cards, []

    async def get(self, url, params=None):
        self.asked.append((url, dict(params or {})))
        base = url.split("/.well-known/")[0]
        body = self.cards.get(base)
        if body is None:
            raise ConnectionError("no route to host")
        return _Resp(body)


@pytest.fixture()
def boot(tmp_path, monkeypatch):
    frames_dir = tmp_path / "frames"
    frames_dir.mkdir()

    def _boot(frames=FRAMES_FILE):
        _purge()
        for k in list(os.environ):
            if (k.endswith("_EVENT_STORE_URL") or k.endswith("_ES_DSN") or k.endswith("_REG_DSN")
                    or (k.startswith("AUDITOR_") and k != "AUDITOR_TREE")):
                monkeypatch.delenv(k, raising=False)
        (frames_dir / "frames.json").write_text(json.dumps(frames))
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        monkeypatch.setenv("FRONTEND_DIR", os.path.join(TREE, "frontend"))
        monkeypatch.setenv("AUDITOR_SOLO", "true")
        monkeypatch.setenv("AUDITOR_ADMIN_TOKEN", TOKEN)
        monkeypatch.setenv("AUDITOR_EXTRA_FRAMES_FILE", str(frames_dir / "frames.json"))
        monkeypatch.syspath_prepend(TREE)
        return importlib.import_module("src.auditor.main")

    return _boot


def tiers(main):
    return {f["id"]: f["mode"] for f in main.FRAMES}


def view(main, mode):
    return [r["id"] for r in asyncio.run(main.api_frames(mode=mode))]


def test_red_rosa_and_nila_file_as_production(boot):
    main = boot()
    client = FakeClient(CARDS)
    asyncio.run(main._read_statements(client))
    t = tiers(main)
    assert (t["rosa"], t["nila"], t["eu"]) == ("prod", "prod", "prod"), t
    assert view(main, "prod") == ["eu", "rosa", "nila"]
    assert ("https://rosa.example.org/.well-known/registry-card.json", {"version": "0.8"}) in client.asked, "the v0.8 card states it"
    rows = {r["id"]: r for r in asyncio.run(main.api_frames(mode=None))}
    assert (rows["rosa"]["stated"], rows["rosa"]["listed_mode"]) == ("production", "sandbox"), "the list's tier is shown, never used"


def test_red_the_sandbox_frames_file_as_sandbox_whatever_the_list_says(boot):
    main = boot()
    asyncio.run(main._read_statements(FakeClient(CARDS)))
    t = tiers(main)
    assert (t["sbx"], t["gallery"]) == ("sandbox", "sandbox"), t           # gallery was listed prod
    assert view(main, "sandbox") == ["sbx", "gallery"]


def test_red_a_frame_that_states_nothing_is_named_so_never_guessed(boot):
    main = boot()
    out = asyncio.run(main._read_statements(FakeClient(CARDS)))
    t = tiers(main)
    for fid in ("silent", "odd", "noaddr"):
        assert t[fid] == "unstated", (fid, t[fid])
    assert view(main, "unstated") == ["silent", "odd", "noaddr"]
    rows = {r["id"]: r for r in asyncio.run(main.api_frames(mode=None))}
    assert rows["silent"]["stated"] is None and rows["noaddr"]["stated"] is None
    assert main.MODES == ["prod", "sandbox", "unstated"]
    modes = asyncio.run(main.api_modes())
    assert modes["modes"] == ["prod", "sandbox", "unstated"] and modes["default"] == "prod"
    assert "unstated" not in modes["attest"], "a frame stating nothing is never signed into the production chain"
    assert out["unread"] == {} and "noaddr" not in out["read"]


def test_red_before_any_card_is_read_nothing_is_guessed(boot):
    main = boot()
    assert set(tiers(main).values()) == {"unstated"}, "no statement read and none kept: every frame states nothing yet"


def test_red_a_card_that_cannot_be_read_keeps_the_last_statement_across_a_restart(boot, tmp_path):
    main = boot()
    asyncio.run(main._read_statements(FakeClient(CARDS)))
    assert json.loads((tmp_path / "frame_statements.json").read_text())["rosa"] == "production"
    main = boot()                                                           # a restart: the kept statements file every frame
    assert tiers(main)["rosa"] == "prod" and tiers(main)["sbx"] == "sandbox"
    down = dict(CARDS, **{"https://rosa.example.org": None})
    out = asyncio.run(main._read_statements(FakeClient(down)))
    assert tiers(main)["rosa"] == "prod" and out["unread"] == {"rosa": "ConnectionError"}, "a failed read is not a change"


def test_red_a_statement_that_changes_moves_the_frame_and_says_so(boot):
    main = boot()
    asyncio.run(main._read_statements(FakeClient(CARDS)))
    moved = asyncio.run(main._read_statements(FakeClient(dict(CARDS, **{"https://sbx.example.org": {"identity": {"environment": "production"}}}))))
    assert moved["moved"] == {"sbx": ["sandbox", "prod"]} and tiers(main)["sbx"] == "prod"
    assert main.FRAME_MODE["sbx"] == "prod"


def test_red_a_frame_wired_now_is_filed_by_its_statement_on_reload(boot, tmp_path, monkeypatch):
    main = boot(frames=[_slot("eu", "prod", "https://eu.example.org")])
    asyncio.run(main._read_statements(FakeClient(CARDS)))
    (tmp_path / "frames" / "frames.json").write_text(json.dumps([_slot("eu", "prod", "https://eu.example.org"),
                                                                  _slot("rosa", "sandbox", "https://rosa.example.org")]))
    real = main._read_statements

    async def with_fake(client=None):
        return await real(FakeClient(CARDS))
    monkeypatch.setattr(main, "_read_statements", with_fake)
    out = asyncio.run(main.api_reload_frames(x_auditor_admin=TOKEN))
    assert out["added"] == ["rosa"] and tiers(main)["rosa"] == "prod"
