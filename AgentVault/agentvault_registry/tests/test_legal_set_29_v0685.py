"""V0685: legal set 2.9, the Federation Operator Terms 1.4 and the Software License Notice 2.6: who issues which license and who sets its price.

The licence model the texts now state: the network's issuer signs each frame's license, at the frame's request, with a plan that follows the declared
category, and decides what frame licenses cost (free of charge today; a later cost-covering fee for enterprises and public authorities stays as it was).
A frame runs its own trust root, signs the licenses of its own operators under its own operator policy and sets their price, for cloud-hosted and
self-hosted operators alike; the network's issuer takes no part in setting their price or terms. An operator stays within its frame's limits; for a registry
connected to the network the intra-registry transfer fee's rates and destination are fixed by the network and its velocity target lies within a
published range (core/base_network_params.py). Hosting is a separate service from a license.

Suite rules (Terms § 10.2, Operator Terms § 12.1; sets 2.4 and 2.7 as the pattern): a material change to the Operator Terms is a new set; they take a
new version, bind existing operators 30 days after publication, and operators accept them again;
the Software License Notice takes a new version and takes effect on publication; the German suite has neither page, so it does not change there.
V0686 (the Maintainer's two approvals, 2026-12-13 for the safety sentence and 2026-12-15 19:52Z for the operator wording): the same set carries the Terms 2.7
(§ 3.6) and the Risk Notice 2.5 (§ 5, fourth item), the one sentence that the platform is not a safety function, in both languages. The Terms take a new version
and bind existing members 30 days after publication (every account accepts them again); the Risk Notice is not an accepted document and takes effect on publication.
RED on the V0685 cut 8 tip (dd8564e7b): the set is 2.8, the Operator Terms 1.3, the License Notice 2.5, and § 2.1 has the network's issuer sign
every license.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import pathlib
import re

import pytest

from agentvault_registry.core import legal_versions as lv

_REG = pathlib.Path(__file__).resolve().parents[1]
_LEGAL = _REG / "src/agentvault_registry/static/new_registry_frontend/src/content/legal"
if not _LEGAL.is_dir():                     # the image layout
    _LEGAL = pathlib.Path("/app/src/agentvault_registry/static/new_registry_frontend/src/content/legal")
EN, DE = (_LEGAL / "suiteV2.ts").read_text(encoding="utf-8"), (_LEGAL / "suiteV2.de.ts").read_text(encoding="utf-8")


def _page(text: str, page: str) -> str:
    m = re.search(rf"(?m)^  {page}: \{{\n(.*?)(?=^  [a-zA-Z]+: \{{\n|\Z)", text, re.S)
    assert m, page
    return m.group(1)


def _const(text: str, name: str) -> str:
    m = re.search(rf"(?m)^(?:export )?const {name} = '([^']+)'", text)
    assert m, name
    return m.group(1)


def _sub(page: str, title: str) -> str:
    m = re.search(r"\{ title: '" + re.escape(title) + r"'[^`]*`((?:[^`\\]|\\.)*)`", page)
    assert m, title
    return m.group(1)


def _section(page: str, number: str) -> str:
    m = re.search(r"number: '" + re.escape(number) + r"',\s*title: '[^']*',\s*content: `((?:[^`\\]|\\.)*)`", page)
    assert m, number
    return m.group(1)


def _version(text: str, page: str) -> str:
    return re.search(r"version: '([\d.]+)'", _page(text, page)).group(1)


def label(d: dt.date) -> str:
    return f"{d.day} {d.strftime('%B')} {d.year}"


OPS = _page(EN, "operators")


def test_the_set_is_29_the_operator_terms_14_and_the_license_notice_26():
    from agentvault_registry.config import settings
    assert lv.DOCUMENTS_VERSION == "2.9" and _const(EN, "LEGAL_DOCUMENTS_VERSION") == "2.9"
    assert _version(EN, "operators") == "1.4" and lv.OPERATOR_TERMS_SET_VERSION == "2.9"   # operators accept them again
    assert _version(EN, "license") == "2.6"
    assert lv.ACCEPTABLE_DOCUMENTS == {"terms": "2.7", "operators": "2.9", "age18": "1"}
    assert lv.TOS_VERSION == settings.TOS_VERSION == "2.7" and lv.TERMS_SET_VERSION == "2.9"   # the Terms 2.7 came with this set: every account accepts them again
    for page, v in (("terms", "2.7"), ("privacy", "2.6"), ("cookies", "2.4"), ("disclaimer", "2.5"), ("dpa", "2.3"), ("sla", "2.3"),
                    ("evaluation", "1.1"), ("imprint", "2.3")):
        assert _version(EN, page) == v, page
    # the German suite carries two of the changed pages (the Terms and the Risk Notice) and neither operator page
    assert (_version(DE, "terms"), _version(DE, "disclaimer"), _version(DE, "privacy"), _version(DE, "cookies")) == ("2.7", "2.5", "2.6", "2.4")
    assert not re.search(r"(?m)^  (operators|license): \{", DE)


def test_one_pair_of_dates_thirty_days_apart_in_step_in_both_places():
    from agentvault_registry.routers import legal
    pub, eff = dt.date.fromisoformat(lv.PUBLISHED), dt.date.fromisoformat(lv.EFFECTIVE)
    assert eff - pub == dt.timedelta(days=30) and lv.EFFECTIVE_LABEL == label(eff)
    assert (lv.OPERATOR_TERMS_EFFECTIVE, lv.OPERATOR_TERMS_EFFECTIVE_LABEL) == (lv.EFFECTIVE, label(eff))
    assert _const(EN, "LEGAL_PUBLISHED") == label(pub) and _const(EN, "EFFECTIVE_29") == label(eff)
    assert re.search(r"export const LEGAL_EFFECTIVE = EFFECTIVE_29\b", EN)
    assert re.search(r"effectiveDate: EFFECTIVE_29\b", OPS)                              # the Operator Terms: after the notice
    assert re.search(r"effectiveDate: LEGAL_PUBLISHED\b", _page(EN, "license"))         # not a document people accept: on publication
    assert re.search(r"effectiveDate: PUBLISHED_28\b", _page(EN, "privacy"))            # set 2.8's page keeps its day
    assert re.search(r"effectiveDate: EFFECTIVE_29\b", _page(EN, "terms")) and lv.TERMS_EFFECTIVE == eff.isoformat()      # the Terms 2.7: after the notice
    assert re.search(r"effectiveDate: LEGAL_PUBLISHED\b", _page(EN, "disclaimer"))                                         # the Risk Notice 2.5: on publication
    assert (lv.TERMS_EFFECTIVE_LABEL, lv.TERMS_SET_VERSION) == (label(eff), "2.9")
    months = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"]
    assert _const(DE, "PUBLISHED_29_DE") == f"{pub.day}. {months[pub.month - 1]} {pub.year}" and _const(DE, "EFFECTIVE_29_DE") == f"{eff.day}. {months[eff.month - 1]} {eff.year}"
    assert re.search(r"effectiveDate: EFFECTIVE_29_DE\b", _page(DE, "terms")) and re.search(r"effectiveDate: PUBLISHED_29_DE\b", _page(DE, "disclaimer"))
    assert pub > dt.date(2026, 12, 9)                                                     # after set 2.8
    cfg = asyncio.run(legal.legal_config())
    assert cfg["documents_version"] == "2.9" and cfg["documents"]["operators"] == "2.9"
    assert cfg["documents_effective"] == {"terms": eff.isoformat(), "operators": eff.isoformat()}
    assert cfg["documents_effective_label"] == {"terms": label(eff), "operators": label(eff)}


def test_21_the_network_issuer_signs_frame_licenses_and_a_frame_signs_its_operators():
    from agentvault_registry.services import federation_licence as fl
    s = _sub(OPS, "2.1 Federation license")
    assert ("A frame license is issued at the frame's request as a certificate signed by the network's issuer; it names your registry and a plan "
            "that follows the category you declare in your frame request.") in s
    assert ("An operator license is issued by the operator's frame as a certificate signed by that frame; its plan and term follow the frame's "
            "own operator policy, and operators declare no category.") in s
    assert "The license is issued as a certificate signed by the network's issuer" not in s
    assert "receive a frame license without an end date" in s and "receive a frame license for twelve months from issue" in s
    # what the code does: the categories are the network's plans, perpetual or twelve months
    assert {p: fl.NETWORK_PLANS[p] for p in ("private", "educational", "research", "non-profit", "enterprise", "government")} == {
        "private": None, "educational": None, "research": None, "non-profit": None, "enterprise": 365, "government": 365}


def test_an_operator_license_follows_the_frames_own_policy(monkeypatch):
    """The plan and the term of an operator license are the frame's own settings (services/federation_licence.operator_policy)."""
    from agentvault_registry.services import federation_licence as fl
    monkeypatch.delenv("FEDERATION_OPERATOR_LICENCE_PLAN", raising=False)
    monkeypatch.delenv("FEDERATION_OPERATOR_LICENCE_DAYS", raising=False)
    assert fl.operator_policy() == {"plan": "operator-free", "days": None}
    monkeypatch.setenv("FEDERATION_OPERATOR_LICENCE_PLAN", "operator-standard")
    monkeypatch.setenv("FEDERATION_OPERATOR_LICENCE_DAYS", "90")
    assert fl.operator_policy() == {"plan": "operator-standard", "days": 90}


def test_23_each_frame_runs_its_own_trust_root():
    s = _sub(OPS, "2.3 Identity")
    assert s == ("Each frame runs its own trust root (SPIFFE/SPIRE) for the cryptographic workload identities used for mutual TLS within the "
                 "federation. An operator receives its workload identity from its frame.")


def test_24_frame_licenses_as_today_and_an_operator_license_priced_by_its_frame():
    s = _sub(OPS, "2.4 Cost")
    assert s.startswith("Frame licenses are currently issued free of charge, with no revenue share.")
    # today's frame license terms stand as they were
    assert ("For enterprises and public authorities, a fee for later license terms may be introduced: it is planned only to cover the costs of "
            "operating the network, not to make a profit, and it is not in place yet.") in s
    assert "never to a term already running" in s
    assert ("The price and terms of an operator license are its frame's own, for cloud-hosted and self-hosted operators alike; the network's "
            "issuer sets no price for operator licenses and takes no part in setting their price or terms.") in s
    assert s.endswith("Fees your registry charges its own users (within § 4.6) are yours.")


def test_44_an_operator_stays_within_its_frames_limits():
    s = _sub(OPS, "4.4 Canonical parameters and jurisdiction profile")
    new = "If your registry is an operator of a frame, you also keep it within the limits that frame sets."
    # after the network's bounds and their drift, before the jurisdiction profile ("these parameters" stays the network's)
    assert s.index("must be corrected within the applicable grace period.") < s.index(new) < s.index("Your registry's jurisdiction profile")
    assert s.endswith("A regulatory certificate signed by a regulator frame (§ 4.11) is that authority's statement, not the Provider's.")


def test_46_names_the_fee_values_the_network_fixes_and_the_range_it_publishes():
    from agentvault_registry.core import base_network_params as bnp
    s = _sub(OPS, "4.6 Registry economics you control")
    rng = bnp.BOUNDED_PARAMS["transaction_fees.velocity_target"]
    assert ("For a registry connected to the network, the base rate, the maximum rate, the velocity scaling and the destination of the "
            "intra-registry transfer fee are fixed values the network sets, and its velocity target may be set within the range the network "
            f"publishes (currently {rng['min']} to {rng['max']}).") in s
    # what core/base_network_params.py says: the four are locked values, the velocity target is a range and nothing else of the fee is
    fixed = ("transaction_fees.base_rate_percent", "transaction_fees.max_rate_percent", "transaction_fees.velocity_scaling_factor",
             "transaction_fees.destination")
    assert all(k in bnp.LOCKED_PARAMS and k not in bnp.BOUNDED_PARAMS for k in fixed)
    assert [k for k in bnp.LOCKED_PARAMS if k.startswith("transaction_fees.")] == list(fixed)
    assert [k for k in bnp.BOUNDED_PARAMS if k.startswith("transaction_fees.")] == ["transaction_fees.velocity_target"]
    assert rng == {"min": 0.5, "max": 2.0}


def test_46_the_guild_example_is_what_the_code_charges(monkeypatch):
    from agentvault_registry.routers import guild
    assert "(for example the Guild settlement fee: default 2.5%, hard cap 20%)" in _sub(OPS, "4.6 Registry economics you control")
    monkeypatch.delenv("GUILD_FEE_BPS", raising=False)
    assert guild._fee_bps() == 250
    monkeypatch.setenv("GUILD_FEE_BPS", "5000")
    assert guild._fee_bps() == 2000


def test_8_free_of_charge_is_qualified_and_hosting_is_apart():
    s = _section(OPS, "§ 8")
    assert s.startswith("The federation services, images, and tooling are currently provided free of charge; § 2.4 states when a fee may apply. "
                        "Where they are provided free of charge, statutory warranty for gratuitous services applies:")
    assert ("Hosting is a separate service from a license: a frame that hosts operators or frames offers hosting under its own conditions.") in s
    assert "are provided free of charge. Statutory" not in s


def test_license_notice_4_names_the_access_a_frame_grants_its_operators():
    s = _section(_page(EN, "license"), "§ 4")
    sentence = ("A frame grants its own operators their access to the network through the operator licenses it issues under its own operator "
                "policy (Federation Operator Terms § 2.1).")
    assert s.index("and can be conditioned there.") < s.index(sentence) < s.index("Under those terms,")


def test_the_change_log_lists_2_9_first_with_its_pair():
    changes = _page(EN, "changes")
    assert changes.index("number: '2.9'") < changes.index("number: '2.8'") < changes.index("number: '2.7'")
    m = re.search(r"number: '2\.9',\s*title: `([^`]+)`,\s*plain: `([^`]+)`(.*?)\n      \},", changes, re.S)
    assert m
    title, plain, items = m.groups()
    assert "${LEGAL_PUBLISHED}" in title and "${EFFECTIVE_29}" in title
    assert "(Terms of Service 2.7, Risk Notice 2.5, Federation Operator Terms 1.4, Software License Notice 2.6)" in title
    # both parts, said to everyone: the safety sentence for all, the license wording for operators; who accepts what again, and which pages take effect on publication
    assert "not a safety function" in plain and "For operators of a registry that connects to the network" in plain and "Nothing changes for anyone" not in plain
    assert "asked to accept the Terms (and, if you operate a registry, the Federation Operator Terms) at your next login" in plain and "${EFFECTIVE_29}" in plain
    assert "The Risk Notice 2.5 and the Software License Notice 2.6 take effect on publication" in plain
    for ref in ("Terms § 3.6", "Risk Notice § 5", "Federation Operator Terms § 2.1", "§ 2.3", "§ 2.4", "§ 4.4", "§ 4.6", "§ 8", "Software License Notice § 4"):
        assert ref in items, ref


def test_the_new_texts_carry_no_dash():
    new = [_sub(OPS, "2.1 Federation license"), _sub(OPS, "2.3 Identity"), _sub(OPS, "2.4 Cost"),
           _sub(OPS, "4.4 Canonical parameters and jurisdiction profile"), _sub(OPS, "4.6 Registry economics you control"), _section(OPS, "§ 8"),
           _section(_page(EN, "license"), "§ 4"), _sub(_page(EN, "terms"), "3.6 Compliance with your own obligations"),
           re.search(r"number: '2\.9',.*?\n      \},", _page(EN, "changes"), re.S).group(0)]
    for t in new:
        assert "\u2014" not in t and "\u2013" not in t, t[:60]


# ---- the daily notice: the Operator Terms moved, so the accounts bound by them hear it once ----------------------------------------------

class _Redis:
    def __init__(self, kv=None):
        self.kv = dict(kv or {})

    async def get(self, k):
        return self.kv.get(k)

    async def set(self, k, v, **kw):
        self.kv[k] = v
        return True


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return list(self._rows)


class _DB:
    def __init__(self, *answers):
        self.answers, self.sql = list(answers), []

    async def execute(self, stmt, params=None):
        self.sql.append(str(stmt))
        return _Rows(self.answers.pop(0) if self.answers else [])


class _Told(list):
    pass


@pytest.fixture
def told(monkeypatch):
    from agentvault_registry.background_tasks import leader, push_notify
    out, claimed, box = _Told(), set(), {"r": _Redis()}

    async def _redis():
        return box["r"]

    async def _once(key, type_key, devs, **kw):
        if key in claimed:
            return 0
        claimed.add(key)
        out.append((key, type_key, tuple(devs), kw.get("message")))
        return len(list(devs))
    monkeypatch.setattr(leader, "get_redis", _redis)
    monkeypatch.setattr(push_notify, "notify_once", _once)
    out.box = box
    return out


@pytest.mark.parametrize("marks", ["the marks of set 2.8", "only the mark of set 2.7"])
def test_a_registry_that_announced_operator_terms_13_tells_the_bound_accounts_about_14(told, marks):
    from agentvault_registry.services import security_notices as sn
    told.box["r"] = _Redis({sn._DOC_MARKS["terms"]: lv.TOS_VERSION, sn._DOC_MARKS["operators"]: "2.7"} if marks == "the marks of set 2.8"
                           else {sn._LEGAL_MARK: "2.7", sn._DOC_MARKS["terms"]: lv.TOS_VERSION})   # the Terms already told: their own pass is the next test
    # answers in order: operator applications' developers, frame requests' developers, who accepted the served version, who is live
    db = _DB([(11,), (12,)], [(13,)], [(12,)], [(11,), (12,), (13,)])
    assert asyncio.run(sn.tell_terms_updated(db)) == 2
    (key, _t, devs, msg), = told
    assert key == "legal.terms_updated:operators:2.9" and devs == (11, 13)
    assert "Federation Operator Terms" in msg and lv.OPERATOR_TERMS_EFFECTIVE_LABEL in msg
    assert (told.box["r"].kv[sn._DOC_MARKS["terms"]], told.box["r"].kv[sn._DOC_MARKS["operators"]]) == (lv.TOS_VERSION, "2.9")
    assert asyncio.run(sn.tell_terms_updated(_DB())) == 0 and len(told) == 1         # once


# ---- the Terms 2.7 and the Risk Notice 2.5: the platform is not a safety function (V0686 86-PC) ------------------------------------------

SAFETY_EN = ("not a safety function: it does not replace a hardware emergency stop, a safety-rated stop or a machine's safety controller, and the safety, "
             "the conformity assessment and the CE marking of a machine, a robot or any other physical equipment stay with its manufacturer and integrator.")
SAFETY_DE = ("keine Sicherheitsfunktion: Sie ersetzt weder einen Hardware-Not-Halt noch eine sicherheitsgerichtete Stoppfunktion noch die Sicherheitssteuerung einer Maschine, "
             "und die Sicherheit, die Konformitätsbewertung und die CE-Kennzeichnung einer Maschine, eines Roboters oder sonstiger physischer Ausrüstung bleiben beim "
             "Hersteller und beim Integrator.")


def test_the_safety_sentence_is_in_terms_36_and_the_risk_notice_in_both_languages_and_nowhere_else():
    t36 = _sub(_page(EN, "terms"), "3.6 Compliance with your own obligations")
    assert t36.rstrip().endswith("The Platform is " + SAFETY_EN)
    risk = _page(EN, "disclaimer")
    sec5 = re.search(r"number: '5',\s*title: 'Autonomous agents make mistakes',\s*items: \[(.*?)\n        \],", risk, re.S).group(1)
    assert "The platform is " + SAFETY_EN in sec5 and sec5.count("safety function") == 1
    t36_de = _sub(_page(DE, "terms"), "3.6 Einhaltung Ihrer eigenen Pflichten")
    assert t36_de.rstrip().endswith("Die Plattform ist " + SAFETY_DE)
    sec5_de = re.search(r"title: 'Autonome Agenten machen Fehler',\s*items: \[(.*?)\n        \],", _page(DE, "disclaimer"), re.S).group(1)
    assert "Die Plattform ist " + SAFETY_DE in sec5_de and sec5_de.count("Sicherheitsfunktion") == 1
    for page in ("privacy", "cookies", "dpa", "sla", "evaluation", "imprint", "operators", "license"):    # the sentence is not copied anywhere else
        assert "safety function" not in _page(EN, page), page
    assert re.search(r"\bCE\b", t36) and "\u2014" not in t36 and "\u2013" not in t36


def test_a_registry_that_last_told_set_28_tells_the_terms_27_and_the_operator_terms_14_each_with_its_own_version_and_day(told):
    """The first daily pass after V0686: the Terms mark reads 2.6 and the Operator Terms mark 2.7 (set 2.8's), so both are said now, once each."""
    from agentvault_registry.services import security_notices as sn
    told.box["r"] = _Redis({sn._DOC_MARKS["terms"]: "2.6", sn._DOC_MARKS["operators"]: "2.7"})
    # answers in order: every developer and the Terms they accepted; then the operator pass: applications, frame requests, who accepted the served version, who is live
    db = _DB([(6, "2.6"), (7, lv.TOS_VERSION), (8, None)], [(11,), (12,)], [(13,)], [(12,)], [(11,), (12,), (13,)])
    assert asyncio.run(sn.tell_terms_updated(db)) == 4
    (k1, _t1, devs1, msg1), (k2, _t2, devs2, msg2) = told
    assert (k1, devs1) == ("legal.terms_updated:terms:2.7", (6, 8)) and (k2, devs2) == ("legal.terms_updated:operators:2.9", (11, 13))
    assert "Version 2.7 of the Terms takes effect on " + lv.TERMS_EFFECTIVE_LABEL in msg1
    assert "Federation Operator Terms" in msg2 and lv.OPERATOR_TERMS_EFFECTIVE_LABEL in msg2
    assert (told.box["r"].kv[sn._DOC_MARKS["terms"]], told.box["r"].kv[sn._DOC_MARKS["operators"]]) == ("2.7", "2.9")
    assert asyncio.run(sn.tell_terms_updated(_DB())) == 0 and len(told) == 2          # once


def test_the_license_terms_tag_moves_with_the_operator_terms_set(monkeypatch):
    """The `terms` a new license carries read `fot-2.2` since the first licenses; they now follow the set in which the Operator Terms took their version."""
    from agentvault_registry.services import federation_licence as fl
    monkeypatch.delenv("FEDERATION_LICENCE_TERMS", raising=False)
    assert fl.terms_version() == f"fot-{lv.OPERATOR_TERMS_SET_VERSION}" == "fot-2.9"
    monkeypatch.setenv("FEDERATION_LICENCE_TERMS", "fot-frame")
    assert fl.terms_version() == "fot-frame"                              # a frame's own setting still wins
    monkeypatch.setenv("FEDERATION_LICENCE_TERMS", "")
    assert fl.terms_version() == "fot-2.9"                                # empty is unset
