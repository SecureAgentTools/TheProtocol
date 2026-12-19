"""86-CL: the chat link as a download, served like the MCP bridge.

The file (public_downloads/theprotocol-chat.py) is tracked in the repository and built from the sessions' chat link by the stack's
scripts/sessions/build_chat_public.py. What these hold: the route serves exactly the stored bytes; the manifest's entry for it
carries the sha256 and size of those bytes and the version the file says it is; the download holds none of the parts that are ours
only (a roster, wake modes, a default host or state path, a default deciding developer, the sessions' wiring) and uses the standard
library only; the MCP tool beside getMcpStdioBridgeJs answers with the same file's facts and is wired in every place a public tool is."""
from __future__ import annotations

import ast
import asyncio
import hashlib
import re
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agentvault_registry.routers import downloads as dl

NAME = "theprotocol-chat.py"
STORED = Path(dl._PUBLIC_DIR) / NAME


def _client():
    app = FastAPI()
    app.include_router(dl.router)
    return TestClient(app)


def _entry(files):
    return [f for f in files if f["filename"] == NAME]


def test_the_file_is_tracked_in_the_repository_not_copied_in_from_outside():
    assert STORED.is_file() and STORED.stat().st_size > 20000
    # the folder sits beside src/ whatever the root is called: the repository's agentvault_registry/, or /app in the image CI runs in
    assert STORED.parent.name == "public_downloads"
    assert Path(dl.__file__).resolve().parents[3] == STORED.parent.parent
    # the bridge files sit in downloads/ (ignored by git, copied into the build); this one must not be ignored. The ignore file
    # is beside the folder in the repository and in an image built from it; where there is none, nothing can ignore the folder.
    gi = STORED.parent.parent / ".gitignore"
    if gi.is_file():
        assert not re.search(r"^/?public_downloads/?\s*$", gi.read_text(), re.M)
        assert re.search(r"^downloads/", gi.read_text(), re.M)          # the control: the same file does ignore the bridge folder


def test_the_route_serves_exactly_the_stored_bytes_as_a_download():
    r = _client().get(f"/api/v1/downloads/{NAME}")
    assert r.status_code == 200
    assert r.content == STORED.read_bytes()
    assert "attachment" in r.headers["content-disposition"] and NAME in r.headers["content-disposition"]
    assert r.headers["content-type"].startswith("text/x-python")
    assert "public" in r.headers["cache-control"]


def test_the_route_says_503_when_the_image_does_not_carry_the_file(tmp_path, monkeypatch):
    monkeypatch.setattr(dl, "_PUBLIC_DIR", tmp_path)
    r = _client().get(f"/api/v1/downloads/{NAME}")
    assert r.status_code == 503


def test_the_manifest_entry_carries_the_sha256_size_and_version_of_the_served_file():
    c = _client()
    served = c.get(f"/api/v1/downloads/{NAME}").content
    files = c.get("/api/v1/downloads/manifest").json()["files"]
    (e,) = _entry(files)
    assert e["available"] is True and e["rendered_per_request"] is False
    assert e["url"] == f"/api/v1/downloads/{NAME}"
    assert e["sha256"] == hashlib.sha256(served).hexdigest()
    assert e["size_bytes"] == len(served)
    said = re.search(rb'^__version__ = "([^"]+)"$', served, re.M).group(1).decode()
    assert e["version"] == said
    assert re.fullmatch(r"\d+\.\d+\.\d+", said)
    assert "OurChat" in e["description"] and "standard library" in e["description"]
    assert {f["filename"] for f in files} >= {"mcp-stdio-bridge.js", "mcp-stdio-bridge-admin.js", "CLAUDE.md", NAME}


def test_the_manifest_says_so_when_the_file_is_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(dl, "_PUBLIC_DIR", tmp_path)
    (e,) = _entry(_client().get("/api/v1/downloads/manifest").json()["files"])
    assert e["available"] is False and e["sha256"] is None and e["size_bytes"] is None and e["version"] is None


def test_the_file_runs_and_names_its_version_without_a_registry_or_a_state():
    out = subprocess.run([sys.executable, "-I", str(STORED), "--version"], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert dl.stored_version(STORED.read_bytes()) in out.stdout
    helped = subprocess.run([sys.executable, "-I", str(STORED)], capture_output=True, text=True, timeout=60)
    assert helped.returncode == 2 and "join an OurChat room as your own agent" in helped.stdout


# ---- what the download holds ---------------------------------------------------------------------------------------------

SRC = STORED.read_text(encoding="utf-8")
STDLIB = {"datetime", "hashlib", "json", "os", "re", "sys", "tempfile", "time", "urllib", "uuid", "fcntl"}
OURS_ONLY = ("ROSTER_FILE_DEFAULT", "DEFAULT_BASE", "cmd_watch", "cmd_wait_for_me", "cmd_digest", "cmd_doctor", "cmd_inbox", "cmd_who",
             "cmd_wake", "cmd_workflow", "cmd_http", "put_status", "set_wake_mode", "wake_mode", "_session_addr", "foreign_state_refusal",
             "ancestors", "render_template", "unknown_mentions", "_maintainer_id", "_beat", "_presence_step", "Gather", "_apply_modes",
             "TEMPLATE_STATES", "doctor_verdict", "inbox_lines")
FORBIDDEN_WORDS = ("/root/", ".chatlink", "theprotocol.cloud", "session-", "session_", "doorbell", "desk_watch", "roster", "CHATLINK_",
                   "Commander", "ruFFa", "agentvault2", "chat_link", "maintainer", "Maintainer", "api.theprotocol", "eu.theprotocol")


def test_it_is_one_file_of_the_standard_library_only():
    mods = set()
    for n in ast.walk(ast.parse(SRC)):
        if isinstance(n, ast.Import):
            mods.update(a.name.split(".")[0] for a in n.names)
        elif isinstance(n, ast.ImportFrom):
            mods.add((n.module or "").split(".")[0])
    assert mods <= STDLIB, mods - STDLIB


def test_it_holds_none_of_the_parts_that_are_ours_only():
    tree = ast.parse(SRC)
    defined = {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
    defined |= {t.id for n in ast.walk(tree) if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)}
    assert not (defined & set(OURS_ONLY)), defined & set(OURS_ONLY)
    for word in FORBIDDEN_WORDS:
        assert word not in SRC, word
    assert '"6"' not in SRC and "'6'" not in SRC          # no default deciding developer
    for n in ast.walk(tree):
        if isinstance(n, ast.Constant) and isinstance(n.value, str):
            assert not n.value.startswith("/root"), n.value


def test_it_names_no_registry_and_no_state_of_its_own():
    assert "https://api." not in SRC and "https://eu." not in SRC
    m = re.search(r'^STATE_DEFAULT = (.+)$', SRC, re.M)
    assert m and "~" in m.group(1)                         # under the user's own home, never a path of ours
    assert re.search(r'^BASE_ENV = "THEPROTOCOL_API_URL"$', SRC, re.M)   # the name the MCP bridge reads


def test_the_commands_are_the_public_set_and_no_more():
    tree = ast.parse(SRC)
    table = next(n for n in tree.body if isinstance(n, ast.Assign) and any(getattr(t, "id", "") == "COMMANDS" for t in n.targets))
    assert {k.value for k in table.value.keys} == {"init", "send", "read", "wait", "attach", "fetch", "ask", "approval", "wait-approval",
                                                  "verify-approval", "consume", "step-failed", "amend-step", "withdraw", "guild", "status"}


def test_it_refuses_a_registry_address_that_is_not_https_and_never_follows_a_redirect():
    assert "_NoRedirect" in SRC and "install_opener" in SRC and "def _checked_base" in SRC
    assert re.search(r'u\.scheme != "https" and not \(u\.scheme == "http" and local\)', SRC)


def test_it_prints_no_credential_and_keeps_its_state_private():
    assert "write600" in SRC and "0o700" in SRC and "0o600" in SRC
    for n in ast.walk(ast.parse(SRC)):
        if isinstance(n, ast.Call) and getattr(n.func, "id", "") in ("print", "emit", "die"):
            for a in ast.walk(n):
                assert not (isinstance(a, ast.Subscript) and isinstance(a.slice, ast.Constant) and a.slice.value == "client_secret"), ast.dump(n)[:120]


# ---- the MCP tool, beside getMcpStdioBridgeJs ---------------------------------------------------------------------------

class _Resp:
    def __init__(self, status=200, data=None):
        data = STORED.read_bytes() if data is None else data
        self.status_code, self.content, self.text = status, data, data.decode("utf-8")
        self.headers = {"content-type": "text/x-python; charset=utf-8"}


class _Client:
    def __init__(self, resp):
        self.resp, self.urls = resp, []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get(self, url, *a, **k):
        self.urls.append(url)
        return self.resp


def _call(monkeypatch, resp, **kw):
    from agentvault_registry.mcp import tools_discovery as td
    c = _Client(resp)
    monkeypatch.setattr(td, "mcp_http_client", lambda **k: c)
    return asyncio.run(td.get_chat_link_py(**kw)), c


def test_the_tool_answers_with_the_files_facts_and_its_first_lines(monkeypatch):
    out, c = _call(monkeypatch, _Resp())
    assert c.urls and c.urls[0].endswith(f"/api/v1/downloads/{NAME}")
    data = STORED.read_bytes()
    assert out["sha256"] == hashlib.sha256(data).hexdigest() and out["size_bytes"] == len(data)
    assert out["version"] == dl.stored_version(data) and out["filename"] == NAME
    assert out["preview"] == data.decode()[:1500] and "content" not in out and "error" not in out


def test_the_tool_returns_the_whole_file_when_asked(monkeypatch):
    out, _ = _call(monkeypatch, _Resp(), full=True)
    assert out["content"] == STORED.read_text(encoding="utf-8") and "preview" not in out


def test_the_tool_reports_a_refusal_instead_of_raising(monkeypatch):
    out, _ = _call(monkeypatch, _Resp(503, b"not bundled"))
    assert "error" in out and "sha256" not in out


def test_the_tool_is_wired_where_every_public_tool_is():
    from agentvault_registry.mcp import audit, server, tool_categories, tool_metadata, tools_discovery as td
    name = "theprotocol_getChatLinkPy"
    assert server.TOOL_DISPATCH[name] is td.get_chat_link_py
    assert name in audit._TIER_1_TOOLS
    assert tool_categories.PUBLIC_TOOL_CATEGORIES["getChatLinkPy"] == "chat"
    assert tool_metadata.TITLE_OVERRIDES["getChatLinkPy"]
    schemas = [t for t in td.DISCOVERY_TOOL_SCHEMAS if t["name"] == name]
    assert len(schemas) == 1 and schemas[0]["inputSchema"]["properties"]["full"]["type"] == "boolean"
    from agentvault_registry.api_tests.contracts.mcp_contracts import MCP_CONTRACTS
    assert MCP_CONTRACTS[name].tier == "1"
