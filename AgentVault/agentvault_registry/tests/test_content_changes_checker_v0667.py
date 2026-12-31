"""V0667 D5 (order gwo_d238dcda72add8e05b6d657b): the fast lane's CHECKER, our validation of an organization's content change before its ballot counts
(services/content_changes.check_content; DESIGN_2026-11-15_DISTRIBUTIONS.md section 2, item 1, and the order's build item 2).

  five kinds   kit (a migration kit's files), proxy_spec (the proxy.yaml of one of the organization's templates), policy_value (one key of the
               organization's settings catalog), console_text (one text of the organization's console), branding (its tagline, accent, logo)
  the checks   the schema of its kind; the destinations rule of a kit and a proxy spec (the library's own check_kit); no secret in the text
               (the credential shapes the audit trail screens, and the key-named secrets of a kit); its size
  a refusal    names the rule and the field, never the value, and is raised before anything is written or any vote is cast
"""
from __future__ import annotations

import pytest

from tests.test_workflow_templates_kit_v0664 import MANIFEST, PROXY, kit

from agentvault_registry.services import content_changes as cc

ORG = "org-1"
TEMPLATE = {"id": "wtpl_x", "source_org_id": ORG, "visibility": "org", "kind": "migration"}


def check(kind, target, content, **kw):
    kw.setdefault("org_id", ORG)
    if kind in ("kit", "proxy_spec"):
        kw.setdefault("template", TEMPLATE)
        kw.setdefault("latest_files", kit())
    return cc.check_content(kind, target, content, **kw)


def refused(kind, target, content, *bits, **kw):
    with pytest.raises(cc.ContentRefused) as e:
        check(kind, target, content, **kw)
    for b in bits:
        assert b in e.value.sentence, (b, e.value.sentence)
    return e.value


def test_the_kinds_are_the_whole_list():
    assert cc.KINDS == ("kit", "proxy_spec", "policy_value", "console_text", "branding", "compliance_pack")
    refused("code", "x", {}, "kind")


def test_a_good_kit_passes_and_its_verdict_names_the_rules_it_ran():
    v = check("kit", "wtpl_x", {"files": kit()})
    assert v["ok"] is True and v["kind"] == "kit"
    assert {"schema", "destinations", "secrets", "size"} <= set(v["rules"])
    assert v["bytes"] > 0


def test_a_kit_with_a_written_out_secret_is_refused_naming_the_path_and_never_the_value():
    bad = kit(**{"proxy.yaml": PROXY.replace('password: "env:SOURCE_PASSWORD"', 'password: "hunter2hunter2"')})
    e = refused("kit", "wtpl_x", {"files": bad}, "password")
    assert "hunter2" not in e.sentence


def test_a_kit_naming_a_destination_of_its_own_is_refused_by_the_destinations_rule():
    bad = kit(**{"proxy.yaml": PROXY.replace('table: "${TARGET_TABLE}"', 'table: "${TARGET_TABLE}", host: "db.internal.example.org"')})
    refused("kit", "wtpl_x", {"files": bad})


def test_a_kit_over_the_size_cap_is_refused():
    bad = kit(**{"README.md": "x" * (300 * 1024)})
    refused("kit", "wtpl_x", {"files": bad})


def test_a_proxy_spec_replaces_the_proxy_yaml_of_the_latest_version_and_the_whole_kit_is_checked():
    v = check("proxy_spec", "wtpl_x", {"proxy_yaml": PROXY.replace("batch", "batch")})
    assert v["ok"] is True
    assert v["files"]["proxy.yaml"] == PROXY and v["files"]["migration.yaml"] == MANIFEST      # the rest of the kit stays as it was
    refused("proxy_spec", "wtpl_x", {"proxy_yaml": PROXY.replace('table: "${TARGET_TABLE}"', 'table: "${TARGET_TABLE}", host: "db.internal.example.org"')})   # a destination of its own


def test_a_template_that_is_not_the_organizations_own_is_refused_for_a_kit_and_a_proxy_spec():
    other = {**TEMPLATE, "source_org_id": "org-2"}
    refused("kit", "wtpl_x", {"files": kit()}, "own", template=other)
    refused("proxy_spec", "wtpl_x", {"proxy_yaml": PROXY}, "own", template=other)
    refused("kit", "wtpl_x", {"files": kit()}, "own", template={**TEMPLATE, "source_org_id": None})
    refused("kit", "wtpl_x", {"files": kit()}, "template", template=None)


def test_a_policy_value_is_one_key_of_the_organizations_own_catalog_and_validated_as_the_settings_form_does():
    v = check("policy_value", "liability.mode", {"value": "shadow"})
    assert v["ok"] and v["after"] == "shadow"
    refused("policy_value", "liability.mode", {"value": "bogus-tier"}, "liability.mode")
    refused("policy_value", "contract_offer_ttl_days", {"value": 9999}, "contract_offer_ttl_days")
    refused("policy_value", "name", {"value": "Another Name"}, "not")                 # a column of the organization, not a policy value
    refused("policy_value", "frame.fee_bps", {"value": 5}, "not")                      # nothing global
    refused("policy_value", "liability.mode", {"value": "shadow", "extra": 1}, "field")


def test_a_console_text_has_a_key_a_text_and_no_secret_in_it():
    v = check("console_text", "about", {"text": "Ship the quiet kind of release."})
    assert v["ok"] and v["after"] == "Ship the quiet kind of release."
    refused("console_text", "Landing Tagline!", {"text": "x"}, "key")
    refused("console_text", "about", {"text": ""}, "text")
    refused("console_text", "about", {"text": "y" * 601}, "text")
    e = refused("console_text", "about", {"text": "our key is " + "avreg" + "_abcdefghijklmnopqrstuvwxyz0123456789"}, "secret")
    assert "avreg" + "_abcdefghijkl" not in e.sentence
    refused("console_text", "about", {"text": "-----BEGIN RSA " + "PRIVATE KEY-----\nMIIB\n-----END RSA " + "PRIVATE KEY-----"}, "secret")   # built here: no key header sits in the source


def test_a_branding_change_names_a_tagline_an_accent_or_a_logo_and_each_is_validated():
    v = check("branding", "branding", {"tagline": "Lyceum", "accent_color": "#12ab9f", "logo_url": "https://lyceum.example.org/logo.svg"})
    assert v["ok"] and v["after"]["accent_color"] == "#12ab9f"
    refused("branding", "branding", {}, "branding")
    refused("branding", "branding", {"accent_color": "red"}, "accent_color")
    refused("branding", "branding", {"logo_url": "http://lyceum.example.org/logo.svg"}, "logo_url")
    refused("branding", "branding", {"logo_url": "https://user:pw@lyceum.example.org/logo.svg"}, "logo_url")
    refused("branding", "branding", {"tagline": "x" * 201}, "tagline")
    refused("branding", "branding", {"tagline": "ok", "background": "#fff"}, "field")


def test_a_target_a_kind_does_not_take_is_refused():
    refused("branding", "something-else", {"tagline": "x"}, "target")


def test_a_whole_change_over_64_kib_is_refused_whatever_its_kind():
    refused("console_text", "work_with_us", {"text": "z" * 70000}, "size")


def test_every_refusal_carries_a_code_a_sentence_and_a_reason_list():
    e = refused("branding", "branding", {"accent_color": "red"})
    assert e.code == "checker_refused" and e.sentence and e.reasons and all(isinstance(r, str) for r in e.reasons)


# ── the governing registry: every step and every write of the fast lane asks first (the authority order gwo_e086b25f868da7ec9fce9fd2) ────────────────────────────────

def test_every_step_of_the_flow_and_every_write_of_the_store_asks_the_governing_registry_first():
    import inspect
    flow_writes = {"propose", "vote", "withdraw", "undo"}
    # the reads: a change, a list, and (91-OL) a look change's picture, each readable as the change is
    steps = {n for n, f in inspect.getmembers(cc.ContentChangeFlow, inspect.iscoroutinefunction) if not n.startswith("_") and n not in ("view", "list", "logo")}
    assert steps == flow_writes, f"a flow step without a gate test: {sorted(steps ^ flow_writes)}"
    # 91-OL2 (DESIGN_91OL.md, "A look for every organization"): the change is read first, and its line decides the gate: a line's change asks the
    # governing registry before anything else is read or written; a look change without a line is its organization's own and asks none
    for n in flow_writes - {"propose"}:
        src = inspect.getsource(getattr(cc.ContentChangeFlow, n))
        after = src[src.index("row = await self._row(cid)\n") + len("row = await self._row(cid)\n"):]
        first_read = min(i for i in (after.find("self._row("), after.find("self.s."), after.find("self._checked("), after.find("self._line(")) if i >= 0)
        assert 0 <= after.find("await self._governing()") < first_read, f"{n} does not call the gate right after it read the change"
        assert src.find("self.s.") > src.find("await self._governing()"), f"{n} reads the store before the gate"
    src = inspect.getsource(cc.ContentChangeFlow.propose)
    line = src[src.index("        else:\n"):]          # every other kind, and a look change into a line
    first_read = min(i for i in (line.find("self.s."), line.find("self._checked(")) if i >= 0)
    assert 0 <= line.find("await self._governing()") < first_read, "a proposal into a line does not call the gate first"
    assert "self._scope(free)" in inspect.getsource(cc.ContentChangeFlow._row), "the change read sets the store's scope"
    assert "if self.line_free:" in inspect.getsource(cc.DbStore.check_governing)
    assert inspect.getsource(cc._line_free).count("code_distribution_id") == 1 and "LOOK_KINDS" in inspect.getsource(cc._line_free)
    gated = {"insert", "update", "add_vote", "apply", "undo", "claim_apply", "_keep_logo",      # 91-OL: the logo an apply replaces, kept with the change
             "take_back"}                                                                    # 91-OL3: the registry's take-back of some parts of a look
    writes = {n for n, f in inspect.getmembers(cc.DbStore, inspect.isfunction)
              if any(w in inspect.getsource(f) for w in ("self.db.add(", "self.db.commit(", "store.insert_version(", "store.update_template(", "_set_settings("))
              and n not in ("_set_settings", "_announce")}       # _announce only reads (does the change name a room?) and ends that read; the card it asks for writes through the chat service
    assert writes <= gated, f"writes of the store without the gate: {sorted(writes - gated)}"
    for n in gated:
        assert "await self.check_governing()" in inspect.getsource(getattr(cc.DbStore, n)), n


async def _refused_on_a_registry_that_does_not_govern(monkeypatch, call):
    from agentvault_registry.services import code_authority as ca
    monkeypatch.setattr(ca, "own_name", lambda: "asia")
    monkeypatch.setenv(ca.ENV, "eu")
    with pytest.raises(cc.CodeChangeRefusal) as e:
        await call(cc.DbStore(None))                          # no database: a write that got past the gate would fail on None, not with the sentence
    assert e.value.code == "code_change_not_governed_here"


@pytest.mark.asyncio
@pytest.mark.parametrize("name,args", [("insert", ({},)), ("update", ("c",)), ("add_vote", ({},)), ("apply", ("o", "console_text", "k", {}, {}, "t")),
                                       ("undo", ("o", "console_text", "k", None, None)), ("take_back", ("o", "console_text", "k", None, None, ["text"]))])
async def test_each_write_of_the_store_refuses_with_the_sentence_before_it_touches_the_database(monkeypatch, name, args):
    await _refused_on_a_registry_that_does_not_govern(monkeypatch, lambda s: getattr(s, name)(*args))


# ── V0667 D7 (order gwo_0f317438b7dfc6dfacd3e9b7): the compliance pack, the sixth kind ─────────────────────────────────────────────────────────────────────────────
# A regulator's rules as policy within the allowed set: data residency (regions), retention (days), approval thresholds (amounts), reporting (an interval and a label).
# Proposed, checked and voted like any content change; applied to the organization's own space (organizations.settings.compliance_packs[name]).

PACK = {"rules": {"data_residency": {"regions": ["de", "fr"]}, "retention": {"audit_log_days": 300, "chat_message_days": 365},   # V0673 73-P1: within the 365-day cap
                  "approval_thresholds": {"payment_amount": 5000, "contract_amount": 25000}, "reporting": {"interval_days": 90, "label": "Quarterly report to the supervisor"}}}


def test_the_compliance_pack_is_the_sixth_kind():
    assert cc.KINDS[-1] == "compliance_pack" and len(cc.KINDS) == 6


def test_a_pack_inside_the_allowed_set_passes_and_its_verdict_carries_the_rules_it_will_apply():
    v = check("compliance_pack", "eu-retention", PACK)
    # V0673 73-P1: each rule is stored with the mode it was voted with, shadow when the pack names none
    assert v["ok"] is True and v["after"] == {r: {**b, "mode": "shadow"} for r, b in PACK["rules"].items()} and "allowed_set" in v["rules"]
    assert check("compliance_pack", "eu-retention", {"rules": {"retention": {"audit_log_days": 90}}})["ok"]


@pytest.mark.parametrize("rules,bit", [
    ({"data_sharing": {"partners": ["x"]}}, "data_sharing"),                                    # a rule outside the allowed set
    ({"retention": {"audit_log_days": 30}}, "audit_log_days"),                                  # below the allowed range
    ({"retention": {"audit_log_days": 5000}}, "audit_log_days"),
    ({"retention": {"backup_days": 100}}, "backup_days"),                                       # a sub-rule outside the allowed set
    ({"retention": {}}, "retention"),
    ({"data_residency": {"regions": []}}, "regions"),
    ({"data_residency": {"regions": ["Germany"]}}, "regions"),
    ({"data_residency": {"regions": ["de"] * 21}}, "regions"),
    ({"approval_thresholds": {"payment_amount": -1}}, "payment_amount"),
    ({"approval_thresholds": {"payment_amount": "lots"}}, "payment_amount"),
    ({"reporting": {"interval_days": 10}}, "interval_days"),
    ({"reporting": {"interval_days": 30, "label": "x" * 101}}, "label"),
    ({}, "rules"),
])
def test_a_pack_outside_the_allowed_set_is_refused_naming_the_rule(rules, bit):
    refused("compliance_pack", "eu-retention", {"rules": rules}, bit)


def test_a_pack_has_a_name_and_only_a_rules_field():
    refused("compliance_pack", "BaFin 2026", PACK, "name")
    refused("compliance_pack", "eu-retention", {**PACK, "extra": 1}, "field")
    refused("compliance_pack", "eu-retention", {"rules": "all"}, "rules")


def test_nothing_outside_the_fast_lane_reads_the_compliance_packs_so_no_rail_enforces_one():
    """The pack is a declaration (stored, voted, carried in the signed report) and the console says so in one sentence. That sentence is true only while no rail reads
    organizations.settings.compliance_packs: a rail that starts to must change this test and the sentence together.

    V0673 73-P1: the modules that name the packs are the checker, the content-change rail and the ONE reader the rails will call (services/pack_rules); and the rails
    that call that reader are listed here by name, so each order that makes a rule act (P2 onward) adds its rail to RAILS and changes chapter 40's sentence. P1 adds
    the reader and no rail; P2 the spend gate and the treasury's draw check (approval_thresholds)."""
    import ast
    import pathlib
    src = pathlib.Path(cc.__file__).resolve().parents[1]
    files = [p for p in src.rglob("*.py") if "static" not in p.parts]
    readers = sorted(str(p.relative_to(src)) for p in files if "compliance_packs" in p.read_text(encoding="utf-8"))
    # V0673 73-P8: main.py names the public registry-config's `compliance_packs_mode` field (the frame's switch, read through the route module): it reads no pack
    # V0673 73-P7: verifier/facts.py reads the stored packs for the independent verifier's two coherence rules. It imports nothing of the registry, enforces nothing
    # and only alerts, so it is a reader and no rail (it is not in RAILS below: it calls no pack_rules)
    # V0677 77-K1: the `compliance_packs_mode` field moved from main.py to services/registry_card_posture.py, the one function registry-config and the registry
    # card's posture block read; it names the frame's switch and reads no pack
    assert readers == ["services/compliance_packs.py", "services/content_changes.py", "services/pack_rules.py", "services/registry_card_posture.py",
                       "verifier/facts.py"], readers

    def calls_the_reader(p):
        for node in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and ((node.module or "").split(".")[-1] == "pack_rules" or any(a.name == "pack_rules" for a in node.names)):
                return True
            if isinstance(node, ast.Import) and any(a.name.split(".")[-1] == "pack_rules" for a in node.names):
                return True
        return False
    RAILS = ["background_tasks/audit_retention_worker.py",        # V0673 73-P4: retention.audit_log_days, the organization's own audit rows
             "background_tasks/chat_retention_sweeper.py",        # V0673 73-P3: retention.chat_message_days, the sweep of the organization's rooms
             "routers/federation_sync.py",                        # V0673 73-P5b: data_residency at the card export (the organization's cards to a peer outside its regions)
             "routers/guild.py",                                  # V0673 73-P5: data_residency at a Guild award (the poster organization's pack);
                                                                  # V0677 77-A11: agreed_tests at the same award
             "routers/org_compliance_pack.py",                    # V0673 73-P8: the organization's compliance-pack READ (members see the rules, the
                                                                  # counts and the holds; it acts on nothing, so no rule is enforced by it)
             "security.py", "services/chat_federation.py",        # ... and the delivery that states the window to the rooms' copies
             "services/chat_room_files.py",                       # V0674 74-AT: data_residency (and the room's enforced window) at a copy's file fetch
             "services/chat_rooms.py",                            # V0673 73-P5: data_residency at a room's invite and join
             "services/compliance_check_residency.py",            # V0679 79-CDP: data_residency against the peers' regions on the compliance poll;
                                                                  # enforcing touches the organization's own cards (74-RT's act), never the peer
             "services/content_changes.py",                       # V0674 74-RT: the pack write asks whether residency tightened, and touches the organization's cards
             "services/org_treasury.py",                          # V0673 73-P2: the spend gate (payments, contracts) and the treasury's draws
             "services/pack_report.py",                           # V0673 73-P6: reporting, the signed report on its interval
             "services/what_may_i.py"]                            # V0690 90-MY: tells an agent the threshold that holds its
                                                                  # payments; it reads and enforces nothing
    assert sorted(str(p.relative_to(src)) for p in files if p.name != "pack_rules.py" and calls_the_reader(p)) == RAILS
