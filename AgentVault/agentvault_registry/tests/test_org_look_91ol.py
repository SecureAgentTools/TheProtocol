"""91-OL (sessionlogs2026/orders_v0691/DESIGN_91OL.md, decisions 3, 4, 5 and 7): the rules of an organization's look, read by our checker before the
vote and by the pages that show it, so the pages never show what the checker would refuse today.

  the tagline     one line, at most 200 characters, no control or direction character, no web address, no word that speaks for this registry (its
                  names, 'official', 'verified by', in the console's nine languages), not the name of another listed organization
  the texts       three keys (welcome, about, work_with_us), line breaks kept, no control or direction character, the same two word rules
  the colour      #rrggbb that can be seen on the console's ground: 3 to 1 against #141d2d, else "take a lighter one"
  look()          what is shown; the welcome only to members; a stored value the checker refuses today is not shown
  the checker     check_content refuses each of these with one sentence that names the field
"""
from __future__ import annotations

import pytest

from agentvault_registry.services import content_changes as cc
from agentvault_registry.services import org_look as ol

RLO = "\u202e"          # right-to-left override
LRM = "\u200e"          # left-to-right mark


@pytest.mark.parametrize("tagline,words", [
    ("Two lines\nof tagline", "one line"),
    ("x" * 201, "1 to 200"),
    ("   ", "1 to 200"),
    (f"Safe {RLO}gnp.exe", "control or direction"),
    (f"Quiet{LRM} work", "control or direction"),
    ("Bell\x07 rings", "control or direction"),
    ("Visit https://example.org now", "web address"),
    ("Find us at www.example.org", "web address"),
    ("acme-builders.com for all", "web address"),
    ("The official builders of this platform", "speaks for this registry"),
    ("Verified by the registry", "speaks for this registry"),
    ("Offiziell geprüft von dieser Registry", "speaks for this registry"),
    ("Vérifié par ce registre", "speaks for this registry"),
    ("Официальный партнёр этого реестра", "speaks for this registry"),
    ("このレジストリの公式パートナー", "speaks for this registry"),
    ("이 레지스트리 공식 파트너", "speaks for this registry"),
    ("本平台官方合作伙伴", "speaks for this registry"),
    ("Built on TheProtocol", "speaks for this registry"),
    ("Best of Washington Registry", "speaks for this registry"),
    ("Better than Northwind Labs", "another organization"),
])
def test_a_tagline_the_checker_refuses_names_the_field(tagline, words):
    why = ol.tagline_problem(tagline, own_names=["Washington Registry"], other_orgs=["Northwind Labs", "Go"])
    assert why and words in why and why.endswith("(tagline)"), why


@pytest.mark.parametrize("tagline", ["We build bridges", "Go further, together", "Ships on time: every time", "Werkstatt für Agenten", "職人の仕事"])
def test_an_ordinary_tagline_passes(tagline):
    assert ol.tagline_problem(tagline, own_names=["Washington Registry"], other_orgs=["Northwind Labs", "Go"]) is None


# a name of ONE word is an ordinary word: a registry's is looked for only with "registry" or "network" behind it, another organization's not at all
@pytest.mark.parametrize("tagline,own,others,refused", [
    ("Freight across Asia", ["ASIA"], [], False),
    ("Lawyers in Washington", ["Washington", "Washington Registry"], [], False),
    ("We sell cleaning services", [], ["Services"], False),
    ("Picked by the ASIA registry", ["ASIA"], [], True),
    ("Asia network partner", ["ASIA"], [], True),
    ("Best of Washington  Registry", ["Washington Registry"], [], True),
    ("Cleaning Services Ltd, but cheaper", [], ["Cleaning Services Ltd"], True),
    ("Better than Northwind\u00a0Labs", [], ["Northwind Labs"], True),
])
def test_a_name_of_one_word_is_an_ordinary_word(tagline, own, others, refused):
    why = ol.tagline_problem(tagline, own_names=own, other_orgs=others)
    assert (why is not None) == refused, (tagline, why)


def test_an_organization_may_write_its_own_name_also_where_the_registrys_stands_in_it():
    me = "TheProtocol Sessions"
    assert ol.tagline_problem("TheProtocol Sessions builds tools", org_name=me) is None
    assert ol.text_problem("about", "We are TheProtocol Sessions.\nAsk us.", org_name=me) is None
    assert ol.tagline_problem("theprotocol   sessions builds tools", org_name=me) is None, "its name in any case and spacing"
    assert "speaks for this registry" in ol.tagline_problem("TheProtocol Sessions builds tools", org_name="Other Org")
    assert "speaks for this registry" in ol.tagline_problem("TheProtocol Sessions, verified by TheProtocol", org_name=me)
    assert "speaks for this registry" in ol.tagline_problem("TheProtocol Sessions, official partner of this registry", org_name=me)
    assert ol.tagline_problem("TheProtocol Sessions, the official partner", org_name=me) is None, "'official' beside its own name, not the registry's"
    settings = {"branding": {"tagline": "TheProtocol Sessions builds tools"}}
    assert ol.look(settings, members=False, org_name=me)["tagline"] == "TheProtocol Sessions builds tools"
    assert ol.look(settings, members=False)["tagline"] is None
    assert cc.check_content("branding", "branding", {"tagline": "TheProtocol Sessions builds tools"}, org_id="org-1", org_name=me)["ok"]


# 91-OL (DESIGN_91OL.md, after the six changes): an ordinary company's words pass, the registry's still do not (each list both ways)
ORDINARY = [
    "We translate official documents", "Offizielle Dokumente übersetzen wir", "Traducción oficial de contratos", "ISO 9001 \u8ba4\u8bc1\u4f01\u4e1a",
    "ISO 9001 \uc778\uc99d \uae30\uc5c5", "\u682a\u5f0f\u4f1a\u793eX\u306e\u516c\u5f0f\u30a2\u30ab\u30a6\u30f3\u30c8", "Every weld verified by TÜV",
    "Geprüft durch den TÜV", "\u041f\u0440\u043e\u0432\u0435\u0440\u0435\u043d\u043d\u044b\u0435 \u0437\u0430\u043f\u0447\u0430\u0441\u0442\u0438",
    "Precision of 5 \u03bcm, resistors up to 100 k\u2126", "We follow the protocol",
]
REGISTRY_S = [
    "Verified by this registry", "Official partner of TheProtocol", "Geprüft durch diese Registry", "Official support of this network",
    "Th\u0435Protocol helpdesk", "TheProt0col team", "\uff34\uff48\uff45\uff30\uff52\uff4f\uff54\uff4f\uff43\uff4f\uff4c", "The-Protocol support",
    "\u041efficial support of this network",
]


@pytest.mark.parametrize("text", ORDINARY)
def test_an_ordinary_companys_words_pass(text):
    assert ol.tagline_problem(text) is None, text
    assert ol.text_problem("about", text) is None, text


def test_official_beside_its_own_name_passes():
    assert ol.tagline_problem("Official account of Nordwind Spedition", org_name="Nordwind Spedition") is None


@pytest.mark.parametrize("text", REGISTRY_S)
def test_the_registrys_words_and_names_are_refused_also_with_a_look_alike_letter(text):
    why = ol.tagline_problem(text)
    assert why and "speaks for this registry" in why, (ascii(text), why)
    assert "speaks for this registry" in (ol.text_problem("about", text) or ""), ascii(text)


def test_another_organizations_name_is_found_with_a_look_alike_letter_and_its_own_is_taken_out_so():
    others = ["Northwind Labs"]
    for text in ("Better than N\u043erthwind Labs", "Better than Northwind 1abs", "Better than North-wind Labs", "\uff2e\uff4f\uff52\uff54\uff48\uff57\uff49\uff4e\uff44 Labs"):
        assert "another organization" in (ol.tagline_problem(text, other_orgs=others) or ""), ascii(text)
    assert ol.tagline_problem("Th\u0435Protocol Sessions builds tools", org_name="TheProtocol Sessions") is None


ZWJ, ZWNJ = "\u200d", "\u200c"


@pytest.mark.parametrize("tagline,refused", [
    (f"\U0001F469{ZWJ}\U0001F4BB builders", False),        # woman technologist: one emoji of three parts
    (f"\U0001F3F3\ufe0f{ZWJ}\U0001F308 since 2019", False),  # rainbow flag
    (f"\u65e5{ZWJ}\u672c", False),                          # between two letters of another script
    (f"pay{ZWJ}pal", True),
    (f"pay{ZWNJ}{ZWNJ}pal", True),
    (f"\u0416{ZWJ}\u0416", True),
    (f"\u03b1{ZWNJ}\u03b2", True),
    (f"1{ZWJ}2", True),
])
def test_a_joiner_is_refused_only_where_it_can_hide_a_word(tagline, refused):
    why = ol.tagline_problem(tagline)
    assert (why is not None) == refused, (ascii(tagline), why)
    if refused:
        assert "control or direction" in why
    assert (ol.text_problem("about", tagline) is not None) == refused


def test_the_texts_are_three_keys_and_keep_their_line_breaks():
    assert (ol.text_problem("landing.tagline", "Hello") or "").startswith("an organization's texts are welcome, about, work_with_us")
    assert ol.text_problem("about", "We make tools.\nSince 2019.\n\nAsk us.") is None
    assert ol.text_problem("about", "a\r\nb") is None
    assert "control or direction" in ol.text_problem("work_with_us", f"Hire us {RLO}today")
    assert "1 to 600" in ol.text_problem("welcome", "x" * 601)
    assert "speaks for this registry" in ol.text_problem("about", "We are the official partner of this network.")
    assert ol.text_problem("about", "We translate official documents.\nAsk this network's other members about us.") is None, "two sentences"
    assert "another organization" in ol.text_problem("about", "Formerly Northwind Labs.", other_orgs=["Northwind Labs"])
    # a text is shown as text: markup and a link are not refused, they are never drawn as markup (the console's own test)
    assert ol.text_problem("about", '<script>alert(1)</script> <a href="https://x.example">us</a>') is None


@pytest.mark.parametrize("color,ok", [("#12ab9f", True), ("#ffffff", True), ("#6b7a90", True), ("#141d2d", False), ("#1e2a3d", False),
                                      ("#000000", False), ("#333333", False), ("red", False), ("#12ab9", False)])
def test_a_colour_must_be_seen_on_the_consoles_ground(color, ok):
    why = ol.color_problem(color)
    assert (why is None) == ok, (color, why, ol.contrast(color) if ol.HEX_COLOR.match(color) else None)
    if not ok and ol.HEX_COLOR.match(color):
        assert "take a lighter one" in why and why.endswith("(accent_color)")


def test_contrast_is_the_wcag_ratio():
    assert ol.contrast("#ffffff", "#000000") == pytest.approx(21.0, abs=0.01)
    assert ol.contrast("#141d2d", "#141d2d") == pytest.approx(1.0)


def test_look_shows_only_what_the_checker_accepts_today_and_the_welcome_to_members():
    settings = {"branding": {"tagline": "We build bridges", "accent_color": "#12AB9F", "logo_url": "https://x.example/l.png"},
                "console_texts": {"welcome": "Hello team", "about": "We make tools.", "work_with_us": "Write to our agent.", "landing.tagline": "old"}}
    assert ol.look(settings, members=True) == {"tagline": "We build bridges", "accent_color": "#12ab9f", "welcome": "Hello team",
                                              "about": "We make tools.", "work_with_us": "Write to our agent."}
    assert "welcome" not in ol.look(settings, members=False)
    old = {"branding": {"tagline": "Visit https://x.example", "accent_color": "#000000"}, "console_texts": {"about": f"bad{RLO}"}}
    assert ol.look(old, members=True) == {"tagline": None, "accent_color": None, "welcome": None, "about": None, "work_with_us": None}
    assert ol.look(None, members=False) == {"tagline": None, "accent_color": None, "about": None, "work_with_us": None}


@pytest.mark.parametrize("kind,target,content,words", [
    ("branding", "branding", {"tagline": "One\nTwo"}, "(tagline)"),
    ("branding", "branding", {"tagline": "Visit www.example.org"}, "web address"),
    ("branding", "branding", {"accent_color": "#141d2d"}, "take a lighter one"),
    ("console_text", "landing.tagline", {"text": "Hello"}, "welcome, about, work_with_us"),
    ("console_text", "about", {"text": f"We {LRM}build"}, "control or direction"),
    ("console_text", "welcome", {"text": "The official team of this registry"}, "speaks for this registry"),
])
def test_the_checker_refuses_each_before_the_vote(kind, target, content, words):
    with pytest.raises(cc.ContentRefused) as e:
        cc.check_content(kind, target, content, org_id="org-1")
    assert words in e.value.sentence, e.value.sentence


def test_the_checker_refuses_another_listed_organizations_name_it_is_given():
    with pytest.raises(cc.ContentRefused) as e:
        cc.check_content("branding", "branding", {"tagline": "Northwind Labs, but cheaper"}, org_id="org-1", other_orgs=["Northwind Labs"])
    assert "another organization" in e.value.sentence
    assert cc.check_content("console_text", "about", {"text": "We make tools."}, org_id="org-1", other_orgs=["Northwind Labs"])["ok"]
