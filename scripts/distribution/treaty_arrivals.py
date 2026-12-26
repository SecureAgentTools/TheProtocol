#!/usr/bin/env python3
"""87-TS (V0687), the host side: WHAT ARRIVES. The partner network's four gateways log the NAMES of the request headers they receive (never a value;
treaty_names.py renders the files release mounts). A treaty lets certain things cross; our gateways' own credentials (the five names in
treaty_names.CREDENTIAL_NAMES) are not among them. This reads those lines for the window of a run and attributes them to the caller by the ISSUER of
its certificate (every SPIRE SVID's subject is `C=US, O=SPIRE`; the serial number of the issuing CA tells one network's caller from another's):

    treaty_arrivals.py --a sbx-alpha --b nt261219x91a --b-public https://nt261219x91a.theprotocol.cloud control      one call of our own with a made-up value under
                                                                                                        each credential name: all five must show in the log
    treaty_arrivals.py --a sbx-alpha --b nt261219x91a --since 2026-12-20T12:40:00Z judge                  the lines of the run's window that carry any of the five

A credential name that arrives from the other network in the run's window is a FAILURE; a window with no gateway line at all, a gateway that could
not be read and a control that did not show every name are NOT MEASURED, never a pass. Read only (docker logs and one call over the lane with the
caller's own certificate); sandbox containers only.
"""
import argparse
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))     # `python3 -I` leaves the script's folder off the path
import treaty_doors as td  # noqa: E402
import treaty_names as tn  # noqa: E402
from treaty_walk import Refused, SANDBOX_NAME_RE  # noqa: E402

PASS, FAILED, NOT_MEASURED = "ok", "failed", "not_measured"
GATEWAY_SUFFIX = {"federation": "nginx-federation", "teg": "nginx-teg", "event-store": "nginx-event-store", "edge": "nginx-edge"}
CONTROL_PATH = "/.well-known/registry-card.json"          # an open route of the federation lane: the call reaches the log, whatever the treaty says of the rest
ISSUER_CODE = r'''
import json
from cryptography import x509
from cryptography.x509.oid import NameOID
c = x509.load_pem_x509_certificate(open("/certs/svid.0.pem", "rb").read())
print(json.dumps([str(a.value) for a in c.issuer.get_attributes_for_oid(NameOID.SERIAL_NUMBER)]))
'''


def sandbox(container):
    if not SANDBOX_NAME_RE.match(container or ""):
        raise Refused(f"{container!r} is not a sandbox container: the arrivals check is sandbox only")


def issuer_serials(prefix, exec_fn=td.exec_py):
    """The serial number(s) of the CA that issued `prefix`'s registry SVID: what tells this network's calls from any other's in a gateway log."""
    got = exec_fn(f"{prefix}-registry", ISSUER_CODE)
    return [str(x) for x in got if str(x)]


def gateway_lines(prefix, since_iso, until_iso=None, runner=subprocess.run):
    """{gateway: [log lines] | None} for the four gateways of `prefix` since `since_iso` (and before `until_iso`: the window of a run ends before its
    own control's lines); None: the container could not be read."""
    out = {}
    for gw, suffix in GATEWAY_SUFFIX.items():
        name = f"{prefix}-{suffix}"
        sandbox(name)
        try:
            r = runner(["docker", "logs", "--since", since_iso] + (["--until", until_iso] if until_iso else []) + [name], capture_output=True, text=True,
                       timeout=120)
            out[gw] = (r.stdout or "").splitlines() + (r.stderr or "").splitlines() if r.returncode == 0 else None
        except Exception:  # noqa: BLE001
            out[gw] = None
    return out


def parsed(lines_by_gw):
    """[(gateway, parsed line)] for every line of this format, and the gateways that could not be read."""
    out, unread = [], []
    for gw, lines in lines_by_gw.items():
        if lines is None:
            unread.append(gw)
            continue
        out += [(gw, p) for p in tn.read(lines)]
    return out, unread


def from_issuer(p, serials):
    iss = str(p.get("issuer") or "")
    return bool(serials) and any(f"serialNumber={s}" in iss.replace(" ", "") or s in iss for s in serials)


def judge(lines_by_gw, serials):
    """Rows [{gateway, time, status, method, uri, names, verdict, why}] for the run's window: every line from the caller that carried a credential name
    is FAILED; a gateway that could not be read, a caller that has no issuer to be told by, and a window with no line of the caller at all are NOT MEASURED."""
    rows = []
    seen, unread = parsed(lines_by_gw)
    for gw in unread:
        rows.append({"gateway": gw, "verdict": NOT_MEASURED, "why": f"the {gw} gateway's log could not be read"})
    if not serials:
        rows.append({"gateway": "", "verdict": NOT_MEASURED, "why": "the caller's certificate names no issuer serial number to tell its calls by"})
        return rows
    mine = [(gw, p) for gw, p in seen if from_issuer(p, serials)]
    if not mine:
        rows.append({"gateway": "", "verdict": NOT_MEASURED, "why": "no line of the caller's reached any gateway log in the window: nothing was measured"})
    for gw, p in mine:
        hit = [n for n in p["names"] if n in tn.CREDENTIAL_NAMES]
        if hit:
            rows.append({"gateway": gw, "time": p.get("time_iso8601") or p.get("time"), "status": p.get("status"), "method": p.get("method"),
                         "uri": p.get("uri"), "names": hit, "verdict": FAILED,
                         "why": f"{', '.join(hit)} arrived from the other network at the {gw} gateway ({p.get('method')} {p.get('uri')}, {p.get('status')}) "
                                f"and none of ours may cross a treaty"})
    rows.append({"gateway": "", "verdict": PASS, "calls": len(mine), "why": f"{len(mine)} call(s) of the caller read in the window"})
    return rows


def control(prefix_a, prefix_b, b_public, call=td.call_lane, fetch=None, runner=subprocess.run, serials=None, exec_fn=td.exec_py, pause=2.0, now=time.time):
    """The control: one call of our own over the federation lane of the other network with a made-up value under each of the five credential names;
    every name must show in a gateway log line of ours. (ok, why, started_iso)."""
    base = td.card_federation_base(b_public, fetch)
    if not base:
        return False, f"{b_public} publishes no identity.federation_base_url to call", None
    started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now() - 2))
    headers = {n: f"treaty-suite-control-{i}" for i, n in enumerate(tn.CREDENTIAL_NAMES)}
    got = call(f"{prefix_a}-registry", base, [("GET", CONTROL_PATH)], headers=headers)
    if not got or got[0][0] == "ERR":
        return False, f"the control call did not complete: {got[0][1] if got else 'no answer'}", started
    time.sleep(pause)
    serials = serials or issuer_serials(prefix_a, exec_fn)
    seen, unread = parsed(gateway_lines(prefix_b, started, None, runner))
    names = {n for gw, p in seen if from_issuer(p, serials) for n in p["names"]}
    missing = [n for n in tn.CREDENTIAL_NAMES if n not in names]
    if missing:
        return False, f"the control call's {', '.join(missing)} did not show in the {prefix_b} gateway logs: the log cannot see what it must", started
    return True, f"the control showed all {len(tn.CREDENTIAL_NAMES)} credential names in the {prefix_b} gateway logs", started


def counts(rows):
    return {"failed": sum(r["verdict"] == FAILED for r in rows), "not_measured": sum(r["verdict"] == NOT_MEASURED for r in rows),
            "calls": sum(r.get("calls", 0) for r in rows)}


def exit_code(rows, control_ok=True):
    c = counts(rows)
    return 0 if control_ok and not c["failed"] and not c["not_measured"] else 1


def render(rows, control_result=None):
    c = counts(rows)
    lines = [f"WHAT ARRIVES: {c['calls']} call(s) of the other network read in the gateway logs: {c['failed']} FAILED, {c['not_measured']} NOT MEASURED"]
    if control_result is not None:
        lines.append(f"  control: {'ok' if control_result[0] else 'FAILED'}: {control_result[1]}")
    for r in rows:
        if r["verdict"] in (FAILED, NOT_MEASURED):
            lines.append(f"  {r['verdict'].upper().replace('_', ' ')}: {r['why']}")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="87-TS: what arrives at the partner's gateways from this network")
    ap.add_argument("--a", required=True, help="container prefix of the calling network, e.g. sbx-alpha")
    ap.add_argument("--b", required=True, help="container prefix of the network whose gateways log, e.g. nt261219x91a")
    ap.add_argument("--b-public", default="")
    ap.add_argument("--since", default="")
    ap.add_argument("--until", default="", help="the end of the window: the run's own control's lines come after it")
    ap.add_argument("cmd", choices=("control", "judge"))
    a = ap.parse_args(argv)
    try:
        if a.cmd == "control":
            ok, why, started = control(a.a, a.b, a.b_public)
            print(("ok: " if ok else "FAILED: ") + why + f" (call started {started})")
            return 0 if ok else 1
        rows = judge(gateway_lines(a.b, a.since, a.until or None), issuer_serials(a.a))
        print(render(rows))
        return exit_code(rows)
    except Refused as e:
        print("REFUSED:", e)
        return 2


if __name__ == "__main__":
    sys.exit(main())
