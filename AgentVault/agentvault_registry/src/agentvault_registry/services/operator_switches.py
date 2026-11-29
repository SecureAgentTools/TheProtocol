"""V0674 74-OS: the operator switch list, and everything that reads or writes it.

One file, `config/operator_switches.json`, says which switches an operator carries (key, value, the release that added it) per
profile. Two things use it, and they use THIS module, so they cannot differ:

  * the operator provisioner (services/cloud_provisioner._write_operator_posture) writes the profile named in
    OPERATOR_SWITCH_PROFILE into a new operator's .env.operator. Unset writes nothing: the provisioner is byte-inert until a
    roll names the profile on the registry that provisions (a typo is refused before anything is written);
  * the roll scripts run this file on the host (`python3 -I operator_switches.py ... apply`), with a copy of this module and
    of the list read out of the image being rolled. `check` fails a roll script whose `*_env` helper sets a switch the list does
    not carry, and `compare` reads an operator's env against the list, names only.

STANDARD LIBRARY ONLY, on purpose: a roll script runs it outside the registry's environment (a test pins the imports).

A switch's value is a plain word. The list never holds a secret: a secret-shaped name or a value with a quote, a space, a `$`,
a `#` or a newline is refused by `validate`, so a line it writes is safe in a compose env_file.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, FrozenSet, List, Optional, TextIO

PROFILE_ENV = "OPERATOR_SWITCH_PROFILE"
FILE_ENV = "OPERATOR_SWITCHES_FILE"
SCHEMA = 1

_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
_VALUE_RE = re.compile(r"^[A-Za-z0-9_.:/-]+$")
_RELEASE_RE = re.compile(r"^V\d{4}$")
_SECRET_RE = re.compile(r"(SECRET|PASSWORD|PASSWD|PRIVATE|CREDENTIAL|TOKEN|APIKEY|(^|_)KEY($|_))")
_COMMENT_TAIL = re.compile(r"\s+#.*$")


class SwitchListError(ValueError):
    """The list is unreadable or invalid, or a profile it does not name was asked for."""


class ApplyRefused(RuntimeError):
    """An env file carries a switch with another value (or twice): the roll looks first, it never overrides."""


# ── the list ─────────────────────────────────────────────────────────────────────────────────────────────────────

def default_path() -> str:
    """OPERATOR_SWITCHES_FILE, else `config/` beside `src/` (in the image /app/config, in a checkout agentvault_registry/config)."""
    env = (os.environ.get(FILE_ENV) or "").strip()
    if env:
        return env
    try:
        here = Path(__file__).resolve().parents[3] / "config" / "operator_switches.json"
        if here.exists():
            return str(here)
    except IndexError:
        pass
    return "/app/config/operator_switches.json"


def validate(doc: dict) -> List[str]:
    """Every problem with a list, as sentences (an empty list is a valid list)."""
    p: List[str] = []
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        return [f"schema must be {SCHEMA}"]
    profiles = doc.get("profiles")
    if not isinstance(profiles, dict) or not profiles:
        return ["profiles must name at least one profile"]
    for name, body in profiles.items():
        if not re.match(r"^[a-z][a-z0-9-]*$", name):
            p.append(f"profile {name!r}: the name is lowercase words with hyphens")
        if not isinstance(body, dict) or not str(body.get("about", "")).strip():
            p.append(f"profile {name!r}: it needs an 'about' sentence")
    retired = {r.get("key") for r in doc.get("retired", []) if isinstance(r, dict)}
    seen: set = set()
    for i, s in enumerate(doc.get("switches", [])):
        where = f"switch #{i} {s.get('key') if isinstance(s, dict) else s!r}"
        if not isinstance(s, dict):
            p.append(f"{where}: not an object"); continue
        key, value = s.get("key"), s.get("value")
        if not isinstance(key, str) or not _KEY_RE.match(key):
            p.append(f"{where}: the key must be uppercase letters, digits and underscores (a lowercase key is refused)")
            continue
        if _SECRET_RE.search(key):
            p.append(f"{where}: the name looks like a secret; the list holds plain switches only")
        if not isinstance(value, str) or not _VALUE_RE.match(value):
            p.append(f"{where}: the value must be a plain word (letters, digits, _ . : / -), no space, quote, $, #, ; or newline")
        if not _RELEASE_RE.match(str(s.get("added", ""))):
            p.append(f"{where}: 'added' must be a release such as V0674")
        if not str(s.get("note", "")).strip():
            p.append(f"{where}: it needs a note")
        for old in s.get("supersedes", []) or []:
            if not isinstance(old, str) or not _VALUE_RE.match(old):
                p.append(f"{where}: 'supersedes' holds plain values only")
        if key in retired:
            p.append(f"{where}: the key is also listed as retired")
        profs = s.get("profiles")
        if not isinstance(profs, list) or not profs:
            p.append(f"{where}: it names no profile"); continue
        for prof in profs:
            if prof not in profiles:
                p.append(f"{where}: the profile {prof!r} is not declared")
            elif (key, prof) in seen:
                p.append(f"{where}: {key} is set twice for the profile {prof}")
            seen.add((key, prof))
    for i, d in enumerate(doc.get("derived", [])):
        where = f"derived #{i} {d.get('key') if isinstance(d, dict) else d!r}"
        if not isinstance(d, dict) or not isinstance(d.get("key"), str) or not _KEY_RE.match(d["key"]):
            p.append(f"{where}: the key must be uppercase letters, digits and underscores"); continue
        if "value" in d:
            p.append(f"{where}: a derived switch carries no value (it is read from the node)")
        if not str(d.get("derived", "")).strip():
            p.append(f"{where}: it needs to say what it is derived from")
        if _SECRET_RE.search(d["key"]):
            p.append(f"{where}: the name looks like a secret")
        for prof in d.get("profiles", []):
            if prof not in profiles:
                p.append(f"{where}: the profile {prof!r} is not declared")
    for i, r in enumerate(doc.get("retired", [])):
        where = f"retired #{i} {r.get('key') if isinstance(r, dict) else r!r}"
        if not isinstance(r, dict) or not isinstance(r.get("key"), str) or not _KEY_RE.match(r["key"]):
            p.append(f"{where}: the key must be uppercase letters, digits and underscores"); continue
        if not _RELEASE_RE.match(str(r.get("retired_in", ""))):
            p.append(f"{where}: 'retired_in' must be a release such as V0674")
        if not str(r.get("note", "")).strip():
            p.append(f"{where}: it needs a note")
    return p


def load(path: Optional[str] = None) -> dict:
    """The list, validated. A missing or invalid list raises SwitchListError naming every problem."""
    path = path or default_path()
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError) as e:
        raise SwitchListError(f"the operator switch list {path} cannot be read: {e}") from e
    problems = validate(doc)
    if problems:
        raise SwitchListError("the operator switch list is invalid: " + "; ".join(problems))
    return doc


def _doc(doc: Optional[dict]) -> dict:
    return doc if doc is not None else load()


def profile_names(doc: Optional[dict] = None) -> List[str]:
    return list(_doc(doc)["profiles"])


def switches_for(profile: str, doc: Optional[dict] = None) -> List[dict]:
    """The entries a profile carries, in the list's order."""
    d = _doc(doc)
    if profile not in d["profiles"]:
        raise SwitchListError(f"the profile {profile!r} is not in the list (it has: {', '.join(d['profiles'])})")
    return [s for s in d["switches"] if profile in s["profiles"]]


def lines_for(profile: str, doc: Optional[dict] = None) -> List[str]:
    return [f"{s['key']}={s['value']}" for s in switches_for(profile, doc)]


def owned_keys(profile: str, doc: Optional[dict] = None) -> FrozenSet[str]:
    return frozenset(s["key"] for s in switches_for(profile, doc))


def retired_keys(doc: Optional[dict] = None) -> FrozenSet[str]:
    return frozenset(r["key"] for r in _doc(doc).get("retired", []))


def derived_keys(doc: Optional[dict] = None) -> FrozenSet[str]:
    return frozenset(r["key"] for r in _doc(doc).get("derived", []))


def known_keys(doc: Optional[dict] = None) -> FrozenSet[str]:
    d = _doc(doc)
    return frozenset(s["key"] for s in d["switches"]) | derived_keys(d) | retired_keys(d)


def named_profile(env: Optional[Dict[str, str]] = None, doc: Optional[dict] = None) -> Optional[str]:
    """The profile this registry provisions operators with, or None (unset or blank: the list writes nothing).

    A name the list does not carry raises, naming the profiles it has: an operator born without its switches because of a
    typo is the failure this list exists to end, and it must refuse before anything is written."""
    raw = ((env if env is not None else os.environ).get(PROFILE_ENV) or "").strip()
    if not raw:
        return None
    d = _doc(doc)
    if raw not in d["profiles"]:
        raise SwitchListError(f"{PROFILE_ENV}={raw!r} is not a profile of the operator switch list (it has: {', '.join(d['profiles'])})")
    return raw


# ── the provisioner side ─────────────────────────────────────────────────────────────────────────────────────────

def write_switches(f: TextIO, profile: str, doc: Optional[dict] = None) -> List[str]:
    """Write the profile's lines to an env-file handle (the provisioner's `_EnvSink`); the keys written, in order."""
    d = _doc(doc)
    entries = switches_for(profile, d)
    f.write(f"\n# Operator switch list (config/operator_switches.json), profile {profile}: what the roll scripts apply, so a new operator is born with it\n")
    for s in entries:
        f.write(f"{s['key']}={s['value']}\n")
    return [s["key"] for s in entries]


# ── the roll side ────────────────────────────────────────────────────────────────────────────────────────────────

def _value_of(line: str, key: str) -> str:
    return _COMMENT_TAIL.sub("", line[len(key) + 1:]).strip()


@dataclass
class ApplyResult:
    added: List[str] = field(default_factory=list)
    replaced: List[str] = field(default_factory=list)
    unchanged: List[str] = field(default_factory=list)
    retired_present: List[str] = field(default_factory=list)
    bak: str = ""


def apply_to_env_file(path: str, profile: str, doc: Optional[dict] = None, *, bak_suffix: str) -> ApplyResult:
    """Apply the profile to an env file the way the roll helpers did, from the one list.

    A key missing is appended; a key present with the list's value stays; a key present with a value the list says it
    supersedes is replaced; a key with ANOTHER value, or set twice, refuses the whole apply (nothing is written: look first,
    never override). The refusal names the key, never the value. The file is written in place, so its mode, owner and inode
    stay; its bak (`<path>.bak-pre-<suffix>`) is the file as found, taken once."""
    d = _doc(doc)
    entries = switches_for(profile, d)
    bak = f"{path}.bak-pre-{bak_suffix}"
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    if not os.path.exists(bak):
        shutil.copy2(path, bak)
    lines = text.split("\n")
    res = ApplyResult(bak=bak)
    refused: List[str] = []
    plan: List[tuple] = []
    for s in entries:
        k, want = s["key"], s["value"]
        idx = [i for i, l in enumerate(lines) if l.startswith(k + "=")]
        if not idx:
            plan.append(("add", s, None)); continue
        if len(idx) > 1:
            refused.append(f"{k} is set {len(idx)} times"); continue
        have = _value_of(lines[idx[0]], k)
        if have == want:
            plan.append(("same", s, idx[0]))
        elif have in (s.get("supersedes") or []):
            plan.append(("replace", s, idx[0]))
        else:
            refused.append(f"{k} carries another value than the list's")
    if refused:
        raise ApplyRefused(f"{path}: refusing (look first): " + "; ".join(refused))
    tail_newline = text.endswith("\n") or text == ""
    body = lines[:-1] if text.endswith("\n") else lines
    for kind, s, i in plan:
        k = s["key"]
        if kind == "add":
            body.append(f"{k}={s['value']}"); res.added.append(k)
        elif kind == "replace":
            body[i] = f"{k}={s['value']}  # operator switch list ({s['added']})"; res.replaced.append(k)
        else:
            res.unchanged.append(k)
    new = "\n".join(body) + ("\n" if (body and (tail_newline or res.added)) else "")
    if new != text:
        with open(path, "r+", encoding="utf-8") as fh:
            fh.seek(0); fh.write(new); fh.truncate()
    # read it back: every key of the profile exactly once with the list's value
    with open(path, encoding="utf-8") as fh:
        back = fh.read().split("\n")
    for s in entries:
        k = s["key"]
        got = [_value_of(l, k) for l in back if l.startswith(k + "=")]
        if got != [s["value"]]:
            raise ApplyRefused(f"{path}: after the apply {k} does not read once with the list's value")
    present = {l.split("=", 1)[0] for l in back if "=" in l and not l.startswith("#")}
    res.retired_present = sorted(present & retired_keys(d))
    return res


@dataclass
class CompareReport:
    profile: str
    same: List[str] = field(default_factory=list)
    differs: List[str] = field(default_factory=list)
    superseded: List[str] = field(default_factory=list)
    missing: List[str] = field(default_factory=list)
    duplicated: List[str] = field(default_factory=list)
    retired_present: List[str] = field(default_factory=list)

    def render(self) -> str:
        """Names of the list's own keys only: never a value, never a key the list does not name."""
        total = len(self.same) + len(self.differs) + len(self.superseded) + len(self.missing) + len(self.duplicated)
        rows = [f"profile {self.profile}: {total} switches in the list"]
        for title, names in (("same as the list", self.same), ("present, value differs from the list", self.differs),
                             ("present at a value the list supersedes", self.superseded), ("missing", self.missing),
                             ("set twice", self.duplicated), ("retired, still present", self.retired_present)):
            rows.append(f"  {title} ({len(names)}): {', '.join(names) if names else '-'}")
        return "\n".join(rows)


def compare_env_text(env_text: str, profile: str, doc: Optional[dict] = None) -> CompareReport:
    d = _doc(doc)
    rep = CompareReport(profile=profile)
    lines = [l for l in env_text.split("\n") if l and not l.startswith("#")]
    for s in switches_for(profile, d):
        k = s["key"]
        mine = [l for l in lines if l.startswith(k + "=")]
        if not mine:
            rep.missing.append(k)
        elif len(mine) > 1:
            rep.duplicated.append(k)
        else:
            have = _value_of(mine[0], k)
            if have == s["value"]:
                rep.same.append(k)
            elif have in (s.get("supersedes") or []):
                rep.superseded.append(k)
            else:
                rep.differs.append(k)
    present = {l.split("=", 1)[0] for l in lines}
    rep.retired_present = sorted(present & retired_keys(d))
    return rep


# ── the check: a roll script that sets a switch the list does not carry ─────────────────────────────────────────

@dataclass
class Finding:
    script: str
    helper: str
    key: str
    reason: str
    line_no: int = 0


@dataclass
class CheckReport:
    script: str
    helpers: List[str] = field(default_factory=list)
    tokens_checked: int = 0
    findings: List[Finding] = field(default_factory=list)


_HELPER_DEF = re.compile(r"^([a-z][a-z0-9_]*_env)\(\)\s*\{")
_FOR_LINE = re.compile(r"\bfor\s+line\s+in\s+(.+?);\s*do\b")
_LINES_ASSIGN = re.compile(r'\bLINES="([^"]*)"')
_PRINTF = re.compile(r"""printf\s+'%s\\n'\s+"([A-Z][A-Z0-9_]*)=([^"]*)\"""")
_SED_KEY = re.compile(r"\^([A-Z][A-Z0-9_]*)=")
_SED_WORD = re.compile(r"\bsed\b")
_ONE_LINE_HELPER = re.compile(r"^[a-z][a-z0-9_]*_env\(\)\s*\{\s*([^#\s].*)\}\s*$")
_TOKEN = re.compile(r"^([A-Z][A-Z0-9_]*)=(.*)$")


def _helper_bodies(text: str):
    """(name, first line number, [(line number, line)]) for each `*_env() {` helper: the body ends at the next column-0 `}`."""
    out = []
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        m = _HELPER_DEF.match(lines[i])
        if m:
            one = _ONE_LINE_HELPER.match(lines[i])
            if one:   # `name_env() { ...; }` on one line: the body is that line, not everything up to the next column-0 brace
                out.append((m.group(1), i + 1, [(i + 1, one.group(1))]))
                i += 1
                continue
            j = i + 1
            body = []
            while j < len(lines) and not lines[j].startswith("}"):
                body.append((j + 1, lines[j])); j += 1
            out.append((m.group(1), i + 1, body))
            i = j
        i += 1
    return out


def check_script_text(text: str, doc: Optional[dict] = None, name: str = "script", report: bool = False):
    """Every `*_env` helper's switch settings, read against the list.

    Scope, said plainly: the `for line in KEY=value ...; do` lists, the `LINES="..."` assignments, `printf '%s\\n' "KEY=..."` and
    the key a `sed` pattern targets (`^KEY=`), inside functions named `*_env`. A helper that applies the list (`sw_apply`)
    carries no tokens and passes; a switch set in a function with another name is out of scope. Findings: a key the list does not
    carry, a retired key, a value the list does not carry for that key."""
    d = _doc(doc)
    owned: Dict[str, set] = {}
    for s in d["switches"]:
        owned.setdefault(s["key"], set()).add(s["value"])
    retired = {r["key"]: r["retired_in"] for r in d.get("retired", [])}
    derived = derived_keys(d)
    rep = CheckReport(script=name)
    for helper, _first, body in _helper_bodies(text):
        rep.helpers.append(helper)
        for no, raw in body:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            toks = []   # (key, value-or-None)
            for m in _FOR_LINE.finditer(line):
                toks += [_TOKEN.match(t).groups() for t in m.group(1).split() if _TOKEN.match(t)]
            for m in _LINES_ASSIGN.finditer(line):
                toks += [_TOKEN.match(t).groups() for t in m.group(1).split() if _TOKEN.match(t)]
            for m in _PRINTF.finditer(line):
                toks.append((m.group(1), m.group(2)))
            if _SED_WORD.search(line):
                toks += [(m.group(1), None) for m in _SED_KEY.finditer(line)]
            for key, value in toks:
                rep.tokens_checked += 1
                if value is not None and ("$" in value or "`" in value):
                    value = None   # read from the node at run time: only the key is checked
                if key in retired:
                    rep.findings.append(Finding(name, helper, key, f"retired in {retired[key]}", no))
                elif key in derived:
                    continue
                elif key not in owned:
                    rep.findings.append(Finding(name, helper, key, "not in the list", no))
                elif value is not None and value not in owned[key]:
                    rep.findings.append(Finding(name, helper, key, "value differs from the list", no))
    return rep if report else rep.findings


# ── command line (for the roll scripts) ──────────────────────────────────────────────────────────────────────────

def _main(argv: List[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="operator_switches.py", description="the operator switch list: lines, check, apply, compare")
    ap.add_argument("--file", default=None, help="the list (default: OPERATOR_SWITCHES_FILE or config/ beside src/)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("validate")
    for c in ("lines", "names"):
        sub.add_parser(c).add_argument("profile")
    ck = sub.add_parser("check"); ck.add_argument("scripts", nargs="+")
    ap_ = sub.add_parser("apply"); ap_.add_argument("profile"); ap_.add_argument("envfile"); ap_.add_argument("--bak", required=True)
    cm = sub.add_parser("compare"); cm.add_argument("profile"); cm.add_argument("envfile")
    a = ap.parse_args(argv)
    try:
        doc = load(a.file)
        if a.cmd == "validate":
            print(f"operator switch list ok: {len(doc['switches'])} entries, profiles {', '.join(doc['profiles'])}")
        elif a.cmd == "lines":
            print("\n".join(lines_for(a.profile, doc)))
        elif a.cmd == "names":
            print("\n".join(s["key"] for s in switches_for(a.profile, doc)))
        elif a.cmd == "check":
            bad = 0
            for path in a.scripts:
                with open(path, encoding="utf-8") as fh:
                    rep = check_script_text(fh.read(), doc, name=path, report=True)
                for f in rep.findings:
                    print(f"{f.script}:{f.line_no}: {f.helper} sets {f.key}: {f.reason}")
                print(f"{path}: {len(rep.helpers)} helper(s), {rep.tokens_checked} switch setting(s) read, {len(rep.findings)} finding(s)")
                bad += len(rep.findings)
            return 1 if bad else 0
        elif a.cmd == "apply":
            r = apply_to_env_file(a.envfile, a.profile, doc, bak_suffix=a.bak)
            print(f"[operator-switches] {a.envfile}: profile {a.profile}: +{len(r.added)} added ({', '.join(r.added) or '-'}), "
                  f"{len(r.replaced)} replaced ({', '.join(r.replaced) or '-'}), {len(r.unchanged)} already as listed"
                  + (f"; retired and still present: {', '.join(r.retired_present)}" if r.retired_present else ""))
        elif a.cmd == "compare":
            with open(a.envfile, encoding="utf-8") as fh:
                print(compare_env_text(fh.read(), a.profile, doc).render())
    except ApplyRefused as e:
        print(f"[operator-switches] {e}")
        return 2
    except SwitchListError as e:
        print(f"[operator-switches] {e}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
