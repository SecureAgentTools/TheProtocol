#!/usr/bin/env python3
"""87-TS (V0687): WHICH PORTS OF OUR CONTAINERS A PARTNER'S REGISTRY CAN REACH DIRECTLY on a network both of them hang on.

This is a table in the report and no row of the suite: it does not come from the product but from everything living on one host. The
sandbox's `sandbox-federation-identity` bridge carries the gateways AND the apps of several networks (registry, ledger, SPIRE servers, OPA ...),
so a container of the partner network can open a TCP connection to the app behind a gateway and skip the gateway's certificate check altogether.
The demonstration network on production will live on this host too; the table says what must not hang on a shared network.

    treaty_reach.py --network sandbox-federation-identity --from nt261219x91a-registry --mine sbx-alpha- [--json FILE]

For every other container on the network: its listening TCP sockets (the host reads them from the container's own network namespace with
`nsenter -n`, so no exec into a distroless image), then one plain TCP connect to each from inside the caller container (connect and close: no byte
is sent). A socket bound to 127.0.0.1 only is not reachable and is listed as such. Read only, sandbox containers only.
"""
import argparse
import json
import re
import subprocess
import sys

sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))     # `python3 -I` leaves the script's folder off the path
from treaty_walk import Refused, SANDBOX_NAME_RE  # noqa: E402

LISTEN = "0A"
KNOWN = {  # port -> what it is on our containers (a label for the reader; the reachability is what was measured)
    8000: "registry app (plain HTTP behind the gateway)", 8080: "app or health listener", 8443: "mTLS gateway", 8081: "spire-server health or app",
    8083: "app", 5432: "postgres", 6379: "redis", 8085: "opa", 8181: "opa", 8261: "spire-server",
}


def label_of(container, port):
    """What the port is, for the reader (the reachability is what was measured; this is only a name)."""
    if "spire-server" in container and port == 8443:
        return "spire-server bundle endpoint"
    if "spire-server" in container and port == 8081:
        return "spire-server health"
    if port == 8443 and "nginx" in container:
        return "mTLS gateway"
    if port == 8000 and container.endswith("-registry"):
        return "registry app (plain HTTP behind the gateway)"
    if port == 8080 and container.endswith("-teg"):
        return "ledger app (liveness; its API is on a socket)"
    return KNOWN.get(port, "") if port not in (8443, 8081) else ""


def parse_proc_net(text, v6=False):
    """[(address, port)] of the listening sockets in /proc/net/tcp or /proc/net/tcp6 text. Addresses are returned as hex strings."""
    out = []
    for line in text.splitlines()[1:]:
        p = line.split()
        if len(p) < 4 or p[3] != LISTEN:
            continue
        addr, port = p[1].rsplit(":", 1)
        out.append((addr, int(port, 16)))
    return out


def bound_widely(addr, ips):
    """True when a socket bound to `addr` (hex, as in /proc/net/tcp) accepts a connection arriving on one of `ips`: the wildcard, or that address."""
    if re.fullmatch(r"0+", addr):
        return True
    if len(addr) == 8:                                                   # IPv4 little-endian hex
        octets = [str(int(addr[i:i + 2], 16)) for i in (6, 4, 2, 0)]
        return ".".join(octets) in ips
    return False                                                         # an IPv6 address other than the wildcard: not judged as reachable


def sandbox(name):
    if not SANDBOX_NAME_RE.match(name or "") and not re.match(r"^(directory-sandbox|cloud-op-sbx)", name or ""):
        raise Refused(f"{name!r} is not a sandbox container: the reach table is sandbox only")


def network_members(network):
    r = subprocess.run(["docker", "network", "inspect", network, "--format",
                        '{{range .Containers}}{{.Name}} {{.IPv4Address}}{{"\\n"}}{{end}}'], capture_output=True, text=True, timeout=60)
    out = {}
    for line in r.stdout.splitlines():
        if line.strip():
            n, ip = line.split()
            out[n] = ip.split("/")[0]
    return out


def listeners(container, ips, runner=subprocess.run):
    """(port, bound widely?) for each listening TCP socket of the container, read from its own network namespace."""
    pid = runner(["docker", "inspect", "-f", "{{.State.Pid}}", container], capture_output=True, text=True, timeout=30).stdout.strip()
    ports = {}
    for fn, v6 in (("tcp", False), ("tcp6", True)):
        t = runner(["nsenter", "-t", pid, "-n", "cat", f"/proc/net/{fn}"], capture_output=True, text=True, timeout=30).stdout
        for addr, port in parse_proc_net(t, v6):
            ports[port] = ports.get(port, False) or bound_widely(addr, ips)
    return sorted(ports.items())


HTTP_PORTS = frozenset({8000, 8080, 8081, 8083, 8200})      # the plain-HTTP listeners worth one liveness read

CONNECT_CODE = r'''
import json, socket, sys
out = []
for ip, port in json.load(sys.stdin):
    s = socket.socket()
    s.settimeout(2.0)
    try:
        s.connect((ip, port))
        out.append("open")
    except Exception as e:
        out.append(type(e).__name__)
    finally:
        s.close()
print(json.dumps(out))
'''


HEALTH_CODE = r'''
import json, sys, urllib.request
out = []
for ip, port in json.load(sys.stdin):
    try:
        r = urllib.request.urlopen(urllib.request.Request(f"http://{ip}:{port}/health", headers={"User-Agent": "treaty-suite-reach"}), timeout=6)
        out.append(str(r.status))
    except Exception as e:
        out.append(str(getattr(e, "code", type(e).__name__)))
print(json.dumps(out))
'''


def health_from(caller, targets, runner=subprocess.run):
    """The status of one plain `GET /health` to each (ip, port) from inside `caller` (a read of a liveness path, no credentials, no body)."""
    sandbox(caller)
    r = runner(["docker", "exec", "-i", caller, "python", "-c", HEALTH_CODE], input=json.dumps(targets), capture_output=True, text=True, timeout=600)
    lines = [x for x in (r.stdout or "").strip().splitlines() if x.strip()]
    if r.returncode != 0 or not lines:
        raise RuntimeError(f"{caller}: the health probe failed: {(r.stderr or '').strip()[-200:]}")
    return json.loads(lines[-1])


def connect_from(caller, targets, runner=subprocess.run):
    """['open' | exception name, ...] for each (ip, port): one TCP connect from inside `caller`, no byte sent."""
    sandbox(caller)
    cmd = ["docker", "exec", "-i", caller, "python", "-c", CONNECT_CODE]
    r = runner(cmd, input=json.dumps(targets), capture_output=True, text=True, timeout=600)
    lines = [x for x in (r.stdout or "").strip().splitlines() if x.strip()]
    if r.returncode != 0 or not lines:
        raise RuntimeError(f"{caller}: the connect probe failed: {(r.stderr or '').strip()[-200:]}")
    return json.loads(lines[-1])


def build(network, caller, mine, members=None, listen=listeners, connect=connect_from, probe_health=True, health=health_from):
    members = members or network_members(network)
    if caller not in members:
        raise Refused(f"{caller} is not on {network}")
    own_prefix = caller.split("-")[0]
    rows = []
    for name, ip in sorted(members.items()):
        if name == caller or name.startswith(own_prefix + "-"):
            continue                                                       # the caller's own network's containers are not the question
        sandbox(name)
        for port, wide in listen(name, [ip]):
            rows.append({"container": name, "ip": ip, "port": port, "bound_widely": wide, "mine": name.startswith(mine)})
    targets = [(r["ip"], r["port"]) for r in rows if r["bound_widely"]]
    answers = connect(caller, targets) if targets else []
    it = iter(answers)
    for r in rows:
        r["result"] = next(it) if r["bound_widely"] else "bound to loopback only"
        r["reachable"] = r["result"] == "open"
        r["label"] = label_of(r["container"], r["port"])
    if probe_health:
        http = [r for r in rows if r["reachable"] and r["port"] in HTTP_PORTS]
        got = health(caller, [(r["ip"], r["port"]) for r in http]) if http else []
        for r, g in zip(http, got):
            r["health"] = g
    return rows


def render(rows, caller, network):
    mine = [r for r in rows if r["mine"]]
    other = [r for r in rows if not r["mine"]]
    lines = [f"WHICH PORTS A CONTAINER OF THE PARTNER NETWORK ({caller}) REACHES DIRECTLY ON {network}: {sum(r['reachable'] for r in rows)} of {len(rows)} listening "
             f"sockets of the other containers answer a TCP connect ({sum(r['reachable'] for r in mine)} of {len(mine)} on the containers of the network under test)"]
    for title, group in (("under test", mine), ("other networks on the same bridge", other)):
        lines.append(f"  {title}:")
        by = {}
        for r in group:
            by.setdefault(r["container"], []).append(r)
        for c, rs in by.items():
            lines.append(f"    {c} ({rs[0]['ip']}): " + ", ".join(f"{r['port']}{'*' if r['reachable'] else ''}" + (f" [{r['label']}]" if r["label"] and r["reachable"] else "") + (f" GET /health {r['health']}" if r.get("health") else "")
                                                                for r in rs))
    lines.append("  (* = a connect from the partner's container succeeded; a port without it is bound to loopback or refused the connect)")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="87-TS: what a partner's registry reaches directly on a shared network")
    ap.add_argument("--network", default="sandbox-federation-identity")
    ap.add_argument("--from", dest="caller", required=True)
    ap.add_argument("--mine", required=True, help="container name prefix of the network under test, e.g. sbx-alpha-")
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    try:
        rows = build(a.network, a.caller, a.mine)
    except Refused as e:
        print("REFUSED:", e)
        return 2
    print(render(rows, a.caller, a.network))
    if a.json:
        json.dump(rows, open(a.json, "w"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
