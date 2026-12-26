"""87-TS (V0687): what anyone can read on the public side of each network, measured in every run.

  events        GET <public base>/api/v1/public/eventstore-recent?limit=500 on each network, with no login and no certificate. The page says YES only for
                what it read: the status, how many events the ring held, how many name the other network, and how many of THIS run's transfer ids
                stand in it (the ring is the newest few hundred events, so an id that has left it is no sign of "no"; the count is shown, never a verdict).
  swarm_flows   the table that holds the projection of a payment both networks took part in. A row of it can be read by anyone only if some route
                reads it: every file of the running registry's routers/, mcp/ and main.py is searched for the table's name, in both networks' containers.
                No file = no route = NO. A file = YES, named, and the page says which.

The same code reads both networks; nothing here writes."""
import json
import re
import subprocess
import urllib.request

RING_PATH = "/api/v1/public/eventstore-recent?limit=500"
TABLE = "swarm_flows"
SOURCE_PATHS = ("/app/src/agentvault_registry/routers", "/app/src/agentvault_registry/mcp", "/app/src/agentvault_registry/main.py")
_TRANSFER_ID = re.compile(r'"transfer_id"\s*:\s*"([0-9a-fA-F\-]{8,})"')


def fetch(url, timeout=25):
    """(status, parsed JSON or None, words) of a plain GET, no credentials of any kind."""
    req = urllib.request.Request(url, headers={"User-Agent": "treaty-suite-public-read/1", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read(8_000_000)
            status = r.status
    except urllib.error.HTTPError as e:
        return e.code, None, f"HTTP {e.code}"
    except Exception as e:  # noqa: BLE001
        return "ERR", None, f"{type(e).__name__}: {e}"[:160]
    try:
        return status, json.loads(body), ""
    except ValueError:
        return status, None, "the answer is not JSON"


def events_of(doc):
    if isinstance(doc, list):
        return doc
    if isinstance(doc, dict):
        if isinstance(doc.get("events"), list):
            return doc["events"]
        for v in doc.values():
            if isinstance(v, list):
                return v
    return []


def ring_row(network, base, other_needles, ids_sought, fetcher=fetch):
    url = base.rstrip("/") + RING_PATH
    status, doc, words = fetcher(url)
    row = {"network": network, "url": url, "status": status, "words": words, "count": 0, "naming_the_other": 0, "ids_found": 0, "ids_sought": len(ids_sought)}
    if status != 200 or doc is None:
        return row
    evs = events_of(doc)
    texts = [json.dumps(e, default=str).lower() for e in evs]
    needles = [n.lower() for n in other_needles if n]
    row["count"] = len(evs)
    row["naming_the_other"] = sum(1 for t in texts if any(n in t for n in needles))
    row["ids_found"] = sum(1 for i in ids_sought if any(i.lower() in t for t in texts))
    return row


def transfer_ids(console):
    """The transfer ids of the payment rows of the run's console record (what the page can look for in a ring)."""
    out = []
    for r in (console or {}).get("results") or []:
        d = r.get("responseData") or {}
        if d.get("kind") == "row" and str(d.get("id", "")).startswith("payment/"):
            out += _TRANSFER_ID.findall(str(d.get("got") or ""))
    return sorted(set(out))


def swarm_row(prefix, runner=subprocess.run):
    """{container, files, measured, why}: the files of the running registry that name the table, by a read-only grep inside its container."""
    cmd = ["docker", "exec", f"{prefix}-registry", "grep", "-rl", TABLE, *SOURCE_PATHS]
    try:
        r = runner(cmd, capture_output=True, text=True, timeout=60)
    except Exception as e:  # noqa: BLE001
        return {"container": f"{prefix}-registry", "files": [], "measured": False, "why": f"{type(e).__name__}: {e}"[:160]}
    files = sorted(x.strip() for x in (r.stdout or "").splitlines() if x.strip())
    if r.returncode == 0 and files:
        return {"container": f"{prefix}-registry", "files": files, "measured": True, "why": ""}
    if r.returncode == 1 and not files:
        return {"container": f"{prefix}-registry", "files": [], "measured": True, "why": ""}
    return {"container": f"{prefix}-registry", "files": [], "measured": False, "why": f"grep exit {r.returncode}: {(r.stderr or '')[:120]}"}


def judge_swarm(rows):
    """{readable, why, measured}: YES when a route file names the table on either network, NO when none does on both, not measured otherwise."""
    if not rows or not all(r["measured"] for r in rows):
        return {"readable": None, "measured": False, "why": "the registry's source could not be searched: " + "; ".join(r["why"] for r in rows if not r["measured"])}
    files = sorted({f.rsplit("/", 1)[-1] + f" in {r['container']}" for r in rows for f in r["files"]})
    if files:
        return {"readable": True, "measured": True, "why": "these files of routers/, mcp/ or main.py name the table: " + ", ".join(files)}
    return {"readable": False, "measured": True,
            "why": f"no file of routers/, mcp/ or main.py of the running registry names the table, searched in {', '.join(r['container'] for r in rows)}: no route reads it"}


def collect(a_prefix, b_prefix, a_public, b_public, a_needle, b_needle, console, fetcher=fetch, runner=subprocess.run):
    ids = transfer_ids(console)
    return {"events": [ring_row(a_prefix, a_public, [b_needle], ids, fetcher), ring_row(b_prefix, b_public, [a_needle], ids, fetcher)],
            "swarm_rows": [swarm_row(a_prefix, runner), swarm_row(b_prefix, runner)],
            "swarm_flows": {}}


def finish(doc):
    doc["swarm_flows"] = judge_swarm(doc["swarm_rows"])
    return doc
