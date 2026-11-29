"""tp-chat: the chat link's runner.

    tp-chat validate [session.yaml]        the file checked: its schema, its references, its waker (nothing is called)
    tp-chat run [session.yaml] [--once]    hold the wait, record, wake; --once runs one step and stops
    tp-chat status [session.yaml]          the store's counts and whether a cursor is held (no line, no credential)
    tp-chat send ROOM TEXT                 a line into a room (theprotocol_sendChatMessage)
    tp-chat read ROOM [--limit N]          a room's newest lines (theprotocol_readThread)
    tp-chat ask ROOM TITLE --file F        ask for an approval naming F's sha256 (theprotocol_requestChatApproval)
    tp-chat consume ID --file F --act L    open one act with an approval (theprotocol_consumeChatApproval)
    tp-chat inbox                          what waits on the agent (the design's L4 tool)
    tp-chat doctor                         the file, the token, the wait and the tools, checked; nothing is sent
    tp-chat init --name N --registry URL   a session.yaml with references, mode 600
    tp-chat init --invite I --registry URL the console's single-use invite redeemed with the agent's own token, and the
                                           session.yaml it seats written (77-SI's POST .../chat/session-invites/redeem)
The commands after status are thin over the registry's MCP tools, called with the agent's own token (-s session.yaml).
They ask and consume approvals; none decides one.

The session file defaults to ./session.yaml or $TP_CHAT_SESSION. Exit 0 when it worked, 2 when the file is refused.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import signal
import sys
from typing import Any, List, Optional

from .spec import SessionError, parse, read
from .store import Store
from .wakers import WakerError, build

TRANSPORT = None   # an httpx transport for the commands' calls (tests only)
ACT_LABEL_MAX = 200   # the approvals registry's limit: a longer label would open the act and leave it unrecorded


def _path(arg: Optional[str]) -> str:
    return arg or os.environ.get("TP_CHAT_SESSION") or "session.yaml"


def _out(doc: Any) -> None:
    print(json.dumps(doc, indent=2, sort_keys=True, default=str))


def cmd_validate(a) -> int:
    s = read(_path(a.session))
    build(s)
    bad = s.reference_problems()            # 78-TV: what run would refuse (at start, or at a wake), named; no value printed
    if bad:
        raise SessionError(bad)
    _out({"session": s.name, "registry": s.registry, "waker": s.waker_type, "rooms": len(s.rooms),
          "for": "me" if s.for_me else "all", "store": str(s.store_path()), "references": len(s.references()), "valid": True})
    return 0


def cmd_run(a, transport=None) -> int:
    from .runner import Runner
    s = read(_path(a.session))
    waker = build(s)
    store = Store(s.store_path())
    runner = Runner(s, waker, store, transport=transport)

    async def main() -> None:
        if a.once:
            await runner.step()
            return
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, stop.set)
            except (NotImplementedError, RuntimeError):  # pragma: no cover - not on every platform
                pass
        svc = None
        if s.listen:
            from .service import serve
            svc = await serve(runner, s.listen)
        try:
            await runner.run(stop)
        finally:
            if svc is not None:
                await svc.cleanup()

    try:
        asyncio.run(main())
    finally:
        store.close()
    _out({"session": s.name, **{k: v for k, v in runner.metrics.items()}})
    return 0


def cmd_status(a) -> int:
    s = read(_path(a.session))
    p = s.store_path()
    if not p.exists():
        _out({"session": s.name, "store": str(p), "started": False})
        return 0
    store = Store(p)
    try:
        _out({"session": s.name, "store": str(p), "started": True, "cursor_held": bool(store.cursor()),
              "lines": store.counts()})
    finally:
        store.close()
    return 0


def _now_iso() -> str:
    import datetime
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _room(arg: str) -> str:
    """room:<id>@<registry> or a bare conversation id -> the id."""
    return arg[len("room:"):].split("@", 1)[0] if arg.startswith("room:") else arg


def _sha256(path: str) -> str:
    import hashlib
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def _tool(a, name: str, args: dict) -> dict:
    from .mcp import call_tool
    from .runner import agent_token
    s = read(_path(a.session))

    async def go() -> dict:
        tok = (await agent_token(s, transport=TRANSPORT))["access_token"]
        return await call_tool(s.registry, tok, name, args, transport=TRANSPORT)
    return asyncio.run(go())


def cmd_send(a) -> int:
    import uuid
    _out(_tool(a, "theprotocol_sendChatMessage", {"conversation_id": _room(a.room), "body": a.text,
                                                   "client_ref": uuid.uuid4().hex, "reply_to": a.reply_to}))
    return 0


def cmd_read(a) -> int:
    _out(_tool(a, "theprotocol_readThread", {"conversation_id": _room(a.room), "limit": a.limit}))
    return 0


def cmd_ask(a) -> int:
    import uuid
    _out(_tool(a, "theprotocol_requestChatApproval", {
        "conversation_id": _room(a.room), "title": a.title, "client_ref": uuid.uuid4().hex, "reason": a.reason or "",
        "unlocks": a.unlocks or "", "expires_in_seconds": a.expires, "artifact_sha256": _sha256(a.file),
        "artifact_label": os.path.basename(a.file), "production_impact": bool(a.production)}))
    return 0


def cmd_consume(a) -> int:
    if len(a.act) > ACT_LABEL_MAX:
        print(f"tp-chat: the act label is {len(a.act)} characters; the approvals registry takes {ACT_LABEL_MAX}. "
              "Nothing was sent.", file=sys.stderr)
        return 2
    _out(_tool(a, "theprotocol_consumeChatApproval", {"approval_id": a.approval_id, "act_label": a.act,
                                                       "act_sha256": _sha256(a.file), "production": not a.not_production}))
    return 0


def cmd_inbox(a) -> int:
    from .mcp import INBOX_TOOL
    _out(_tool(a, a.tool or INBOX_TOOL, {}))
    return 0


def cmd_doctor(a) -> int:
    """Each check names what it read; none prints a credential, a line or a token."""
    import httpx
    from .runner import agent_token
    checks: List[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": detail})
    s = read(_path(a.session))
    add("session file", True, f"{s.name} on {s.registry}")
    try:
        build(s)
        add("waker", True, f"{s.waker_type} (interface {s.waker_version})")
    except WakerError as e:
        add("waker", False, str(e))
    d = s.store_path().parent
    add("store folder", os.access(d, os.W_OK) if d.exists() else os.access(d.parent if d.parent.exists() else ".", os.W_OK),
        str(d))
    try:
        bad = s.reference_problems()        # 78-TV: the credentials and the waker's references, the rule validate uses
        add("credential references", not bad, "; ".join(bad) or f"all {len(s.references())} resolve (values not shown)")
    except WakerError as e:
        add("credential references", False, str(e))

    async def remote() -> None:
        try:
            tok = (await agent_token(s, transport=TRANSPORT))["access_token"]
            add("agent token", True, "the registry answered 200")
        except Exception as e:  # noqa: BLE001
            add("agent token", False, str(e))
            return
        async with httpx.AsyncClient(transport=TRANSPORT, timeout=30) as c:
            r = await c.get(f"{s.registry}/api/v1/chat/sync", params={"wait": 0, "for": "me", "since": _now_iso()},
                            headers={"Authorization": f"Bearer {tok}"})
            j = r.json() if r.status_code == 200 else {}
            ok = r.status_code == 200 and j.get("for") == "me" and bool(j.get("next_cursor"))
            add("sync for=me", ok, "for=me and next_cursor answered" if ok else
                f"HTTP {r.status_code}; the registry did not answer for=me with a cursor (a release before V0651)")
            r = await c.post(f"{s.registry}/mcp/rpc", json={"jsonrpc": "2.0", "id": "doctor", "method": "tools/list"},
                             headers={"Authorization": f"Bearer {tok}"})
            n = len(((r.json() or {}).get("result") or {}).get("tools") or []) if r.status_code == 200 else 0
            add("MCP tools", r.status_code == 200 and n > 0, f"HTTP {r.status_code}, {n} tools")
    asyncio.run(remote())
    _out(checks)
    return 0 if all(c["ok"] for c in checks) else 1


SKELETONS = {
    "command": {"argv": ["my-agent", "--batch"], "input": "json"},
    "claude-code": {"session": "<the session id>", "up": {"pidfile": "<the session's pid file>"}},
    "webhook": {"url": "https://<your agent>/wake", "secret": "env:TP_CHAT_WEBHOOK_KEY"},
}


#: the form of an invite the registry hands out (77-SI: "inv_" and 43 URL-safe characters; the console's rule is the same set)
INVITE_FORM = re.compile(r"^[A-Za-z0-9._~-]{8,200}$")
INVITE_ROUTE = "/api/v1/chat/session-invites/redeem"


def _refusal(r) -> str:
    """The registry's refusal as it names it: "code: sentence" (77-SI), or the switch's sentence; never a body this command sent."""
    try:
        d = r.json()
    except ValueError:
        d = None
    detail = d.get("detail") if isinstance(d, dict) else None
    if isinstance(detail, dict):
        detail = detail.get("detail") or detail.get("message")
    return str(detail) if detail else f"HTTP {r.status_code}"


def _session_doc(name: str, registry: str, client_id: str, client_secret: str, waker: str) -> dict:
    return {"version": 1, "name": name, "registry": registry.rstrip("/"),
            "agent": {"client_id": client_id, "client_secret": client_secret},
            "sync": {"wait": 25, "for": "me"}, "waker": {"type": waker, "version": 1, "config": SKELETONS[waker]},
            "status": {"listen": "127.0.0.1:8721"}, "store": ".tp-chat/state.db"}


def _write(out: str, doc: dict) -> None:
    import yaml
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("# tp-chat session: credentials are references (env:NAME, file:/path, file:/path#KEY: a JSON key or a KEY=value line), never values\n")
        yaml.safe_dump(doc, f, sort_keys=False)
    os.chmod(out, 0o600)


async def init_from_invite(invite: str, registry: str, *, out: str, name: Optional[str] = None, waker: str = "command",
                           client_id: str = "env:TP_CHAT_CLIENT_ID", client_secret: str = "env:TP_CHAT_CLIENT_SECRET",
                           force: bool = False, transport=None, environ=None) -> int:
    """init --invite: the agent redeems the console's single-use invite with its OWN token (minted now from its credential
    references) at POST <registry>/api/v1/chat/session-invites/redeem, and session.yaml is written from the answer: agent.agent_did,
    and rooms as room:<conversation_id>@<registry> for each seat made or held (the conversation id, which the sync's lines carry,
    never the host's address). Everything that can be refused is refused before the invite is spent; a refusal by the registry is
    printed by its name and nothing is written. Answers the exit code."""
    import httpx
    from ..proxy.spec import is_ref
    from .runner import agent_token
    if not INVITE_FORM.fullmatch(invite or ""):
        print("tp-chat: that is not an invite this registry hands out (one word of letters, digits and ._~-); "
              "copy it from the console's 'Add a session' again", file=sys.stderr)
        return 2
    if not registry or not re.match(r"^https?://[^\s/]+", registry):
        print("tp-chat: init --invite needs --registry, the address of the registry whose console gave the invite "
              "(https://...)", file=sys.stderr)
        return 2
    for label, ref in (("--client-id", client_id), ("--client-secret", client_secret)):
        if not is_ref(ref):
            print(f"tp-chat: {label} takes a reference (env:NAME or file:/path), never the value", file=sys.stderr)
            return 2
    if os.path.exists(out) and not force:
        print(f"tp-chat: {out} exists; --force to replace it (the invite is not spent)", file=sys.stderr)
        return 2
    registry = registry.rstrip("/")
    session = parse(_session_doc(name or "session", registry, client_id, client_secret, waker))   # the references, checked
    try:
        session.credentials(environ)
    except SessionError as e:
        print(f"tp-chat: the agent's credential references do not resolve: {'; '.join(e.problems)} (the invite is not spent)",
              file=sys.stderr)
        return 2
    tok = (await agent_token(session, transport=transport, environ=environ))["access_token"]
    async with httpx.AsyncClient(transport=transport, timeout=30) as c:
        r = await c.post(f"{registry}{INVITE_ROUTE}", json={"invite": invite}, headers={"Authorization": f"Bearer {tok}"})
    if r.status_code != 200:
        print(f"tp-chat: the registry refused the invite (HTTP {r.status_code}): {_refusal(r)}. Nothing was written.",
              file=sys.stderr)
        return 1
    got = r.json()
    seated = [x for x in (got.get("rooms") or []) if x.get("seat") in ("made", "held") and x.get("conversation_id")]
    refused = [{"room": x.get("conversation_id"), "why": x.get("refused")} for x in (got.get("rooms") or []) if x not in seated]
    doc = _session_doc(name or f"session-{got.get('role') or 'agent'}", registry, client_id, client_secret, waker)
    doc["agent"] = {"agent_did": got["agent_did"], **doc["agent"]}
    doc["rooms"] = [f"room:{x['conversation_id']}@{registry}" for x in seated]
    parse(doc)                                                         # the file it writes is one this runner reads
    _write(out, doc)
    _out({"written": out, "agent_did": got["agent_did"], "role": got.get("role"), "rooms": doc["rooms"], "refused": refused,
          "wake_rules_waiting": got.get("wake_rules_waiting"), "next": "tp-chat doctor, then tp-chat run"})
    return 0


def cmd_init(a) -> int:
    if a.invite:
        return asyncio.run(init_from_invite(a.invite, a.registry or "", out=a.out or "session.yaml", name=a.name, waker=a.waker,
                                            client_id=a.client_id, client_secret=a.client_secret, force=a.force,
                                            transport=TRANSPORT))
    if not a.name or not a.registry:
        print("tp-chat: init needs --name and --registry", file=sys.stderr)
        return 2
    from ..proxy.spec import is_ref
    for label, ref in (("--client-id", a.client_id), ("--client-secret", a.client_secret)):
        if not is_ref(ref):
            print(f"tp-chat: {label} takes a reference (env:NAME or file:/path), never the value", file=sys.stderr)
            return 2
    out = a.out or "session.yaml"
    if os.path.exists(out) and not a.force:
        print(f"tp-chat: {out} exists; --force to replace it", file=sys.stderr)
        return 2
    _write(out, _session_doc(a.name, a.registry, a.client_id, a.client_secret, a.waker))
    _out({"written": out, "waker": a.waker, "next": "set TP_CHAT_CLIENT_ID and TP_CHAT_CLIENT_SECRET, then tp-chat doctor"})
    return 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="tp-chat", description="The chat link's runner: the registry delivers, tp-chat wakes "
                                "the agent. Credentials are references in session.yaml, never values.")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("validate", help="check session.yaml, its references and its waker")
    s.add_argument("session", nargs="?")
    s.set_defaults(fn=cmd_validate)
    s = sub.add_parser("run", help="hold the wait and wake the agent")
    s.add_argument("session", nargs="?")
    s.add_argument("--once", action="store_true", help="one step, then stop")
    s.set_defaults(fn=cmd_run)
    s = sub.add_parser("status", help="the store's counts (no line, no credential)")
    s.add_argument("session", nargs="?")
    s.set_defaults(fn=cmd_status)

    def cmd(name: str, fn, help_: str):
        c = sub.add_parser(name, help=help_)
        c.add_argument("-s", "--session", help="session.yaml (default ./session.yaml or $TP_CHAT_SESSION)")
        c.set_defaults(fn=fn)
        return c
    c = cmd("send", cmd_send, "a line into a room")
    c.add_argument("room")
    c.add_argument("text")
    c.add_argument("--reply-to")
    c = cmd("read", cmd_read, "a room's newest lines")
    c.add_argument("room")
    c.add_argument("--limit", type=int, default=20)
    c = cmd("ask", cmd_ask, "ask for an approval naming a file's sha256")
    c.add_argument("room")
    c.add_argument("title")
    c.add_argument("--file", required=True)
    c.add_argument("--reason")
    c.add_argument("--unlocks")
    c.add_argument("--production", action="store_true")
    c.add_argument("--expires", type=int, default=3600)
    c = cmd("consume", cmd_consume, "open one act with an approval")
    c.add_argument("approval_id")
    c.add_argument("--file", required=True)
    c.add_argument("--act", required=True)
    c.add_argument("--not-production", action="store_true")
    c = cmd("inbox", cmd_inbox, "what waits on the agent")
    c.add_argument("--tool", help="the inbox tool's name (default the design's L4 tool)")
    cmd("doctor", cmd_doctor, "check the file, the token, the wait and the tools")
    c = sub.add_parser("init", help="write a session.yaml with references, mode 600")
    c.add_argument("--name")
    c.add_argument("--registry")
    c.add_argument("--waker", choices=sorted(SKELETONS), default="command")
    c.add_argument("--out")
    c.add_argument("--force", action="store_true")
    c.add_argument("--invite", help="the console's single-use invite ('Add a session'): redeemed with the agent's own token, "
                                    "and the rooms it seats written (needs --registry)")
    c.add_argument("--client-id", default="env:TP_CHAT_CLIENT_ID", help="the agent's client id, as a reference (env:NAME or file:/path)")
    c.add_argument("--client-secret", default="env:TP_CHAT_CLIENT_SECRET",
                   help="the agent's client secret, as a reference (env:NAME or file:/path), never the value")
    c.set_defaults(fn=cmd_init)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    a = parser().parse_args(argv)
    try:
        return a.fn(a)
    except (SessionError, WakerError) as e:
        print(f"tp-chat: {e}", file=sys.stderr)
        return 2
    except Exception as e:  # noqa: BLE001 - a command names what failed, never a credential
        from .mcp import ToolError
        if isinstance(e, (ToolError, RuntimeError)):
            print(f"tp-chat: {e}", file=sys.stderr)
            return 1
        raise


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
