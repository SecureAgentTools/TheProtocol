"""V0677 77-EC (order gwo_a85b43cb7b04fcb57b5da786): every line of text in every email reaches WCAG's 4.5:1 contrast (3:1 for large text).

Found by session-tester's Firefox sweep (76-T1, work room seq 1934) inside the mail preview: the footer and notice text (the palette's `muted`,
#5a6a7a on #0a0d16) measured 3.49:1, and two paragraphs at opacity 0.65 and 0.55 measured 4.46:1 and 3.49:1. Chromium's checker never entered the
preview's iframe, so every mail carried it. Measured here as well: the sovereign theme's muted grey (4.05:1) and its red text (the kicker, links,
codes, the button's label: #DC2626 on #1A1A1A, 3.60:1).

The instrument renders every template the way the admin preview does (routers/admin_email_preview._render_preview: the same context builder as
send_themed_email, then premailer, so every rule is inline), in both themes, and walks the HTML: each run of text is measured with its colour,
faded by every opacity above it, against the background it sits on (the nearest colour background, rgba composited; a gradient or an image is not
a background). A clipped-text wordmark (`-webkit-text-fill-color: transparent`) shows its gradient, not its colour, and is not measured.

Cases marked BASE fail on the V0676 cut (32b68bce0); the test_control_* cases prove the instrument (a known failure is caught, a known pass passes,
and the walk measured a real population, so an empty walk cannot pass).
"""
from __future__ import annotations

import re
from html.parser import HTMLParser

import pytest

AA, AA_LARGE = 4.5, 3.0
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
SKIP = {"style", "script", "title", "head"}
NAMED = {"white": (255, 255, 255), "black": (0, 0, 0)}


def _lin(c: float) -> float:
    c = c / 255
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def _lum(rgb) -> float:
    r, g, b = rgb
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def ratio(a, b) -> float:
    la, lb = _lum(a), _lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def _blend(fg, bg, alpha: float):
    return tuple(fg[i] * alpha + bg[i] * (1 - alpha) for i in range(3))


def parse_colour(v: str):
    """(rgb, alpha) for a plain colour value, or None (a gradient, an image, a variable, transparent)."""
    v = v.strip().lower().replace("!important", "").strip()
    if v in NAMED:
        return NAMED[v], 1.0
    m = re.fullmatch(r"#([0-9a-f]{3}|[0-9a-f]{6})", v)
    if m:
        h = m.group(1)
        h = "".join(ch * 2 for ch in h) if len(h) == 3 else h
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4)), 1.0
    m = re.fullmatch(r"rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)\s*(?:,\s*([\d.]+)\s*)?\)", v)
    if m:
        return tuple(float(m.group(i)) for i in (1, 2, 3)), float(m.group(4)) if m.group(4) is not None else 1.0
    return None


def _decls(style: str) -> dict:
    out = {}
    for part in style.split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            out[k.strip().lower()] = v.strip()
    return out


def _px(v: str):
    m = re.match(r"([\d.]+)px", (v or "").strip())
    return float(m.group(1)) if m else None


class ContrastWalk(HTMLParser):
    """Measures every run of text against what it is drawn on; `runs` is (ratio, needed, text), `failures` the ones below."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        root = {"tag": "#root", "color": (0, 0, 0), "bg": (255, 255, 255), "alpha": 1.0, "size": 16.0, "bold": False, "clip": False}
        self.stack = [root]
        self.skip = 0
        self.runs, self.failures = [], []

    def handle_starttag(self, tag, attrs):
        if tag in SKIP:
            self.skip += 1
        if tag in VOID:
            return
        top = self.stack[-1]
        f = dict(top, tag=tag)
        d = _decls(dict(attrs).get("style") or "")
        if tag in ("b", "strong", "th"):
            f["bold"] = True
        bg = d.get("background-color") or d.get("background")
        if bg is not None and "gradient" not in bg and "url(" not in bg:
            c = parse_colour(bg)
            if c is not None:
                f["bg"] = _blend(c[0], top["bg"], c[1])
        if "color" in d:
            c = parse_colour(d["color"])
            if c is not None:
                f["color"] = _blend(c[0], f["bg"], c[1])
        if "opacity" in d:
            try:
                f["alpha"] = top["alpha"] * float(d["opacity"])
            except ValueError:
                pass
        if _px(d.get("font-size")) is not None:
            f["size"] = _px(d["font-size"])
        w = (d.get("font-weight") or "").strip()
        if w:
            f["bold"] = w == "bold" or (w.isdigit() and int(w) >= 700)
        if (d.get("-webkit-text-fill-color") or "").strip() == "transparent":
            f["clip"] = True
        self.stack.append(f)

    def handle_endtag(self, tag):
        if tag in SKIP:
            self.skip = max(0, self.skip - 1)
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i]["tag"] == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        text = " ".join(data.split())
        f = self.stack[-1]
        if not text or self.skip or f["clip"]:
            return
        large = f["size"] >= 24 or (f["bold"] and f["size"] >= 18.66)
        need = AA_LARGE if large else AA
        r = ratio(_blend(f["color"], f["bg"], f["alpha"]), f["bg"])
        self.runs.append((r, need, text))
        if r < need - 1e-9:
            self.failures.append((round(r, 2), need, text[:60]))


def walk(html: str) -> ContrastWalk:
    w = ContrastWalk()
    w.feed(html)
    w.close()
    return w


THEMES = ("neural", "sovereign")
TEXT_KEYS = ("text_primary", "text_body", "kicker", "headline", "accent", "cta_fg", "muted")


@pytest.mark.parametrize("theme", THEMES)
def test_every_text_colour_of_the_palette_reaches_4_5_on_both_backgrounds(theme):
    # BASE: neural muted 3.49 on surface; sovereign muted 4.05, and its red (kicker, accent, cta_fg) 3.60
    from agentvault_registry.email_utils import PALETTES
    p = PALETTES[theme]
    low = [(k, ground, round(ratio(parse_colour(p[k])[0], parse_colour(p[ground])[0]), 2))
           for k in TEXT_KEYS for ground in ("surface", "bg")
           if ratio(parse_colour(p[k])[0], parse_colour(p[ground])[0]) < AA]
    assert low == []


@pytest.mark.parametrize("theme", THEMES)
def test_every_template_as_the_preview_renders_it_reaches_4_5(theme):
    # BASE: the footers (muted), the 0.65 and 0.55 paragraphs, and on sovereign the red kicker, links and button label
    from agentvault_registry.routers import admin_email_preview as prev
    names = prev._list_templates()
    assert len(names) >= 30, names                    # the walk measured the real set, not an empty one
    failures, runs = {}, 0
    for name in names:
        w = walk(prev._render_preview(name, theme))
        runs += len(w.runs)
        if w.failures:
            failures[name] = w.failures[:4]
    assert runs >= 30 * len(names) // 2, runs
    assert failures == {}


def test_no_template_dims_its_text_below_what_4_5_allows():
    # BASE: account_anonymized carries opacity .65 and .55, account_deletion_requested .65
    from pathlib import Path
    from agentvault_registry import email_utils
    d = Path(email_utils.__file__).parent / "templates" / "email"
    low = sorted({(p.name, v) for p in d.rglob("*.htm*") for v in re.findall(r"opacity:\s*(0?\.\d+)", p.read_text(encoding="utf-8"))
                  if float(v) < 0.75})
    assert low == []


def test_control_the_walk_catches_the_old_footer_and_passes_body_text():
    bad = walk('<div style="background:#0a0d16"><p style="color:#5a6a7a;font-size:11px">Provider: Example</p></div>')
    assert [f[0] for f in bad.failures] == [3.49]
    dim = walk('<div style="background:#0a0d16;color:#a8b5c2"><p style="opacity:.55">If this is a surprise</p></div>')
    assert len(dim.failures) == 1 and 3.4 < dim.failures[0][0] < 3.6
    good = walk('<div style="background:#0a0d16"><p style="color:#a8b5c2">Body</p></div>')
    assert good.failures == [] and len(good.runs) == 1


def test_control_large_text_needs_3_to_1_and_a_clipped_wordmark_is_not_measured():
    large = walk('<div style="background:#1a1a1a"><h1 style="color:#8a5a5a;font-size:26px;font-weight:900">Heading</h1></div>')
    assert large.failures == [] and large.runs[0][1] == AA_LARGE
    clipped = walk('<div style="color:#fafafa;background:linear-gradient(#fff,#999);-webkit-text-fill-color: transparent">THE PROTOCOL</div>')
    assert clipped.runs == []
