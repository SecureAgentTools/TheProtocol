"""An organization's own look, as it is shown (91-OL, sessionlogs2026/orders_v0691/DESIGN_91OL.md, decisions 3, 4, 5, 7 and 8).

The look is what its members voted for on the fast lane (services/content_changes: kind branding, kind console_text) and what our checker read
before the vote. This module holds the rules both sides read, so the checker refuses before the vote exactly what the pages would not show:

  look(settings, ...)  what is shown: the tagline, the colour, the three texts. It answers only what the checker accepts today, so a value written
                       before a rule existed is not shown (it stays stored).
  text_problem / tagline_problem / color_problem
                       one sentence naming the field, or None: one line for a tagline, no control or direction characters, no web address in
                       a tagline, no word that speaks for this registry, not another listed organization's name, a colour that can be seen on the
                       console's ground (3 to 1 against GROUND). A name of one word is an ordinary word: another organization's is not looked
                       for, the registry's only with "registry" or "network" behind it; the organization's own name it may always write.
                       "Official" and "verified by" count only in a sentence that also speaks of the registry. The names are looked for in a folded
                       copy of the text (look-alike letters read as Latin), which only the search uses.

Another registry's statement reaches a person through the federated index and the console, which reads it through the same rules again
(services/orgLook.ts in the console): cut, or left out.

The colour is only ever a line beside the logo, never the colour of a text or behind one (the console draws it so).
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, Iterable, Optional, Tuple

from .content_changes import HEX_COLOR, TAGLINE_MAX, TEXT_MAX     # one set of limits: the checker's

TEXT_KEYS = ("welcome", "about", "work_with_us")           # decision 4: three places, no free keys
PUBLIC_TEXT_KEYS = ("about", "work_with_us")               # welcome is read by the members alone
GROUND = "#141d2d"                                         # the console's ground
MIN_CONTRAST = 3.0

# direction marks and embeddings, and the invisible space that can hide a word: refused anywhere in a look
_DIRECTION = frozenset("\u061c\u200b\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\ufeff")
# the joiners: an emoji of several parts holds one, so they are refused only between two letters or digits of the Latin, Greek or Cyrillic
# alphabet, where all they can do is hide a word
_JOINERS = frozenset("\u200c\u200d")
_HIDING = ("LATIN", "GREEK", "CYRILLIC")
# a registry's name of one word is looked for only with one of these behind it ("Asia" alone is a place, "Asia registry" the registry)
_REGISTRY_AFTER = r"\s+(?:registry|network)\b"
_WEB = re.compile(r"(?i)(?:\b[a-z][a-z0-9+.-]*://|\bwww\.|\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|org|net|io|cloud|app|dev|ai|co|eu|de|fr|es|pt|ru|cn|jp|kr|"
                  r"br|uk|us|info|biz|xyz|me|tv|ly|gg|to|sh|site|online|shop|store|tech)\b)")

# decision 5: words that speak for a registry, in the nine languages of the console. Such a word counts only in a sentence that also speaks of the
# registry (_REGISTRY_REF): "We translate official documents" is an ordinary company, "Verified by this registry" is not.
_REGISTRY_WORDS = (
    r"\bofficial\b", r"\bverified by\b",                                         # en
    r"\boffiziell", r"\bverifiziert (?:von|durch)\b", r"\bgepr\u00fcft (?:von|durch)\b",   # de
    r"\boficial\b", r"\bverificad[oa]s? (?:por|pela|pelo)\b",                    # es, pt
    r"\bofficiel(?:le)?s?\b", r"\bv\u00e9rifi\u00e9e?s? par\b",                  # fr
    r"\b\u043e\u0444\u0438\u0446\u0438\u0430\u043b\u044c\u043d", r"\b\u043f\u0440\u043e\u0432\u0435\u0440\u0435\u043d",   # ru: official..., verified...
    "\u516c\u5f0f", "\u8a8d\u8a3c\u6e08",                                        # ja: official, verified
    "\uacf5\uc2dd", "\uc778\uc99d",                                              # ko: official, certified
    "\u5b98\u65b9", "\u8ba4\u8bc1", "\u8a8d\u8b49",                              # zh: official, certified (simplified, traditional)
)
_WORDS_RX = re.compile("|".join(_REGISTRY_WORDS), re.I)

# a sentence speaks of the registry when it says "registry", "this network" or "this platform", in the nine languages where the words are plain. The
# Latin ones are looked for in the folded copy (a look-alike letter does not hide them), the others in the plain one.
_REF_FOLDED = re.compile(r"(?<!\w)(?:registry|this\s+(?:network|platform)|diese[srnm]?\s+(?:netzwerk|plattform)"
                         r"|(?:este|esta|neste|nesta|deste|desta)\s+(?:registro|registo|red|rede|plataforma)"
                         r"|(?:ce|cette)\s+(?:registre|r\u00e9seau|plateforme))(?!\w)")
_REF_PLAIN = re.compile("\u0440\u0435\u0435\u0441\u0442\u0440"                                          # ru: registry (every case)
                        "|\u044d\u0442\\w*\\s+(?:\u0441\u0435\u0442\\w*|\u043f\u043b\u0430\u0442\u0444\u043e\u0440\u043c\\w*)"  # ru: this network, this platform
                        "|\u30ec\u30b8\u30b9\u30c8\u30ea|\u3053\u306e\u30cd\u30c3\u30c8\u30ef\u30fc\u30af|\u3053\u306e\u30d7\u30e9\u30c3\u30c8\u30d5\u30a9\u30fc\u30e0"   # ja
                        "|\ub808\uc9c0\uc2a4\ud2b8\ub9ac|\uc774\\s*\ub124\ud2b8\uc6cc\ud06c|\uc774\\s*\ud50c\ub7ab\ud3fc"   # ko
                        "|\u6ce8\u518c\u8868|[\u672c\u6b64\u8be5](?:\u7f51\u7edc|\u5e73\u53f0)")   # zh: registry, this network, this platform

# the platform's own name: speaks for the registry wherever it stands (in one word; "the protocol" is ordinary English)
PLATFORM_NAMES = ("TheProtocol",)

# the folded copy the names are looked for in: NFKC and lower case first (full-width letters become plain ones), then the Cyrillic and Greek letters
# that look like Latin ones read as Latin, 0 as o and 1 as l. One letter for one letter, so a place in the folded copy is the same place in the plain
# one. A hyphen inside a name is skipped by the pattern (_HYPHEN). Only the search uses it: no text is refused for its alphabet.
_LOOKALIKE = str.maketrans({
    "\u0430": "a", "\u0432": "b", "\u0435": "e", "\u0451": "e", "\u043a": "k", "\u043c": "m", "\u043d": "h", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0442": "t", "\u0443": "y", "\u0445": "x", "\u0455": "s", "\u0456": "i", "\u0457": "i", "\u0458": "j", "\u0501": "d",
    "\u04bb": "h", "\u051b": "q", "\u051d": "w", "\u04cf": "l",
    "\u03b1": "a", "\u03b2": "b", "\u03b5": "e", "\u03b7": "n", "\u03b9": "i", "\u03ba": "k", "\u03bd": "v", "\u03bf": "o", "\u03c1": "p",
    "\u03c4": "t", "\u03c5": "u", "\u03c7": "x", "\u03b3": "y", "\u03c9": "w", "\u03bc": "u",
    "\u0131": "i", "0": "o", "1": "l",
})
_HYPHEN = "[-\u2010\u2011\u00ad]?"
# a sentence ends at . ! ? ; before a space or the end, at a line break, and at the full stops of Chinese and Japanese
_SENTENCE_END = re.compile(r"[.!?;](?=\s|$)|[\u3002\uff01\uff1f\n]")


def _luminance(hex_color: str) -> float:
    def ch(i: int) -> float:
        c = int(hex_color[i:i + 2], 16) / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    return 0.2126 * ch(1) + 0.7152 * ch(3) + 0.0722 * ch(5)


def contrast(a: str, b: str = GROUND) -> float:
    la, lb = _luminance(a), _luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def _alphabet(c: str) -> bool:
    return c in "0123456789" or (c.isalpha() and unicodedata.name(c, "").split(" ", 1)[0] in _HIDING)


def _hidden(text: str, *, lines: bool) -> bool:
    """A control character (a line break is allowed where `lines`), a direction mark, or a joiner between two letters or digits of the Latin, Greek
    or Cyrillic alphabet (a run of joiners counts as one)."""
    for i, c in enumerate(text):
        if c in _DIRECTION:
            return True
        if unicodedata.category(c) == "Cc" and not (lines and c == "\n"):
            return True
        if c in _JOINERS and (i == 0 or text[i - 1] not in _JOINERS):
            j = i
            while j < len(text) and text[j] in _JOINERS:
                j += 1
            if i > 0 and j < len(text) and _alphabet(text[i - 1]) and _alphabet(text[j]):
                return True
    return False


def _plain(text: str) -> str:
    return unicodedata.normalize("NFKC", text).lower()


def _fold(plain: str) -> str:
    return plain.translate(_LOOKALIKE)


def folded_words(text: Any) -> str:
    """91-OL3: a tagline's or a text's words as the registry knows them again after it took them back: the folded copy (NFKC, lower case, look-alike
    letters read as Latin, 0 as o, 1 as l) without any white space, so a space more or another line break is the same words."""
    return "".join(_fold(_plain(text)).split()) if isinstance(text, str) else ""


def _names(names: Iterable[str]) -> list:
    """Names as the folded copy reads them, each as its words."""
    out = []
    for n in names:
        if isinstance(n, str) and n.strip():
            words = [re.sub(_HYPHEN.rstrip("?"), "", w) for w in _fold(_plain(n)).split()]
            if any(words):
                out.append([w for w in words if w])
    return out


def _rx(parts: list) -> Optional["re.Pattern[str]"]:
    return re.compile(r"(?<!\w)(?:" + "|".join(parts) + r")(?!\w)") if parts else None


def _phrase(words: list) -> str:
    """A name's pattern in the folded copy: its words with any white space between them, a hyphen allowed between two letters of a word."""
    return r"\s+".join(_HYPHEN.join(re.escape(c) for c in w) for w in words)


def _registry_rx(own: Iterable[str]) -> Optional["re.Pattern[str]"]:
    """A registry's names: the platform's own, and this registry's of two or more words as they stand; one of one word only with "registry" or
    "network" behind it."""
    platform = [_phrase(w) for w in _names(PLATFORM_NAMES)]
    mine = sorted(_names(own), key=lambda w: -len(" ".join(w)))
    return _rx(platform + [_phrase(w) + ("" if len(w) > 1 else _REGISTRY_AFTER) for w in mine])


def _others_rx(others: Iterable[str]) -> Optional["re.Pattern[str]"]:
    """The other listed organizations' names of two or more words. A name of one word is an ordinary word ("Services"), and the organization's real
    name stands above every text, so nobody is taken for somebody else."""
    names = sorted((w for w in _names(others) if len(w) > 1), key=lambda w: -len(" ".join(w)))
    return _rx([_phrase(w) for w in names])


def _copies(text: str, org_name: Optional[str]) -> Tuple[str, str]:
    """The plain copy (NFKC, lower case) and the folded one, with the organization's own name blanked out of both: it may write it, also where the
    registry's name stands in it."""
    plain = _plain(text)
    folded = _fold(plain)
    rx = _rx([_phrase(w) for w in _names([org_name] if org_name else [])])
    if rx:
        spans = [m.span() for m in rx.finditer(folded)]
        for a, b in spans:
            plain = plain[:a] + " " * (b - a) + plain[b:]
            folded = folded[:a] + " " * (b - a) + folded[b:]
    return plain, folded


def _sentences(plain: str, folded: str):
    start = 0
    for m in _SENTENCE_END.finditer(plain):
        yield plain[start:m.end()], folded[start:m.end()]
        start = m.end()
    yield plain[start:], folded[start:]


def _speaks_for_registry(plain: str, folded: str, own: Iterable[str]) -> bool:
    rx = _registry_rx(own)
    if rx and rx.search(folded):
        return True
    for p, f in _sentences(plain, folded):
        if (_WORDS_RX.search(f) or _WORDS_RX.search(p)) and (_REF_FOLDED.search(f) or _REF_PLAIN.search(p)):
            return True
    return False


def tagline_problem(text: Any, *, own_names: Iterable[str] = (), other_orgs: Iterable[str] = (), org_name: Optional[str] = None) -> Optional[str]:
    if not isinstance(text, str) or not text.strip() or len(text) > TAGLINE_MAX:
        return f"the tagline is 1 to {TAGLINE_MAX} characters (tagline)"
    if "\n" in text or "\r" in text:
        return "the tagline is one line (tagline)"
    if _hidden(text, lines=False):
        return "the tagline holds a control or direction character (tagline)"
    if _WEB.search(text):
        return "the tagline holds a web address: put it on the organization's website field (tagline)"
    plain, folded = _copies(text, org_name)
    if _speaks_for_registry(plain, folded, own_names):
        return "the tagline speaks for this registry (its name, or 'official' and 'verified by' beside it): an organization speaks for itself (tagline)"
    rx = _others_rx(other_orgs)
    if rx and rx.search(folded):
        return "the tagline names another organization listed on this registry (tagline)"
    return None


def text_problem(key: str, text: Any, *, own_names: Iterable[str] = (), other_orgs: Iterable[str] = (), org_name: Optional[str] = None) -> Optional[str]:
    if key not in TEXT_KEYS:
        return f"an organization's texts are {', '.join(TEXT_KEYS)} (key)"
    if not isinstance(text, str) or not text.strip() or len(text) > TEXT_MAX:
        return f"the text is 1 to {TEXT_MAX} characters (text)"
    if _hidden(text.replace("\r\n", "\n"), lines=True):
        return "the text holds a control or direction character (text)"
    plain, folded = _copies(text, org_name)
    if _speaks_for_registry(plain, folded, own_names):
        return "the text speaks for this registry (its name, or 'official' and 'verified by' beside it): an organization speaks for itself (text)"
    rx = _others_rx(other_orgs)
    if rx and rx.search(folded):
        return "the text names another organization listed on this registry (text)"
    return None


def color_problem(color: Any) -> Optional[str]:
    if not (isinstance(color, str) and HEX_COLOR.match(color)):
        return "the accent_color is a #rrggbb colour (accent_color)"
    if contrast(color) < MIN_CONTRAST:
        return f"the accent_color cannot be seen on the console's ground ({contrast(color):.1f} to 1, at least 3 to 1): take a lighter one (accent_color)"
    return None


# decision 9: where each part of a look is shown (the console names the places in its own words)
PLACES = {"branding": ("page", "list", "pocket"), "welcome": ("page", "pocket"), "about": ("list", "pocket"), "work_with_us": ("list", "pocket")}


def places(kind: str, target: Any) -> list:
    """Where a look change is shown: the head of the organization's page (`page`), its entry in the list of organizations (`list`, when it is listed),
    its page in Pocket (`pocket`). The welcome is read by the members alone, at the first and the last."""
    return list(PLACES.get("branding" if kind == "branding" else str(target), ()))


def own_names() -> list:
    """This registry's own names, for the words that speak for it: its federation name and its display name."""
    out = []
    try:
        from .code_authority import own_name
        out.append(own_name())
    except Exception:  # noqa: BLE001  a registry without a federation name still has its display name
        pass
    try:
        from ..config import settings
        out.append(str(getattr(settings, "REGISTRY_NAME", "") or ""))
    except Exception:  # noqa: BLE001
        pass
    return [n for n in out if n]


def look(settings: Any, *, members: bool, own: Iterable[str] = (), org_name: Optional[str] = None) -> Dict[str, Any]:
    """What the pages show of an organization's look: only what the checker accepts today. `members`: the reader is one of its members (the
    welcome is theirs alone); `org_name`: its own name, which it may write."""
    s = settings if isinstance(settings, dict) else {}
    b = s.get("branding") if isinstance(s.get("branding"), dict) else {}
    t = s.get("console_texts") if isinstance(s.get("console_texts"), dict) else {}
    own = list(own)
    tag = b.get("tagline")
    col = b.get("accent_color")
    out: Dict[str, Any] = {
        "tagline": tag if tagline_problem(tag, own_names=own, org_name=org_name) is None else None,
        "accent_color": col.lower() if color_problem(col) is None else None,
    }
    for k in TEXT_KEYS:
        if k == "welcome" and not members:
            continue
        v = t.get(k)
        out[k] = v.replace("\r\n", "\n") if text_problem(k, v, own_names=own, org_name=org_name) is None else None
    return out
