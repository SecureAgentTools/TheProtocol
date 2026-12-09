#!/usr/bin/env python3
"""V0683 83-ST item 3: the stack check that names any PRODUCTION frame on this host whose running registry or TEG does not carry the network's production
posture (standup_driver.NETWORK_POSTURE: staking, staking rewards and AGORA distributions off, the governance weight by membership, the TEG's ledger gate and
partner rule on enforce). Read only: it reads two names from each frame's env file (FRAME_POSTURE, REGISTRY_ENVIRONMENT: is the frame a sandbox) and the
named switches from the RUNNING containers (docker inspect; the effective value is the one that decides, and EU and ASIA carry the two TEG gates inline in
their composes, so no env file could answer for them). Only the exact names of the table are read, so no other environment value is ever held or printed;
a value shown is a mode word or a boolean.

    python3 network_posture_check.py [--root /opt/theprotocol/stack] [--strict]

  PASS  frame: every switch reads as the posture says
  LACKS frame: NAME reads X (the posture says Y)        a measured frame that differs: exit 1
  NOT MEASURED frame: why                               no running container to read (a retired frame): exit 0, exit 1 with --strict
A frame is a sandbox when its env file says so (FRAME_POSTURE=sandbox or REGISTRY_ENVIRONMENT=sandbox) and is then skipped; one that says nothing is
checked (an unset environment reads production, V0682 82-S4)."""
import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("standup_driver_posture", os.path.join(HERE, "standup_driver.py"))
drv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(drv)

STATE_NAMES = ("FRAME_POSTURE", "REGISTRY_ENVIRONMENT")
_STACK_DIR = re.compile(r"^(?P<name>.+)-(?P<epoch>\d{6,})$")


def frame_name(stack_dir_basename):
    """eu-1788764190 -> eu (the container prefix); a directory that is not <name>-<epoch> is not a frame stack."""
    m = _STACK_DIR.match(stack_dir_basename)
    return m.group("name") if m else None


def read_file_names(path, names):
    """The exact names asked for from an env file, last line wins; nothing else is kept."""
    out = {}
    want = set(names)
    with open(path, encoding="utf-8", errors="replace") as h:
        for line in h:
            if "=" not in line:
                continue
            k, v = line.rstrip("\n").split("=", 1)
            if k in want:
                out[k] = v.strip().strip('"').strip("'")
    return out


def read_container_names(container, names):
    """The exact names asked for from a RUNNING container's environment, None when it cannot be read or does not run."""
    try:
        r = subprocess.run(["docker", "inspect", container, "--format", "{{.State.Running}}|{{json .Config.Env}}"],
                           capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    running, _, env_json = r.stdout.strip().partition("|")
    if running != "true":
        return None
    want = set(names)
    out = {}
    for item in json.loads(env_json or "[]"):
        k, _, v = item.partition("=")
        if k in want:
            out[k] = v
    return out


def is_sandbox(state):
    return any((state.get(k) or "").strip().lower() == "sandbox" for k in STATE_NAMES)


def judge(frame, containers):
    """containers: {"registry": {name: value} | None, "teg": {...} | None}. Returns (lacks, not_measured)."""
    lacks, nm = [], []
    for _carrier, want, where, name in drv.NETWORK_POSTURE:
        env = containers.get(where)
        if env is None:
            if f"the {where} container does not run or cannot be read" not in nm:
                nm.append(f"the {where} container does not run or cannot be read")
            continue
        got = env.get(name)
        if (got or "").strip().lower() != want:
            lacks.append((name, got if got is not None else "not set", want))
    return lacks, nm


def scan(root, read_file=None, read_container=None):
    """Every <name>-<epoch>/.env.frame-test under root. Returns a list of (frame, verdict, detail) with verdict PASS | LACKS | NOT MEASURED | SKIP."""
    read_file = read_file or read_file_names
    read_container = read_container or read_container_names
    rows = []
    for entry in sorted(os.listdir(root)):
        envf = os.path.join(root, entry, ".env.frame-test")
        name = frame_name(entry)
        if name is None or not os.path.isfile(envf):
            continue
        state = read_file(envf, STATE_NAMES)
        if is_sandbox(state):
            rows.append((name, "SKIP", "a sandbox: " + ", ".join(f"{k}={v}" for k, v in sorted(state.items()) if v)))
            continue
        names_by = {}
        for _c, _w, where, ename in drv.NETWORK_POSTURE:
            names_by.setdefault(where, []).append(ename)
        containers = {where: read_container(f"{name}-{where}", ns) for where, ns in names_by.items()}
        lacks, nm = judge(name, containers)
        if lacks:
            rows.append((name, "LACKS", "; ".join(f"{n} reads {g} (the posture says {w})" for n, g, w in lacks) + (f"; also {'; '.join(nm)}" if nm else "")))
        elif nm:
            rows.append((name, "NOT MEASURED", "; ".join(nm)))
        else:
            rows.append((name, "PASS", "every switch reads as the posture says"))
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", default="/opt/theprotocol/stack")
    ap.add_argument("--strict", action="store_true", help="a frame that could not be measured fails too")
    a = ap.parse_args(argv)
    rows = scan(a.root)
    for name, verdict, detail in rows:
        print(f"{verdict:<12} {name}: {detail}")
    bad = [r for r in rows if r[1] == "LACKS" or (a.strict and r[1] == "NOT MEASURED")]
    print(f"{len(rows)} frame stack(s) read, {sum(1 for r in rows if r[1] == 'PASS')} pass, {sum(1 for r in rows if r[1] == 'LACKS')} lack, "
          f"{sum(1 for r in rows if r[1] == 'NOT MEASURED')} not measured, {sum(1 for r in rows if r[1] == 'SKIP')} sandbox")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
