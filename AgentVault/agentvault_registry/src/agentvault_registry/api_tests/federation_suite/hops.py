"""V0674 74-TB (Guild gwo_baf489de5a39f40d5d5db497; V0673's pair proof, second run): which hop of a federation call was slow.

`error_401_has_rfc7807_fields` took 23 to 26 s on its 20 s budget, and once its adminRequest gave no status after 52 s, while the
same 401 answers in 0.04 s asked directly. A federation call crosses five hops and the suite saw only their sum:

    the docker daemon (exec create, then exec start, then exec inspect)  ->  the command in the container (curl)
      ->  the MCP server (auth, its audit row)  ->  the registry route it calls (here its admin throttle, which takes Redis)
      ->  the database

This module keeps what each call spent in the first two (the exec's phases are measured where the exec runs,
api_tests/multiframe_helpers.py), and when a call takes SLOW_CALL_SEC or more it probes the rest ONCE, right then, each probe a
single curl inside the registry container with its own time: the process (/health, no database), the route (a garbage bearer on a
non-admin route: the app's stack and token decode), the admin throttle (the same bearer on an admin route: it adds the throttle's
Redis calls), the MCP server (tools/list with the client's own JWT) and the database (a one-row read). The verdict names what read
slow; it never says WHY (a probe may report what it observed and what it could not distinguish): when nothing reads slow
afterwards it says so, because that cannot tell a one-off from a path only that call takes.

Pure (explain, parse_probe_lines, the script) apart from probe_hops, which runs the script through exec_in_container.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# A federation call that takes this long gets its hops probed (an idle pair answers in well under a second).
SLOW_CALL_SEC = 8.0
# A phase or a probe at or over this is named as slow.
SLOW_HOP_MS = 2000
# The probes run in one exec; the whole set is bounded (a hung daemon must not hold the test past its own budget twice).
PROBE_SET_BOUND_SEC = 25.0
CURL_BOUND_SEC = 10

# probe name -> (hop it measures, what it asks)
PROBE_HOPS = {
    "exec": ("docker daemon", "a no-op exec (create, start, inspect)"),
    "process": ("registry process", "GET /health (no database)"),
    "route": ("registry route", "a garbage bearer on a non-admin route (the app's stack and the token decode)"),
    "throttle": ("admin throttle (Redis)", "the same bearer on an admin route: it adds the throttle's Redis calls"),
    "mcp": ("MCP server", "tools/list with the client's own JWT (auth, no dispatch)"),
    "database": ("database", "a one-row read (GET /api/v1/agent-cards/?limit=1)"),
}


@dataclass
class CallTimes:
    """What one federation call spent, filled in by MCPClient.call (pass one in to read it back)."""
    tool: str = ""
    login_ms: int = 0        # minting the admin JWT inside this call (0 when it was cached, or warmed beforehand)
    total_ms: int = 0        # the call as the test felt it: login plus every exec
    create_ms: int = 0       # docker: exec create, summed over the call's execs
    start_ms: int = 0        # docker: exec start, which is the command running: curl, and the server it asked
    inspect_ms: int = 0      # docker: exec inspect (the exit code)
    execs: int = 0
    tries: int = 0           # exec attempts, the daemon retry included
    failed: bool = False
    # the admin throttle probe sends one more unverifiable admin request, which the throttle COUNTS (10 a minute per address, and a
    # request over the count is answered 429 in place of what the route said): only a call that itself goes through the throttle asks for it
    probe_throttle: bool = False
    slow: Optional[Dict[str, Any]] = None   # the probes and the verdict, when the call was slow

    def add_exec(self, phases: Dict[str, int]) -> None:
        self.execs += 1
        self.create_ms += int(phases.get("create_ms", 0) or 0)
        self.start_ms += int(phases.get("start_ms", 0) or 0)
        self.inspect_ms += int(phases.get("inspect_ms", 0) or 0)
        self.tries += int(phases.get("tries", 0) or 0)

    def to_dict(self) -> Dict[str, Any]:
        d = {"tool": self.tool, "total_ms": self.total_ms, "login_ms": self.login_ms, "create_ms": self.create_ms,
             "start_ms": self.start_ms, "inspect_ms": self.inspect_ms, "execs": self.execs, "tries": self.tries}
        if self.failed:
            d["failed"] = True
        if self.slow:
            d["slow"] = self.slow
        return d


@dataclass
class Probe:
    name: str
    ms: Optional[int]        # None: the probe could not be read (the exec or the curl failed)
    status: str = ""         # the HTTP code curl reported, '' when none
    note: str = ""


def _s(ms: int) -> str:
    """Seconds with a decimal from one second up; whole milliseconds below it (a 38 ms probe is not "0.0 s")."""
    return f"{ms} ms" if ms < 1000 else f"{ms / 1000:.1f} s"


def probe_script(jwt: Optional[str], rpc_path: str, throttle: bool = False) -> str:
    """One `sh -c` script: a curl per probe, each printing `<name> <http code> <time_total>`. The MCP probe is left out
    when the client holds no JWT (its minting may be the slow hop itself), the throttle probe unless the call asked for it."""
    w = "-sS -o /dev/null -m %d" % CURL_BOUND_SEC
    base = "http://localhost:8000"
    lines = [
        f"curl {w} -w 'process %{{http_code}} %{{time_total}}\\n' {base}/health || echo 'process 000 -1'",
        f"curl {w} -w 'route %{{http_code}} %{{time_total}}\\n' -H 'Authorization: Bearer garbage.not.real' "
        f"{base}/api/v1/developers/me || echo 'route 000 -1'",
        f"curl {w} -w 'database %{{http_code}} %{{time_total}}\\n' '{base}/api/v1/agent-cards/?limit=1' || echo 'database 000 -1'",
    ]
    if throttle:
        lines.append(
            f"curl {w} -w 'throttle %{{http_code}} %{{time_total}}\\n' -H 'Authorization: Bearer garbage.not.real' "
            f"{base}/api/v1/admin/dashboard || echo 'throttle 000 -1'")
    if jwt and rpc_path:
        lines.append(
            f"curl {w} -w 'mcp %{{http_code}} %{{time_total}}\\n' -X POST -H 'Content-Type: application/json' "
            f"-H 'Authorization: Bearer {jwt}' --data '{{\"jsonrpc\":\"2.0\",\"method\":\"tools/list\",\"id\":1}}' "
            f"{base}{rpc_path} || echo 'mcp 000 -1'")
    return "; ".join(lines)


def parse_probe_lines(out: str) -> List[Probe]:
    """The script's lines back into probes. A line that does not parse is dropped (never invented); time_total -1 is a curl that failed."""
    probes: List[Probe] = []
    for line in (out or "").splitlines():
        parts = line.strip().split()
        if len(parts) != 3 or parts[0] not in PROBE_HOPS:
            continue
        name, code, t = parts
        try:
            secs = float(t)
        except ValueError:
            continue
        if secs < 0:
            probes.append(Probe(name, None, "" if code == "000" else code, "curl failed or timed out"))
        else:
            probes.append(Probe(name, int(secs * 1000), code))
    return probes


def explain(call: CallTimes, probes: List[Probe]) -> str:
    """The verdict for a slow call: what read slow in the call's own phases, then what read slow in the probes. Says what was
    observed and what could not be told apart; never why."""
    named: List[str] = []
    daemon = call.create_ms + call.inspect_ms
    if daemon >= SLOW_HOP_MS:
        named.append(f"docker daemon: exec create {_s(call.create_ms)} and inspect {_s(call.inspect_ms)} of the call's {_s(call.total_ms)}")
    if call.start_ms >= SLOW_HOP_MS:
        named.append(f"the command inside the container ran {_s(call.start_ms)} (curl and the server it asked)")
    if call.login_ms >= SLOW_HOP_MS:
        named.append(f"minting the admin JWT took {_s(call.login_ms)} (a login, inside this call)")
    if call.tries > max(call.execs, 1):
        named.append(f"the exec was asked {call.tries} times for {call.execs} call(s) (the daemon failed one)")
    for p in probes:
        hop = PROBE_HOPS.get(p.name, (p.name, ""))[0]
        if p.ms is None:
            named.append(f"{hop}: its probe could not be read afterwards ({p.note or 'no answer'})")
        elif p.ms >= SLOW_HOP_MS:
            named.append(f"{hop} read {_s(p.ms)} afterwards")
    seen = ", ".join(f"{PROBE_HOPS.get(p.name, (p.name,))[0]} {'n/a' if p.ms is None else _s(p.ms)}" for p in probes)
    if not named:
        return (f"the call took {_s(call.total_ms)} and no hop read slow afterwards ({seen or 'no probe ran'}): "
                "that cannot tell a one-off from a path only this call takes")
    return f"the call took {_s(call.total_ms)}; slow: " + "; ".join(named) + (f" [probes: {seen}]" if seen else "")


async def probe_hops(spec_container: str, jwt: Optional[str], rpc_path: str, exec_fn, throttle: bool = False) -> List[Probe]:
    """Run the probe script once and the no-op exec beside it. `exec_fn(container, argv, timeout)` is exec_in_container (passed in, so a
    test can plant a slow hop). Bounded by PROBE_SET_BOUND_SEC; a probe that cannot be read is a Probe with ms None."""
    import time

    async def _noop() -> Probe:
        t = time.monotonic()
        rc, _ = await asyncio.to_thread(exec_fn, spec_container, ["true"], 15)
        return Probe("exec", int((time.monotonic() - t) * 1000) if rc == 0 else None, "", "" if rc == 0 else f"exec rc={rc}")

    async def _curls() -> List[Probe]:
        rc, out = await asyncio.to_thread(exec_fn, spec_container, ["sh", "-c", probe_script(jwt, rpc_path, throttle)], 30)
        got = parse_probe_lines(out) if rc == 0 else []
        have = {p.name for p in got}
        want = ["process", "route", "database"] + (["throttle"] if throttle else []) + (["mcp"] if jwt and rpc_path else [])
        return got + [Probe(n, None, "", "no line from the probe script") for n in want if n not in have]

    try:
        results = await asyncio.wait_for(asyncio.gather(_noop(), _curls(), return_exceptions=True), PROBE_SET_BOUND_SEC)
    except asyncio.TimeoutError:
        return [Probe(n, None, "", f"the probe set took over {PROBE_SET_BOUND_SEC:.0f} s")
                for n in PROBE_HOPS if (n != "mcp" or jwt) and (n != "throttle" or throttle)]
    out_probes: List[Probe] = []
    if isinstance(results[0], Probe):
        out_probes.append(results[0])
    else:
        out_probes.append(Probe("exec", None, "", f"{type(results[0]).__name__}"))
    if isinstance(results[1], list):
        out_probes.extend(results[1])
    return out_probes
