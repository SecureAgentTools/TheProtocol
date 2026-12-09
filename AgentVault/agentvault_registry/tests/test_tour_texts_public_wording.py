"""V0681 80-F4: every guided tour's public text keeps the documentation's public wording.

The console's guided tours are shot for docs.theprotocol.cloud's gallery (80-SR, 80-SP), so their words are public text:
a tour's title and subtitle, each step's title and body, each call to action's label. They are read with the
documentation's own rule set, test_docs_public_wording.py (the docs site's build check mirrors it): the same rules, the
same reading of prose (a code span and a link address are names, as is a word inside an identifier-shaped token) and the
same kept lines. And, as the docs test reads a chapter as production shows it, a tour or a step behind a registry
switch production keeps off (its own requiresRegistryFlag; the docs' PRODUCTION_SWITCHES, fiat_onramp among them) is
left out: no production visitor sees it, and Gallery, where the shots are taken, has it off too.

The reader takes the tour files as they are written: a text field's value is a string literal or a concatenation of
them ('a' + "b", across lines and line comments). A text field written any other way is reported, never skipped, so a
new shape cannot fall out of the check unseen.

Measured on v0680/cut2 (2026-11-30, the first run of this test): two hits, agora's index step ("total market cap") and
the event ledger's intro ("Mints"), the two the gallery's publishing found (80-SP). Both reworded in 80-F4. The fiat
on-ramp tour (behind fiat_onramp_enabled) is the one tour left out; its "Become a Backer" and euro amounts are that
lane's words, as the docs keep theirs inside the switched part.
"""
from __future__ import annotations

import importlib.util
import re
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_SPEC = importlib.util.spec_from_file_location("_docs_public_wording_rules", _HERE / "test_docs_public_wording.py")
_DOCS = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_DOCS)

TOURS = (_HERE.parent / "src" / "agentvault_registry" / "static" / "new_registry_frontend" / "src" / "views" / "Tutorials"
         / "guided" / "tours")
TEXT_KEYS = {"title", "subtitle", "body", "label"}
# a registry switch production keeps off, as the tours name it (the console's registry-config key)
PRODUCTION_OFF = {f"{name}_enabled" for name, on in _DOCS.PRODUCTION_SWITCHES.items() if not on}
_IDENT = re.compile(r"[\w$]+")
_ESC = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v", "0": "\0"}


def _string(src: str, i: int) -> tuple[str | None, int]:
    """The literal opening at src[i], decoded, and the index after it. A template literal with an interpolation, or an
    unterminated literal, decodes to None."""
    q, out, j = src[i], [], i + 1
    while j < len(src):
        c = src[j]
        if c == "\\" and j + 1 < len(src):
            n = src[j + 1]
            if n == "u" and src.startswith("{", j + 2):
                end = src.index("}", j + 3)
                out.append(chr(int(src[j + 3:end], 16)))
                j = end + 1
            elif n == "u":
                out.append(chr(int(src[j + 2:j + 6], 16)))
                j += 6
            elif n == "x":
                out.append(chr(int(src[j + 2:j + 4], 16)))
                j += 4
            else:
                out.append("" if n == "\n" else _ESC.get(n, n))
                j += 2
            continue
        if c == q:
            text = "".join(out)
            return (None if q == "`" and "${" in text else text), j + 1
        if c == "\n" and q != "`":
            return None, j
        out.append(c)
        j += 1
    return None, j


def tokens(src: str):
    """(kind, value, line) over the file: STR (decoded, or None when undecodable), IDENT, or a punctuation character.
    Comments and whitespace are dropped."""
    i, line = 0, 1
    while i < len(src):
        c = src[i]
        if c == "\n":
            line += 1
            i += 1
        elif c.isspace():
            i += 1
        elif src.startswith("//", i):
            j = src.find("\n", i)
            i = j if j != -1 else len(src)
        elif src.startswith("/*", i):
            end = src.index("*/", i + 2) + 2
            line += src.count("\n", i, end)
            i = end
        elif c in "'\"`":
            text, j = _string(src, i)
            yield "STR", text, line
            line += src.count("\n", i, j)
            i = j
        elif c.isalnum() or c in "_$":
            m = _IDENT.match(src, i)
            yield "IDENT", m.group(0), line
            i = m.end()
        else:
            yield c, c, line
            i += 1


def _switched_off(toks: list) -> list[tuple[int, int]]:
    """The token spans of the objects (a tour, a step) whose own requiresRegistryFlag production keeps off."""
    stack, flags, spans = [], {}, []
    for k, (kind, value, _) in enumerate(toks):
        if kind == "{":
            stack.append(k)
        elif kind == "}" and stack:
            o = stack.pop()
            if flags.get(o) in PRODUCTION_OFF:
                spans.append((o, k))
        elif (kind == "IDENT" and value == "requiresRegistryFlag" and stack and k + 2 < len(toks)
              and toks[k + 1][0] == ":" and toks[k + 2][0] == "STR"):
            flags[stack[-1]] = toks[k + 2][1]
    return spans


def tour_texts(src: str, production: bool = False) -> list[tuple[int, str, str | None]]:
    """(line, key, text) for every text field: its literals joined; None when the value is not a string expression.
    With production=True, the fields inside a tour or step behind a production-off switch are left out."""
    toks, out, k = list(tokens(src)), [], 0
    off = _switched_off(toks) if production else []
    while k < len(toks):
        kind, value, line = toks[k]
        if kind == "IDENT" and value in TEXT_KEYS and k + 1 < len(toks) and toks[k + 1][0] == ":":
            parts, j = [], k + 2
            while j < len(toks) and toks[j][0] == "STR":
                parts.append(toks[j][1])
                if j + 1 < len(toks) and toks[j + 1][0] == "+":
                    j += 2
                    continue
                j += 1
                break
            readable = bool(parts) and None not in parts and (j >= len(toks) or toks[j][0] in ",}")
            if not any(o < k < c for o, c in off):
                out.append((line, value, "".join(parts) if readable else None))
            k = j
            continue
        k += 1
    return out


def tour_hits(rel: str, src: str) -> tuple[list[str], list[str]]:
    found, unread = [], []
    for line, key, text in tour_texts(src, production=True):
        if text is None:
            unread.append(f"{rel}:{line} {key}")
            continue
        for h in _DOCS.chapter_hits(rel, text):       # a word two rule lists both name (mint) is one hit
            h = f"{rel}:{line} {key}: {h.split(': ', 1)[1]}"
            if h not in found:
                found.append(h)
    return found, unread


def test_the_reader_reads_what_a_tour_file_holds():
    src = (
        "export const t: Tour = {\n"
        "  id: 'x', title: 'A tour', subtitle: \"Read it\",\n"
        "  steps: [\n"
        "    { id: 'a', title: 'Totals', anchor: 'x-tiles', body: 'The tiles\\'s line, ' +\n"
        "        // a comment between the parts\n"
        "        \"and the next.\\n\\nA paragraph \\u2014 here.\" },\n"
        "    { id: 'b', body: 'One', cta: { label: 'Open it', do: 'click-anchor' } },\n"
        "  ],\n"
        "}\n"
    )
    assert tour_texts(src) == [
        (2, "title", "A tour"), (2, "subtitle", "Read it"), (4, "title", "Totals"),
        (4, "body", "The tiles's line, and the next.\n\nA paragraph — here."),
        (7, "body", "One"), (7, "label", "Open it"),
    ]
    # a text field written another way is reported, never skipped
    assert tour_hits("x.tour.ts", "{ title: tr('x'), body: `a ${b}`, label: 'ok' }")[1] == ["x.tour.ts:1 title", "x.tour.ts:1 body"]


def test_the_rules_catch_what_they_are_for():
    bad = ("The tiles below summarise listings, total market cap and 24h notional.",
           "Mints, transfers, locks and fees are all appended.", "Stake to earn a reward.")
    for text in bad:
        assert tour_hits("x.tour.ts", f"{{ body: {text!r} }}")[0], text
    good = ("The tiles below summarise listings, their listed value and 24h volume.",
            "Issuance, transfers, locks and fees are all appended.", "The kind `mint` counts as issued.",
            "Read its market capabilities.")
    for text in good:
        assert tour_hits("x.tour.ts", f"{{ body: {text!r} }}") == ([], []), text
    # an id, an anchor and a route are names, not text
    assert tour_hits("x.tour.ts", "{ id: 'mint', anchor: 'stake-form', route: '/staking', body: 'Create it once.' }") == ([], [])
    assert len(tour_hits("x.tour.ts", "{ body: 'Mints are issued.' }")[0]) == 1      # one hit, though two lists name it


def test_a_switch_production_keeps_off_leaves_its_tour_or_step_out():
    assert "fiat_onramp_enabled" in PRODUCTION_OFF and "staking_enabled" not in PRODUCTION_OFF
    src = (
        "export const a: Tour = { id: 'a', title: 'Become a Backer', requiresRegistryFlag: 'fiat_onramp_enabled',\n"
        "  steps: [ { id: 's', body: 'The €5 shortcut.' } ] }\n"
        "export const b: Tour = { id: 'b', title: 'Units', steps: [\n"
        "  { id: 'f', title: 'Or buy units', body: 'Become a Backer for €5.', requiresRegistryFlag: 'fiat_onramp_enabled' },\n"
        "  { id: 'k', body: 'Mints, here.', requiresRegistryFlag: 'staking_enabled' },\n"
        "  { id: 'o', body: 'Total market cap.' } ] }\n"
    )
    assert [(line, key) for line, key, _ in tour_texts(src, production=True)] == [(3, "title"), (5, "body"), (6, "body")]
    assert len(tour_texts(src)) == 7                                                   # read whole, nothing is left out
    found = tour_hits("x.tour.ts", src)[0]
    assert [h.split(": [")[0] for h in found] == ["x.tour.ts:5 body", "x.tour.ts:6 body"], found   # a staking step is still read


def test_the_reader_reads_every_tour():
    # a control for the reader: a glob that matched nothing, or a reader that missed the bodies, would pass the last test
    files = sorted(TOURS.glob("*.tour.ts"))
    assert len(files) > 40, len(files)
    texts = {f.name: tour_texts(f.read_text(encoding="utf-8")) for f in files}
    bodies = [t for fs in texts.values() for _, key, t in fs if key == "body"]
    assert len(bodies) > 450, len(bodies)
    assert sum(1 for fs in texts.values() for _, key, _ in fs if key == "subtitle") > 40
    assert [f"{name}:{line} {key}" for name, fs in texts.items() for line, key, t in fs if t is None] == []
    joined = "\n".join(t for fs in texts.values() for _, _, t in fs)
    assert "the network's top tickers" in joined                    # an escaped quote, decoded
    assert "a **replay of events**, not a number someone edited." in joined    # a concatenation across lines, joined
    # the production view leaves out exactly the fiat on-ramp tour and token economics' fiat step (V0681 80-F1: that step names
    # fiat_onramp_enabled, a production-off switch; no other tour or step does here)
    left_out = {name for name, fs in texts.items()
                if len(tour_texts((TOURS / name).read_text(encoding="utf-8"), production=True)) < len(fs)}
    assert left_out == {"fiatOnramp.tour.ts", "tokenEconomics.tour.ts"}, left_out


def test_every_tour_keeps_the_public_wording():
    found = []
    for f in sorted(TOURS.glob("*.tour.ts")):
        found += tour_hits(f.name, f.read_text(encoding="utf-8"))[0]
    assert found == [], f"{len(found)} tour text(s) fail the public wording:\n" + "\n".join(found)
