"""V0679 79-TH: the MCP tester reaches a frame's registry over HTTP, never through docker exec.

The tester's calls to a registry were `docker exec <container> sh -c "curl ... http://localhost:8000/..."`: a login, an MCP
call, a REST read, all of them HTTP to the registry inside that container. A frame shaped like production holds no Docker
socket, so against such a frame every one of them failed and the suites measured nothing (measured: the lifecycle sweep listed
0 tools, the federation suite skipped all 594). The same command now runs HERE, in the registry the tester runs in,
with the registry's address in place of `http://localhost:8000` (and a bare URL quoted, below). Its output (curl's body and its
status marker) is exactly what the callers already parse.

The address of a registry container, first that answers:
  1. API_TEST_HTTP_BASES, a JSON object {container: base URL}, when the frame's operator names one;
  2. the registry the tester runs in (the name resolves to an address of this machine): http://localhost:8000 itself, so the call
     stays the loopback call the exec made (loopback is the registry's internal lane, which its rate limits exempt);
  3. the container's own name when it resolves from here (a registry on a network this one shares): http://<name>:8000;
  4. this frame's manifest (GET /api/v1/public/registry-config, `self` and `peers[]`): the registry whose key is the container's
     slug (cloud-op-<slug>-registry, <slug>-registry), at its console address (https). Inside a sandbox container an operator's
     host name resolves to its federation sidecar on the identity network, which serves only federation routes on 8443 (login,
     MCP and /health answer 404 there, measured), so the console address is reached through the edge that serves the consoles:
     API_TEST_HTTP_EDGE, else this container's default-route gateway (curl --resolve <host>:443:<edge>; measured 200 for login and
     tools/list on both sandbox operators and Sandbox Beta).
  Nothing found: the call is not made, and its answer says why.

Only a command that is plainly an HTTP call to the registry takes this road: `sh -c` whose pipeline is curl (optionally fed by
echo and base64) to http://localhost:8000, with no other command, substitution or redirection (but output discarded to /dev/null).
The URL is single-quoted when a caller left it bare: a bare `?a=1&b=2` was split by the shell at `&` (curl sent to the background
with `?a=1` only, `b=2` an assignment), so through the exec those calls only ever sent their first query parameter (measured: the
lifecycle sweep's audit-log lookup never sent its since_hours and limit). Here they send the query they were written to send. Anything else (psql, reading a
file, python in the container) is the caller's: it still needs docker exec, and where there is no socket it is refused with
that sentence (multiframe_helpers.exec_in_container), never run here and never reported as a success.
"""
from __future__ import annotations

import json
import os
import re
import socket
import struct
import subprocess
import time
import urllib.request
from typing import Dict, Optional, Tuple

DOCKER_SOCKET = "/var/run/docker.sock"
LOCAL = "http://localhost:8000"
BASES_ENV = "API_TEST_HTTP_BASES"
EDGE_ENV = "API_TEST_HTTP_EDGE"
MANIFEST = "http://localhost:8000/api/v1/public/registry-config"
NOT_RUN_RC = -1            # what an exec that could not run has always answered (the callers read rc != 0 as a failure)
TIMEOUT_RC = 124           # the road's own timeout, as timeout(1) and the diagnostics probe name it
_CACHE_S = 60.0

_ALLOWED_HEADS = {"curl", "echo", "base64"}
_cache: Dict[str, Tuple[float, Optional[str], str]] = {}
_manifest: Dict[str, object] = {"at": 0.0, "doc": None}


def docker_socket_present() -> bool:
    return os.path.exists(DOCKER_SOCKET)


def _unquoted(script: str) -> str:
    """The script with its quoted strings emptied: what is left is the shell's own syntax."""
    return re.sub(r"'[^']*'|\"(?:\\.|[^\"\\])*\"", "''", script)


# a bare URL ends where the shell ends a word: never at a query's `&name=`, always at ; | < > ( ) ` $, a space or a lone `&`/`&&`
_BARE_URL = re.compile(r"(?<!['\"])(http://localhost:8000(?:[^\s'\"`;|<>()$&]|&(?=[A-Za-z0-9_%.-]))*)")
_DISCARD = re.compile(r"\s*(?:[12]?>\s*/dev/null|2>&1)(?=\s|$)")


def registry_http_script(args) -> Optional[str]:
    """The `sh -c` script (its registry URL quoted) when `args` is plainly an HTTP call to the registry in the container, else None."""
    if not (isinstance(args, (list, tuple)) and len(args) == 3 and args[0] == "sh" and args[1] == "-c" and isinstance(args[2], str)):
        return None
    script = _BARE_URL.sub(lambda m: "'" + m.group(1) + "'", args[2])
    if LOCAL not in script:
        return None
    bare = _DISCARD.sub("", _unquoted(script))
    if re.search(r"[;&`<>]|\$\(|\|\|", bare):
        return None
    segments = [s.strip() for s in bare.split("|")]
    heads = [s.split()[0] if s.split() else "" for s in segments]
    if not heads or heads[-1] != "curl" or any(h not in _ALLOWED_HEADS for h in heads):
        return None
    return script


def default_gateway() -> Optional[str]:
    """This container's default-route gateway (the host, where the edge that serves the consoles listens)."""
    try:
        for line in open("/proc/net/route").read().splitlines()[1:]:
            f = line.split()
            if len(f) > 3 and f[1] == "00000000" and int(f[3], 16) & 2:
                return socket.inet_ntoa(struct.pack("<L", int(f[2], 16)))
    except (OSError, ValueError):
        pass
    return None


def edge_address() -> Optional[str]:
    return (os.getenv(EDGE_ENV) or "").strip() or default_gateway()


def _explicit_bases() -> Dict[str, str]:
    raw = (os.getenv(BASES_ENV) or "").strip()
    if not raw:
        return {}
    try:
        d = json.loads(raw)
    except ValueError:
        return {}
    return {str(k): str(v).rstrip("/") for k, v in d.items()} if isinstance(d, dict) else {}


def _resolves(name: str) -> bool:
    try:
        return bool(socket.getaddrinfo(name, 8000))
    except (socket.gaierror, OSError, UnicodeError):
        return False


def _is_this_machine(name: str) -> bool:
    """True when `name` resolves to an address of this machine: the kernel routes to its own address from that same address."""
    try:
        addrs = {a[4][0] for a in socket.getaddrinfo(name, 8000, socket.AF_INET)}
    except (socket.gaierror, OSError, UnicodeError):
        return False
    for ip in addrs:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect((ip, 9))
                if s.getsockname()[0] == ip:
                    return True
        except OSError:
            continue
    return False


def slug_of(container: str) -> str:
    """cloud-op-<slug>-registry and <slug>-registry -> <slug>; anything else unchanged."""
    m = re.match(r"^cloud-op-(.+)-registry$", container) or re.match(r"^(.+)-registry$", container)
    return m.group(1) if m else container


def _manifest_doc() -> Optional[dict]:
    now = time.monotonic()
    if _manifest["doc"] is not None and now - float(_manifest["at"]) < _CACHE_S:
        return _manifest["doc"]  # type: ignore[return-value]
    try:
        with urllib.request.urlopen(MANIFEST, timeout=10) as r:
            doc = json.loads(r.read() or b"{}")
    except Exception:  # noqa: BLE001 - an unreadable manifest is "no road from it", said by the caller
        doc = None
    _manifest.update(at=now, doc=doc)
    return doc


def manifest_console(slug: str, doc: Optional[dict]) -> Optional[str]:
    """The console address of the manifest's registry named `slug` (by key, or by name), or None."""
    if not isinstance(doc, dict):
        return None
    entries = [doc.get("self")] + list(doc.get("peers") or [])
    s = slug.lower()
    for e in entries:
        if not isinstance(e, dict):
            continue
        if s in (str(e.get("key") or "").lower(), str(e.get("name") or "").lower()):
            url = e.get("console_url") or e.get("public_url")
            return str(url).rstrip("/") if url else None
    return None


def registry_base(container: str) -> Tuple[Optional[str], str]:
    """(the registry's base URL, how it was found) or (None, the sentence of why there is none)."""
    hit = _cache.get(container)
    if hit and time.monotonic() - hit[0] < _CACHE_S:
        return hit[1], hit[2]
    explicit = _explicit_bases().get(container)
    if explicit:
        found: Tuple[Optional[str], str] = (explicit, f"{BASES_ENV}")
    elif _is_this_machine(container):
        found = (LOCAL, "this registry itself, on loopback as the exec was")
    elif _resolves(container):
        found = (f"http://{container}:8000", "its name, on a network this registry shares")
    else:
        slug = slug_of(container)
        url = manifest_console(slug, _manifest_doc())
        if url:
            found = (url, f"this frame's manifest ({slug}), through the edge")
        else:
            found = (None, f"no HTTP road to {container}: its name does not resolve from this registry, and this frame's manifest "
                           f"(public/registry-config) names no registry {slug!r}; {BASES_ENV} can name its address")
    _cache[container] = (time.monotonic(), found[0], found[1])
    return found


def rewrite(script: str, base: str, edge: Optional[str]) -> str:
    """The script aimed at `base`; an https base on a named host is reached through the edge (curl --resolve)."""
    out = script.replace(LOCAL, base)
    m = re.match(r"^https://([^/:]+)(?::(\d+))?$", base)
    if m and edge:
        host, port = m.group(1), m.group(2) or "443"
        out = re.sub(r"(^|\|\s*)curl ", lambda k: f"{k.group(1)}curl --resolve {host}:{port}:{edge} ", out)
    return out


def run(container: str, args, timeout: int = 30) -> Optional[Tuple[int, str, int]]:
    """(rc, output, milliseconds) of the call over HTTP, or None when `args` is not an HTTP call to the registry (the caller's then)."""
    script = registry_http_script(args)
    if script is None:
        return None
    base, how = registry_base(container)
    if base is None:
        return NOT_RUN_RC, how, 0
    cmd = script if base == LOCAL else rewrite(script, base, edge_address() if base.startswith("https://") else None)
    budget = max(int(timeout or 0), 5) + 10
    t = time.monotonic()
    try:
        p = subprocess.run(["sh", "-c", cmd], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=budget)
        rc, out = p.returncode, (p.stdout or b"").decode(errors="replace")
    except subprocess.TimeoutExpired:
        rc, out = TIMEOUT_RC, f"the HTTP call to {container} ({base}) did not finish in {budget} s"
    return rc, out, int((time.monotonic() - t) * 1000)


def no_exec_sentence(container: str, args) -> str:
    """Why a command that needs docker exec was not run on a registry without a Docker socket."""
    what = (args[2] if isinstance(args, (list, tuple)) and len(args) == 3 and args[:2] in (["sh", "-c"], ("sh", "-c"))
            else " ".join(str(a) for a in (args or [])))
    first = (str(what).split() or ["?"])[0]
    if "curl" in str(what) and LOCAL in str(what):
        return (f"not run: a curl call to {container} with shell syntax the HTTP road does not run here (a redirection, a second "
                f"command or a substitution), and this registry holds no Docker socket to run it in the container")
    return (f"not run: `{first} ...` in {container} needs docker exec, and this registry holds no Docker socket "
            f"(a frame shaped like production); only HTTP calls to a registry take the HTTP road")
