"""The three wakers tp-chat ships (V0677 77-LR2), interface version 1.

  command      starts any command-line agent with the wake on its input (JSON, or the lines as text). A session needed only
               sometimes need not stay alive. Its argv is never given a credential: a secret it needs is an env entry
               whose value is a reference (env:NAME, file:/path), read at the wake and passed in its environment, which
               otherwise holds only PATH, HOME, LANG and what `inherit_env` names (never the runner's own credentials).
  claude-code  where the session is up (its socket answers, or its pid lives), the peer message: `peer_command` with the
               lines on its input; else a resumed run: `resume_command` (default `claude --resume {session} --print`) with
               the lines on its input. The stop and resume hooks shrink to one question: is the runner up.
  webhook      a signed POST of the wake: X-TP-Chat-Timestamp, X-TP-Chat-Wake-Id, X-TP-Chat-Signature
               (v1=HMAC-SHA256 of "<timestamp>.<body>" with the secret the config names by reference). https only, except
               to a loopback host; no redirect is followed. Its receiver checks the caller with `verify` below.

Every waker raises Retry when the agent was not reached; the wake is offered again under the same id, which each passes
on (TP_CHAT_WAKE_ID in the environment, X-TP-Chat-Wake-Id on a webhook) so the agent can tell a repeat from a new wake.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import socket
import time
from typing import Any, Dict, List, Mapping, Optional
from urllib.parse import urlsplit

from ..proxy.spec import is_ref
from .wakers import Retry, Wake, Waker

_BASE_ENV = ("PATH", "HOME", "LANG", "LC_ALL", "TZ")
_LOOPBACK = {"localhost", "127.0.0.1", "::1", "[::1]"}


def _argv_problems(argv: Any, key: str) -> List[str]:
    if not isinstance(argv, list) or not argv or not all(isinstance(x, str) and x for x in argv):
        return [f"{key} is a list of words (no shell)"]
    if any(is_ref(x) for x in argv):
        return [f"{key} carries a reference: a credential goes in env, never on the command line"]
    return []


def _env_problems(env: Any) -> List[str]:
    if env is None:
        return []
    if not isinstance(env, Mapping) or not all(isinstance(k, str) and isinstance(v, str) for k, v in env.items()):
        return ["env maps names to text"]
    return []


def _env_references(config: Mapping[str, Any]) -> Dict[str, str]:
    """78-TV: the env values a wake resolves (_child_env), by their config path."""
    env = config.get("env") or {}
    return {f"env.{k}": v for k, v in env.items() if isinstance(v, str) and is_ref(v)} if isinstance(env, Mapping) else {}


def _child_env(waker: Waker, wake: Wake, extra: Optional[Mapping[str, str]], inherit: Any) -> Dict[str, str]:
    env = {k: os.environ[k] for k in _BASE_ENV if k in os.environ}
    for k in (inherit or []):
        if isinstance(k, str) and k in os.environ:
            env[k] = os.environ[k]
    for k, v in (extra or {}).items():
        env[k] = waker.session.resolve(v) if is_ref(v) else v
    env.update({"TP_CHAT_WAKE_ID": wake.wake_id, "TP_CHAT_SESSION": wake.session,
                "TP_CHAT_AGENT_DID": wake.agent_did or "", "TP_CHAT_LINES": str(len(wake.lines))})
    return env


async def _run(argv: List[str], data: bytes, env: Dict[str, str], timeout: float, cwd: Optional[str]) -> int:
    try:
        p = await asyncio.create_subprocess_exec(*argv, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.DEVNULL,
                                                 stderr=asyncio.subprocess.DEVNULL, env=env, cwd=cwd)
    except OSError as e:
        raise Retry(f"{argv[0]} could not start: {e.strerror or e}")
    try:
        await asyncio.wait_for(p.communicate(data), timeout=timeout)
    except asyncio.TimeoutError:
        p.kill()
        await p.wait()
        raise Retry(f"{argv[0]} did not finish within {timeout:.0f} s")
    return p.returncode


class CommandWaker(Waker):
    name = "command"

    @classmethod
    def references(cls, config: Mapping[str, Any]) -> Dict[str, str]:
        return _env_references(config)

    @classmethod
    def problems(cls, config: Mapping[str, Any]) -> List[str]:
        out = _argv_problems(config.get("argv"), "argv") + _env_problems(config.get("env"))
        if config.get("input", "json") not in ("json", "text"):
            out.append("input is json or text")
        return out

    async def wake(self, wake: Wake) -> None:
        c = self.config
        data = (wake.json() if c.get("input", "json") == "json" else wake.text()).encode()
        rc = await _run(list(c["argv"]), data, _child_env(self, wake, c.get("env"), c.get("inherit_env")),
                        float(c.get("timeout", 600)), c.get("cwd"))
        if rc != 0:
            raise Retry(f"{c['argv'][0]} exited {rc}")


def _socket_answers(path: str, timeout: float = 1.0) -> bool:
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(path)
        return True
    except OSError:
        return False


def _pid_lives(pidfile: str) -> bool:
    try:
        pid = int(open(pidfile, encoding="utf-8").read().strip())
        os.kill(pid, 0)
        return True
    except (OSError, ValueError):
        return False


class ClaudeCodeWaker(Waker):
    name = "claude-code"

    @classmethod
    def references(cls, config: Mapping[str, Any]) -> Dict[str, str]:
        return _env_references(config)
    DEFAULT_RESUME = ["claude", "--resume", "{session}", "--print"]

    @classmethod
    def problems(cls, config: Mapping[str, Any]) -> List[str]:
        out = []
        if not isinstance(config.get("session"), str) or not config.get("session"):
            out.append("session names the Claude Code session to wake")
        up = config.get("up") or {}
        if not isinstance(up, Mapping) or (up and not (up.get("socket") or up.get("pidfile"))):
            out.append("up is {socket: path} or {pidfile: path}")
        if config.get("peer_command") is not None:
            out += _argv_problems(config.get("peer_command"), "peer_command")
        if config.get("resume_command") is not None:
            out += _argv_problems(config.get("resume_command"), "resume_command")
        return out + _env_problems(config.get("env"))

    def is_up(self) -> bool:
        up = self.config.get("up") or {}
        if up.get("socket"):
            return _socket_answers(up["socket"])
        if up.get("pidfile"):
            return _pid_lives(up["pidfile"])
        return False

    def _argv(self, key: str, default: Optional[List[str]]) -> Optional[List[str]]:
        argv = self.config.get(key) or default
        return [w.replace("{session}", self.config["session"]) for w in argv] if argv else None

    async def wake(self, wake: Wake) -> None:
        peer = self._argv("peer_command", None)
        argv = peer if (peer and self.is_up()) else self._argv("resume_command", self.DEFAULT_RESUME)
        env = _child_env(self, wake, self.config.get("env"), self.config.get("inherit_env"))
        rc = await _run(argv, wake.text().encode(), env, float(self.config.get("timeout", 900)), self.config.get("cwd"))
        if rc != 0:
            raise Retry(f"{argv[0]} exited {rc}")


def sign(secret: str, timestamp: int, body: bytes) -> str:
    return "v1=" + hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()


def verify(secret: str, timestamp: Any, body: bytes, signature: str, *, tolerance: int = 300,
           now: Optional[float] = None) -> bool:
    """For the receiver of a webhook wake: True only for a signature made with `secret` over this body, within
    `tolerance` seconds of now (a replayed old wake is refused)."""
    try:
        ts = int(timestamp)
    except (TypeError, ValueError):
        return False
    if abs((time.time() if now is None else now) - ts) > tolerance:
        return False
    return hmac.compare_digest(sign(secret, ts, body), str(signature or ""))


class WebhookWaker(Waker):
    name = "webhook"

    @classmethod
    def references(cls, config: Mapping[str, Any]) -> Dict[str, str]:
        secret = config.get("secret")
        return {"secret": secret} if is_ref(secret) else {}
    transport = None   # an httpx transport, for tests only

    @classmethod
    def problems(cls, config: Mapping[str, Any]) -> List[str]:
        out = []
        url = config.get("url")
        parts = urlsplit(url) if isinstance(url, str) else None
        if not parts or parts.scheme not in ("http", "https") or not parts.hostname:
            out.append("url is the receiver's https address")
        elif parts.scheme == "http" and parts.hostname not in _LOOPBACK:
            out.append("url must be https (plain http only to a loopback host)")
        if not is_ref(config.get("secret")):
            out.append("secret names the signing key by reference (env:NAME or file:/path)")
        headers = config.get("headers") or {}
        if not isinstance(headers, Mapping) or any(k.lower() in ("authorization", "cookie") for k in headers):
            out.append("headers carry no credential (the signature is the authentication)")
        return out

    async def wake(self, wake: Wake) -> None:
        import httpx
        body = wake.json().encode()
        ts = int(time.time())
        secret = self.session.resolve(self.config["secret"])
        headers = {"Content-Type": "application/json", "X-TP-Chat-Timestamp": str(ts), "X-TP-Chat-Wake-Id": wake.wake_id,
                   "X-TP-Chat-Signature": sign(secret, ts, body), **dict(self.config.get("headers") or {})}
        try:
            async with httpx.AsyncClient(timeout=float(self.config.get("timeout", 10)), follow_redirects=False,
                                         transport=self.transport) as c:
                r = await c.post(self.config["url"], content=body, headers=headers)
        except httpx.HTTPError as e:
            raise Retry(f"the webhook was not reached: {type(e).__name__}")
        if not 200 <= r.status_code < 300:
            raise Retry(f"the webhook answered HTTP {r.status_code}")
