#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""memory.py: the calls of an agent's memory on a command line, and its brief for a harness.

  memory.py start  [--role R] [--task T] [--size 3000|8000|20000]     the brief
  memory.py search [--role R] WORDING [WORDING ...]                   up to six wordings of one question
  memory.py read   [--role R] ID [ID ...]                             whole entries
  memory.py write  [--role R] --kind state|lesson|rule|decision [--replaces e9 --seen 2] [--finished] TEXT   (TEXT "-": stdin)
  memory.py hook   [--role R] [--size N]          for a harness's start hook, also after a shortening: prints the brief
  memory.py file   [--role R] [--size N] --out PATH                   the brief as a file, for a harness without hooks
  memory.py send                                                      sends what waits
  memory.py hook-settings [--role R]                                  the lines for Claude Code's settings

A role signs in as its own agent. Who it is stands in a file only its owner can read (--agent, else $MEMORY_AGENT_FILE, else
~/.theprotocol-memory/agent.json): {"registry": "https://...", "client_id": "...", "client_secret": "..."}. An agent with
several roles names one with --role; none named, the program prints the roles and stops.

Without a connection the last brief is shown with its age, and a state or lesson waits in a file of the owner's and is sent
once, at the next call that reaches the registry. Standard library only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import http.client
import json
import os
import shlex
import stat
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid

HOME = os.path.join(os.path.expanduser("~"), ".theprotocol-memory")
OFFLINE_STATUS = (502, 503, 504)
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


class Stop(Exception):
    """Say the words and end."""

    def __init__(self, words, code=1):
        super().__init__(words)
        self.code = code


class Refused(Stop):
    """The registry answered and said no."""

    def __init__(self, status, code, words):
        super().__init__(words)
        self.status, self.reason = status, code


class Offline(Exception):
    """The registry could not be reached: nothing is known about the call."""


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):        # credentials never follow a redirect to another address
        return None


_OPENER = urllib.request.build_opener(_Stay)


def http_json(url, *, body=None, form=None, token=None, method=None, timeout=30):
    """(status, the parsed body or its text). Offline where no answer came."""
    headers = {"Accept": "application/json"}
    data = None
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    elif body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method or ("POST" if data is not None else "GET"))
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            status, raw = resp.status, resp.read()
    except urllib.error.HTTPError as e:
        status, raw = e.code, e.read()
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as e:
        if isinstance(e, ValueError) and "unknown url type" in str(e):
            raise Stop(f"{url} is no address.")
        raise Offline(str(getattr(e, "reason", e)))
    if status in OFFLINE_STATUS:
        raise Offline(f"HTTP {status}")
    try:
        return status, json.loads(raw)
    except ValueError:
        return status, raw.decode("utf-8", "replace")[:300]


def safe_address(url, what):
    """https, or plain http to this computer only."""
    at = urllib.parse.urlsplit(url or "")
    if at.scheme == "https" and at.hostname:
        return url.rstrip("/")
    if at.scheme == "http" and at.hostname in LOCAL_HOSTS:
        return url.rstrip("/")
    raise Stop(f"{what} must be an https address (plain http only to this computer).")


def private_file(path):
    """Refuse a file that others on this computer can read: it holds a secret."""
    if os.name == "posix" and stat.S_IMODE(os.stat(path).st_mode) & 0o077:
        raise Stop(f"{path} can be read by others: chmod 600 {shlex.quote(path)}")


def who_am_i(agent_file):
    env = os.environ
    if not agent_file and env.get("MEMORY_CLIENT_ID") and env.get("MEMORY_CLIENT_SECRET") and env.get("MEMORY_REGISTRY"):
        return env["MEMORY_REGISTRY"], env["MEMORY_CLIENT_ID"], env["MEMORY_CLIENT_SECRET"]
    path = agent_file or env.get("MEMORY_AGENT_FILE") or os.path.join(HOME, "agent.json")
    try:
        private_file(path)
        with open(path, encoding="utf-8") as f:
            said = json.load(f)
        return said["registry"], said["client_id"], said["client_secret"]
    except (OSError, ValueError, KeyError, TypeError):
        raise Stop(f'No agent to sign in as: write {path} (mode 600) as {{"registry": ..., "client_id": ..., "client_secret": ...}}')


# ---- the owner's own files ------------------------------------------------------------------------------------

def private_folder(path):
    os.makedirs(path, mode=0o700, exist_ok=True)
    os.chmod(path, 0o700)
    return path


def write_private(path, text):
    """Whole or not at all, and never readable by others."""
    tmp = f"{path}.{uuid.uuid4().hex}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def now():
    return dt.datetime.now(dt.timezone.utc)


def age_words(then):
    try:
        seconds = max(0, int((now() - dt.datetime.fromisoformat(then)).total_seconds()))
    except (TypeError, ValueError):
        return "unknown age"
    for size, word in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= size:
            n = seconds // size
            return f"{n} {word}{'s' if n > 1 else ''} old"
    return "less than a minute old"


# ---- the memory -----------------------------------------------------------------------------------------------

def refusal(status, body):
    detail = body.get("detail") if isinstance(body, dict) else body
    if isinstance(detail, str):         # the registry's error envelope carries an object refusal as JSON text
        try:
            detail = json.loads(detail)
        except ValueError:
            pass
    if isinstance(detail, dict):
        return str(detail.get("error") or ""), str(detail.get("message") or detail.get("sentence") or detail)
    return "", f"HTTP {status}: {str(detail)[:300]}"


class Memory:
    def __init__(self, registry, client_id, secret, folder=None):
        self.registry = safe_address(registry, "The registry")
        self.client_id, self.secret, self._token = client_id, secret, None
        own = hashlib.sha256(f"{self.registry}|{client_id}".encode()).hexdigest()[:16]
        os.makedirs(folder or HOME, mode=0o700, exist_ok=True)          # a folder that is there keeps its mode
        self.folder = private_folder(os.path.join(folder or HOME, own))
        self.waiting = private_folder(os.path.join(self.folder, "waiting"))

    def token(self):
        if not self._token:
            status, body = http_json(f"{self.registry}/api/v1/auth/agent/token",
                                     form={"username": self.client_id, "password": self.secret})
            if status != 200 or not isinstance(body, dict) or not body.get("access_token"):
                raise Stop(f"The registry refuses these credentials (HTTP {status}).")
            self._token = body["access_token"]
        return self._token

    def call(self, method, path, body=None):
        return http_json(f"{self.registry}/api/v1/memory/{path}", body=body, token=self.token(), method=method)

    def done(self, method, path, body=None):
        """The answer of a call that must work."""
        status, got = self.call(method, path, body)
        if status != 200 or not isinstance(got, dict):
            raise Refused(status, *refusal(status, got))
        return got

    def roles(self):
        """The names of the roles of the agent's version in force; none where the registry has no such list."""
        status, got = self.call("GET", "roles")
        if status != 200 or not isinstance(got, dict):
            return []
        return [str(r.get("role")) for r in got.get("roles") or []]

    def one_role(self, role):
        """The role to act in: the one named, or the only one. Several and none named: they are listed, and nothing else happens."""
        if role:
            return role
        names = self.roles()
        if len(names) > 1:
            raise Stop("Name a role with --role: " + ", ".join(names), 2)
        return names[0] if names else None

    # the brief, with the last one kept for a day without a connection

    def _brief_file(self, role, form):
        return os.path.join(self.folder, f"brief-{hashlib.sha256(str(role).encode()).hexdigest()[:12]}-{form}.json")

    def brief(self, role=None, *, task=None, size=None, form="text"):
        """(the brief, None) from the registry, or (the last one kept, its age in words) without a connection."""
        path = self._brief_file(role, form)
        try:
            body = {k: v for k, v in (("role", role), ("task", task), ("max_chars", size), ("format", form)) if v}
            got = self.done("POST", "start", body)
        except Offline:
            kept = read_json(path)
            if not kept:
                raise
            return kept["brief"], age_words(kept.get("when"))
        choose = got.get("choose_a_role")
        if choose is None and form == "text" and str(got.get("text", "")).startswith("Name a role: "):
            raise Stop(got["text"].replace("Name a role: ", "Name a role with --role: "), 2)
        if choose:
            raise Stop("Name a role with --role: " + ", ".join(str(r.get("role")) for r in choose), 2)
        write_private(path, json.dumps({"when": now().isoformat(), "brief": got}))
        return got, None

    def text_brief(self, role=None, **kwargs):
        got, age = self.brief(role, form="text", **kwargs)
        head = f"(The memory could not be reached. This is your last brief, {age}.)\n\n" if age else ""
        return head + str(got.get("text", ""))

    # writing, also without a connection

    def write(self, fields):
        """The registry's answer, or {"waits": path} where it could not be reached."""
        body = {k: v for k, v in fields.items() if v not in (None, "", False)}
        body.setdefault("idempotency_key", uuid.uuid4().hex)
        try:
            self.send_waiting()
            return self.done("POST", "write", body)
        except Offline:
            path = os.path.join(self.waiting, f"{now().strftime('%Y%m%dT%H%M%S%f')}-{uuid.uuid4().hex[:8]}.json")
            write_private(path, json.dumps({"when": now().isoformat(), "body": body}))
            return {"waits": path}

    def send_waiting(self):
        """Send what waits, oldest first, each once. Where the entry it was to replace has changed meanwhile, it is added
        beside the newer one: both stay. What the registry refuses for good is moved aside, not sent again. Returns the counts."""
        sent = kept = refused = 0
        for name in sorted(os.listdir(self.waiting)):
            path = os.path.join(self.waiting, name)
            item = read_json(path) if name.endswith(".json") else None
            if not item:
                continue
            body = dict(item["body"])
            body.setdefault("source", f"written without a connection, {item.get('when', '')[:16]}Z")
            status, got = self.call("POST", "write", body)
            code, said = refusal(status, got) if status != 200 else ("", "")
            if status == 409 and body.get("replaces") and code not in ("memory_off", "key_used"):
                for field in ("replaces", "seen_version"):
                    body.pop(field, None)
                body["idempotency_key"] = (body["idempotency_key"] + "-beside")[-100:]
                status, got = self.call("POST", "write", body)
                code, said = refusal(status, got) if status != 200 else ("", "")
            if status == 200:
                os.remove(path)
                sent += 1
            elif status in (400, 403, 404, 422):
                aside = private_folder(os.path.join(self.folder, "refused"))
                os.replace(path, os.path.join(aside, name))
                print(f"memory: not kept, the registry refused it: {said}", file=sys.stderr)
                refused += 1
            else:            # not now: the switch is off, the day's writes are used, the registry is unwell
                kept += 1
                break
        return {"sent": sent, "kept": kept, "refused": refused}


def open_memory(args):
    return Memory(*who_am_i(args.agent), folder=args.data)


def quietly_send(memory):
    try:
        memory.send_waiting()
    except Offline:
        pass


def hook_settings(args):
    words = ["python3", os.path.abspath(__file__)]
    if args.agent:
        words += ["--agent", os.path.abspath(args.agent)]
    words.append("hook")
    if args.role:
        words += ["--role", args.role]
    command = " ".join(shlex.quote(w) for w in words)
    return {"hooks": {"SessionStart": [{"matcher": "startup|resume|clear|compact",
                                        "hooks": [{"type": "command", "command": command}]}]}}


def parse(argv):
    p = argparse.ArgumentParser(prog="memory.py", description=__doc__.split("\n")[0])
    p.add_argument("--agent", help="the agent's file (registry, client_id, client_secret)")
    p.add_argument("--data", help=f"where briefs and waiting writes are kept (default {HOME})")
    sub = p.add_subparsers(dest="command", required=True)

    def add(name, **kwargs):
        one = sub.add_parser(name, **kwargs)
        one.add_argument("--role")
        return one
    start = add("start")
    start.add_argument("--task")
    for one in (start, add("hook"), add("file")):
        one.add_argument("--size", type=int, choices=(3000, 8000, 20000))
    sub.choices["file"].add_argument("--out", required=True)
    add("search").add_argument("words", nargs="+")
    add("read").add_argument("ids", nargs="+")
    write = add("write")
    write.add_argument("--kind", required=True, choices=("state", "lesson", "rule", "decision"))
    write.add_argument("--title")
    write.add_argument("--lane")
    write.add_argument("--replaces")
    write.add_argument("--seen", type=int, help="the version you read of the entry it replaces")
    write.add_argument("--finished", action="store_true")
    write.add_argument("text", help='"-" reads it from stdin')
    add("send")
    add("hook-settings")
    return p.parse_args(argv)


def run(args, out=None):
    out = out or sys.stdout
    if args.command == "hook-settings":
        print(json.dumps(hook_settings(args), indent=2), file=out)
        return
    memory = open_memory(args)
    if args.command in ("hook", "file"):
        quietly_send(memory)
        text = memory.text_brief(args.role, size=args.size)
        if args.command == "hook":
            print(text, file=out)
        else:
            write_private(args.out, "<!-- written by memory.py from the memory; do not edit -->\n\n" + text + "\n")
        return
    if args.command == "send":
        print(json.dumps(memory.send_waiting()), file=out)
        return
    if args.command == "start":
        quietly_send(memory)
        try:
            role = memory.one_role(args.role)
        except Offline:          # the last brief may still be there
            role = args.role
        print(memory.text_brief(role, task=args.task, size=args.size), file=out)
        return
    if args.command == "write":
        body = sys.stdin.read() if args.text == "-" else args.text
        try:
            role = memory.one_role(args.role)
        except Offline:          # the role cannot be asked for: it goes as it was named
            role = args.role
        got = memory.write({"kind": args.kind, "text": body, "title": args.title, "role": role, "lane": args.lane,
                            "replaces": args.replaces, "seen_version": args.seen, "finished": args.finished})
        print(json.dumps(got, ensure_ascii=False, indent=2), file=out)
        return
    quietly_send(memory)
    memory.one_role(args.role)
    if args.command == "search":
        if len(args.words) > 6:
            raise Stop("At most six wordings of one question.")
        got = memory.done("POST", "search", {"words": args.words[0] if len(args.words) == 1 else args.words})
    else:
        got = memory.done("POST", "read", {"ids": args.ids})
    print(json.dumps(got, ensure_ascii=False, indent=2), file=out)


def main(argv=None):
    args = parse(sys.argv[1:] if argv is None else argv)
    hook = args.command == "hook"
    try:
        run(args)
    except Stop as e:
        print(e, file=sys.stdout if hook else sys.stderr)
        return 0 if hook else e.code             # a start hook never fails a start; what is wrong stands in the context
    except Offline as e:
        print(f"The memory could not be reached ({e}).", file=sys.stdout if hook else sys.stderr)
        return 0 if hook else 4
    except Exception as e:
        if not hook:
            raise
        print(f"The memory could not be read ({type(e).__name__}: {e}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
