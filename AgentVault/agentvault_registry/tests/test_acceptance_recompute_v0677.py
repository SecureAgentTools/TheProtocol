"""V0677 77-A2 (order gwo_9d33e05fe44058aabc754854; DESIGN_2026-11-25_AGREED_TESTS.md, part A2): rung 1, the schema and hash_match kinds
the registry recomputes itself (services/acceptance_recompute.py), without a database.

  - the release image carries a JSON Schema validator (found here, in the image, never installed by hand);
  - schema and hash_match were refused while A1 alone stood, and are accepted now, with their params checked at agreement: one digest
    for hash_match; for schema a small, well-formed object in a closed subset (no reference, no regular expression, no format, no
    unknown keyword, $schema only at the root);
  - the check: a pass and a fail for each kind, a reason that names the agreed schema's place and never the delivery's content, a bound
    counted in steps (deterministic) that counts what the library does, and the library's own answer unchanged by the meter;
  - what the worker controls (the delivery's size, its cost to check, its form) fails the test and never reads could_not_check, which
    stays for the agreement's or the registry's side (the review's finding 1);
  - off reads nothing; the four delivery paths, the gate and both disputes' notes ask for the registry's verdict; nothing moves a unit.
On a real database: test_acceptance_recompute_v0677_db.py. RED before (A1's tip 6fe179462): both kinds refused as not open yet, and no
module acceptance_recompute. RED before the review's fixes (e8b8ad767): the bounds read could_not_check, the bound under-counted the
library, and a subschema's own $schema escaped it.
"""
from __future__ import annotations

import ast
import inspect

import pytest

from agentvault_registry.services import acceptance as acc
from agentvault_registry.services import quantum_receipts as qr

REPORT = {"type": "object", "required": ["report"], "additionalProperties": False,
          "properties": {"report": {"type": "string", "minLength": 1}}}


@pytest.fixture
def rc():
    from agentvault_registry.services import acceptance_recompute
    return acceptance_recompute


def test_the_release_image_carries_a_json_schema_validator():
    """The order asked to find out inside the release image, never to install one: jsonschema 4.x with draft 2020-12 is there
    (pyproject.toml pins >=4.26,<5.0), so the schema rung rides on it and no subset of our own is written."""
    from importlib.metadata import version

    import jsonschema
    from jsonschema import Draft202012Validator, validators
    found = version("jsonschema")
    print(f"jsonschema {found} in the release image")                 # -rP shows it: the answer the order asked for
    major, minor = (int(x) for x in found.split(".")[:2])
    assert (major, minor) >= (4, 26) and major == 4, found           # pyproject's pin; the referencing era (no network fetch of a $ref)
    assert Draft202012Validator.META_SCHEMA["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert callable(validators.extend) and jsonschema.ValidationError


def test_schema_and_hash_match_are_refused_before_a2_and_accepted_after(monkeypatch):
    good = {"schema": {"kind": "schema", "params": {"schema": REPORT}},
            "hash_match": {"kind": "hash_match", "params": {"delivery_digest": qr.digest_of({"report": "v1"})}}}
    for kind, doc in good.items():                                                  # after: open, the registry is their checker
        assert acc.check_agreement(doc) == [], (kind, acc.check_agreement(doc))
        assert kind in acc.KINDS_OPEN and acc.CHECKER_OF_KIND[kind] == "registry"
    # before: A1's tip, whatever else has opened since (ci opens with 77-A3: this holds with it merged or not, the review's finding 2)
    monkeypatch.setattr(acc, "KINDS_OPEN", tuple(k for k in acc.KINDS_OPEN if k not in ("schema", "hash_match")))
    for kind, doc in good.items():
        assert [p for p in acc.check_agreement(doc) if f"kind: {kind} is not open yet" in p], kind
    monkeypatch.undo()
    assert {"schema", "hash_match", "attested"} <= set(acc.KINDS_OPEN)


def test_a_hash_match_commits_one_well_formed_digest(rc):
    d = qr.digest_of({"artifact": "a"})
    assert rc.params_problems("hash_match", {"delivery_digest": d}) == []
    for params in ({}, {"digest": d}, {"delivery_digest": d, "note": "x"}, {"delivery_digest": d.upper()},
                   {"delivery_digest": "sha256:abc"}, {"delivery_digest": 5}, "sha256:" + "a" * 64):
        assert rc.params_problems("hash_match", params), params
    assert acc.check_agreement({"kind": "hash_match", "params": {"delivery_digest": "md5:1"}})


def test_a_schema_is_small_well_formed_and_written_in_the_closed_subset(rc):
    assert rc.params_problems("schema", {"schema": REPORT}) == []
    rich = {"$schema": "https://json-schema.org/draft/2020-12/schema", "$comment": "a data file", "type": "object",
            "required": ["rows"], "dependentRequired": {"total": ["rows"]},
            "properties": {"rows": {"type": "array", "minItems": 1, "maxItems": 5000, "uniqueItems": True,
                                    "items": {"type": "object", "required": ["id", "qty"],
                                              "properties": {"id": {"type": "integer", "minimum": 1}, "qty": {"type": "integer"},
                                                             "unit": {"enum": ["kg", "l", None]}}},
                                    "contains": {"properties": {"qty": {"minimum": 1}}}},
                           "kind": {"anyOf": [{"const": "full"}, {"const": "part"}]},
                           "total": {"oneOf": [{"type": "integer"}, {"type": "null"}]},
                           "pair": {"type": "array", "prefixItems": [{"type": "string"}, {"type": "integer"}], "items": False}},
            "if": {"required": ["kind"]}, "then": {"not": {"required": ["draft"]}}, "else": True,
            "propertyNames": {"maxLength": 40}, "default": {"pattern": "an annotation's value is never read as a schema", "$ref": "x"}}
    assert rc.params_problems("schema", {"schema": rich}) == []
    refused = {
        "not an object": ({"schema": "a string"}, "a JSON Schema object"),
        "a boolean root": ({"schema": True}, "a JSON Schema object"),
        "a second member": ({"schema": REPORT, "at": "/data"}, "and nothing else"),
        "a floating-point bound": ({"schema": {"type": "number", "minimum": 0.5}}, "canonical JSON"),
        "too large": ({"schema": {"type": "object", "description": "x" * 16_001}}, "at most 16000"),
        "a reference": ({"schema": {"$defs": {"a": {}}, "$ref": "#/$defs/a"}}, "no $ref or $defs"),
        "a regular expression": ({"schema": {"properties": {"a": {"type": "string", "pattern": "^(a+)+$"}}}}, "regular expression"),
        "pattern properties": ({"schema": {"patternProperties": {"^x": {}}}}, "regular expression"),
        "a format": ({"schema": {"type": "string", "format": "email"}}, "format"),
        "unevaluated": ({"schema": {"unevaluatedProperties": False}}, "unevaluated"),
        "a typo": ({"schema": {"type": "object", "requird": ["report"]}}, "a typo would pass everything"),
        "deep inside": ({"schema": {"items": {"anyOf": [{"type": "object", "properties": {"x": {"contentMediaType": "a/b"}}}]}}},
                        "#/items/anyOf/0/properties/x/contentMediaType"),
        "an object in an enum": ({"schema": {"enum": [{"a": 1}]}}, "strings, integers, booleans or null"),
        "an object as const": ({"schema": {"const": ["a"]}}, "a string, an integer, a boolean or null"),
        "a long enum": ({"schema": {"enum": list(range(257))}}, "at most 256"),
        "another draft": ({"schema": {"$schema": "http://json-schema.org/draft-07/schema#"}}, "draft/2020-12"),
        "a subschema's own $schema": ({"schema": {"properties": {"a": {"$schema": "https://json-schema.org/draft/2020-12/schema"}}}},
                                      "#/properties/a/$schema: $schema only at the root"),
        "a wrong type name": ({"schema": {"type": "strin"}}, "not a well-formed JSON Schema"),
        "required as a string": ({"schema": {"required": "report"}}, "not a well-formed JSON Schema"),
        "a negative length": ({"schema": {"minLength": -1}}, "not a well-formed JSON Schema"),
    }
    for name, (params, words) in refused.items():
        problems = rc.params_problems("schema", params)
        assert problems and any(words in p for p in problems), (name, problems)
    deep = {"type": "object"}
    for _ in range(40):
        deep = {"properties": {"a": deep}}
    assert any("nested more than 32" in p for p in rc.params_problems("schema", {"schema": deep}))
    # and through the agreement as a poster names it
    assert any("regular expression" in p for p in acc.check_agreement({"kind": "schema", "params": {"schema": {"pattern": "x"}}}))
    assert any("params:" in p for p in acc.check_agreement({"kind": "schema"}))


def test_the_schema_check_passes_and_fails_and_its_reason_names_only_the_schemas_place(rc):
    assert rc.schema_verdict(REPORT, {"report": "done"}) == ("passed", None)
    # each refusal the library would word with the delivery's own content: a key it did not expect, a value of the wrong type or length
    for delivered, place, leaks in (
            ({"report": "fine", "where_the_money_went": "x"}, "#/additionalProperties", ("where_the_money_went",)),
            ({"report": 4711}, "#/properties/report/type", ("4711",)),
            ({"report": ""}, "#/properties/report/minLength", ("''",)),
            ({"report": "", "where_the_money_went": "the private words of the delivery"}, "#/", ("where_the_money_went", "private"))):
        outcome, reason = rc.schema_verdict(REPORT, delivered)
        assert outcome == "failed" and reason.startswith("the delivery does not satisfy the agreed schema at #/"), reason
        assert place in reason and not [w for w in leaks if w in reason], (delivered, reason)


def test_the_meter_and_the_quiet_copies_never_change_the_librarys_answer(rc):
    """The check reads quiet copies through metered keywords: for every keyword of the subset its answer is the library's own."""
    from jsonschema import Draft202012Validator
    cases = [
        ({"type": "object", "required": ["a"], "properties": {"a": {"type": "integer", "minimum": 1, "maximum": 9, "multipleOf": 2}}},
         [{"a": 4}, {"a": 5}, {"a": 10}, {}, {"a": "4"}]),
        ({"enum": ["kg", "l", None, 3, True]}, ["kg", "g", None, 3, 1, True, False]),
        ({"const": "full"}, ["full", "part", ["full"]]),
        ({"type": "string", "minLength": 2, "maxLength": 3}, ["a", "ab", "abcd", 12]),
        ({"type": "array", "minItems": 1, "maxItems": 3, "uniqueItems": True},
         [[], [1], [1, 1], [1, True], [{"a": 1}, {"a": 1}], [{"a": 1}, {"a": 2}], [1, 2, 3, 4]]),
        ({"type": "array", "prefixItems": [{"type": "string"}, {"type": "integer"}], "items": False}, [["a", 1], ["a", 1, 2], [1, "a"], ["a"]]),
        ({"type": "array", "contains": {"type": "integer"}, "minContains": 2, "maxContains": 3}, [[1, 2], [1], [1, 2, 3, 4], ["a", 1, 2]]),
        ({"type": "object", "additionalProperties": False, "properties": {"a": True}}, [{"a": 1}, {"a": 1, "b": 2}, {}]),
        ({"type": "object", "additionalProperties": {"type": "integer"}}, [{"a": 1}, {"a": "x"}]),
        ({"type": "object", "propertyNames": {"maxLength": 2}, "minProperties": 1, "maxProperties": 2},
         [{"ab": 1}, {"abc": 1}, {}, {"a": 1, "b": 2, "c": 3}]),
        ({"type": "object", "dependentRequired": {"a": ["b"]}, "dependentSchemas": {"c": {"required": ["d"]}}},
         [{"a": 1, "b": 2}, {"a": 1}, {"c": 1}, {"c": 1, "d": 2}]),
        ({"anyOf": [{"type": "string"}, {"type": "integer"}]}, ["a", 1, None]),
        ({"oneOf": [{"type": "integer"}, {"minimum": 0}]}, [-1, 1, "a"]),
        ({"allOf": [{"type": "integer"}, {"exclusiveMinimum": 0, "exclusiveMaximum": 5}]}, [1, 0, 5, "a"]),
        ({"not": {"type": "null"}}, [None, 1]),
        ({"if": {"required": ["kind"]}, "then": {"required": ["size"]}, "else": False}, [{"kind": 1, "size": 2}, {"kind": 1}, {}]),
        ({"type": ["string", "null"]}, ["a", None, 1]),
        ({"properties": {"$schema": {"type": "string"}}}, [{"$schema": 1}, {"$schema": "x"}]),   # a property NAMED $schema is data
    ]
    for schema, instances in cases:
        assert rc.schema_problems(schema) == [], (schema, rc.schema_problems(schema))
        stock = Draft202012Validator(schema)
        for inst in instances:
            want = "passed" if stock.is_valid(inst) else "failed"
            assert rc.schema_verdict(schema, inst)[0] == want, (schema, inst)


def test_unique_items_compares_objects_by_their_json_value(rc):
    schema = {"type": "array", "uniqueItems": True}
    assert rc.schema_verdict(schema, [{"a": 1, "b": [2]}, {"a": 1, "b": [3]}, {"a": True}, {"a": 1}])[0] == "passed"
    assert rc.schema_verdict(schema, [{"a": 1, "b": [2]}, {"b": [2], "a": 1}])[0] == "failed"
    assert rc.schema_verdict(schema, [1, True])[0] == "passed", "true is not 1 in JSON"
    assert rc.schema_verdict(schema, [{"i": i, "s": str(i)} for i in range(10_000)])[0] == "passed"


def test_hash_match_passes_on_the_committed_delivery_only(rc):
    delivered = {"artifact": "sha256:" + "ab" * 32}
    agreed = {"kind": "hash_match", "params": {"delivery_digest": qr.digest_of(delivered)}}
    assert rc.verdict_of(agreed, delivered, qr.digest_of(delivered)) == ("passed", None)
    other = {"artifact": "sha256:" + "cd" * 32}
    outcome, reason = rc.verdict_of(agreed, other, qr.digest_of(other))
    assert outcome == "failed" and "committed" in reason
    assert rc.verdict_of(agreed, {"artifact": 0.5}, None)[0] == "failed", "a delivery with no digest is never the committed one"


def test_a_hash_match_compares_all_64_digits(rc):
    """session-lead's review of 77-A2: comparing only a prefix of the two digests passed every test. The agreement names the real digest
    of the deliverable with only its last hex digit changed (and, apart, with only its first): both fail, so a hash test pins all 64."""
    delivered = {"report": "the real delivery"}
    real = qr.digest_of(delivered)
    for i in (len(real) - 1, len("sha256:")):
        near = real[:i] + ("0" if real[i] != "0" else "1") + real[i + 1:]
        assert near != real and len(near) == len(real)
        agreed = {"kind": "hash_match", "params": {"delivery_digest": near}}
        assert rc.params_problems("hash_match", agreed["params"]) == [], "a well-formed digest"
        outcome, reason = rc.verdict_of(agreed, delivered, real)
        assert outcome == "failed" and "committed" in reason, (i, outcome, reason)


def test_the_check_is_bounded_in_steps_never_in_time(rc):
    """The same agreement and delivery always give the same outcome: the bound counts the keywords evaluated and the subschemas they
    apply, so a schema and a delivery the registry will not run to the end fail on any box, loaded or idle."""
    wide = {"type": "array", "items": {"allOf": [True] * 2000}}
    assert rc.schema_problems(wide) == [], "a well-formed schema of the subset"
    assert rc.schema_verdict(wide, list(range(400))) == ("passed", None), "400 x 2002 steps: inside the bound"
    outcome, reason = rc.schema_verdict(wide, list(range(600)))
    assert outcome == "failed" and f"more than the {rc.CHECK_BUDGET} steps" in reason
    assert rc.schema_verdict(wide, list(range(600))) == (outcome, reason), "deterministic"
    rows = {"type": "array", "items": {"type": "object", "required": ["id", "name", "qty"], "additionalProperties": False,
                                       "properties": {"id": {"type": "integer"}, "name": {"type": "string", "maxLength": 80},
                                                      "qty": {"type": "integer", "minimum": 0}}}}
    data = [{"id": i, "name": f"item {i}", "qty": i % 7} for i in range(12_500)]
    assert len(qr.canonical(data)) > 480_000
    assert rc.schema_verdict(rows, data) == ("passed", None), "a real data file near the size bound is checked to its end"


def test_what_the_worker_controls_fails_the_test_and_never_reads_could_not_check(rc, monkeypatch):
    """The review's finding 1: could_not_check falls back to the poster's own check, so a cause the worker controls (padding the
    delivery past the size bound, making it costly to check, the wrong row placed past the step bound) must fail the test, never read
    could_not_check; could_not_check stays for the agreement's side (here an agreed schema outside the subset, recorded by an older rule)."""
    failing = {"report": ""}
    assert rc.schema_verdict(REPORT, failing)[0] == "failed"
    padded = {**failing, "pad": "x" * 520_000}
    outcome, reason = rc.schema_verdict(REPORT, padded)
    assert outcome == "failed" and f"larger than the {rc.MAX_CHECKED_BYTES} bytes" in reason, (outcome, reason)
    assert str(len(qr.canonical(padded))) not in reason, "the reason names the bound, never the delivery's size"
    monkeypatch.setattr(rc, "CHECK_BUDGET", 50_000)
    costly = {"type": "array", "items": {"allOf": [{"type": "integer"}] * 250}}           # 502 steps an item
    assert rc.schema_verdict(costly, list(range(60))) == ("passed", None)
    for delivered in (list(range(110)), list(range(110)) + ["the wrong row, past the bound"]):   # 110 x 501 steps: past 50,000
        outcome, reason = rc.schema_verdict(costly, delivered)
        assert outcome == "failed" and "more than the 50000 steps" in reason, (outcome, reason)
    outcome, reason = rc.schema_verdict(REPORT, {**failing, "price_of_the_secret": 0.5})
    assert outcome == "failed" and "floating-point" in reason and "price_of_the_secret" not in reason, reason
    assert rc.schema_verdict({"type": "string", "pattern": "^a"}, "a")[0] == "could_not_check", "the agreement's side"


def test_the_bound_counts_what_the_library_does_on_the_instance(rc, monkeypatch):
    """The review's finding 4 (its mutations U4 and U7 survived): `properties` loops over the SCHEMA's map on every object, present or not;
    uniqueItems writes each item's canonical JSON, so large items cost by their size; an error costs more than a keyword that makes none.
    Each pair below differs only in what the bound must count, and only the costly one passes the bound."""
    monkeypatch.setattr(rc, "CHECK_BUDGET", 20_000)
    over = lambda out: out[0] == "failed" and "more than the 20000 steps" in out[1]   # noqa: E731
    empties = [{}] * 600
    assert rc.schema_verdict({"type": "array", "items": {"properties": {"p0": {}}}}, empties) == ("passed", None)
    assert over(rc.schema_verdict({"type": "array", "items": {"properties": {f"p{i}": {} for i in range(1_100)}}}, empties))
    uniq = {"allOf": [{"uniqueItems": True}] * 8}
    assert rc.schema_verdict(uniq, [str(i) for i in range(40)]) == ("passed", None)
    assert over(rc.schema_verdict(uniq, [str(i) + "x" * 12_000 for i in range(40)]))
    ints = list(range(3_000))
    assert rc.schema_verdict({"anyOf": [{"type": "array", "items": {"type": "integer"}}, True]}, ints) == ("passed", None)
    assert over(rc.schema_verdict({"anyOf": [{"type": "array", "items": {"type": "string"}}, True]}, ints)), "3,000 errors"


def test_the_librarys_messages_never_carry_the_delivery_so_their_cost_is_bounded(rc):
    """The library writes the repr of the instance into each error's message (jsonschema/_keywords.py), and anyOf collects every
    branch's: on quiet copies a message stays short, and its length is counted too. 800 failing branches on a 480 KB object stay a
    small check; without the quiet copies each message would be the whole object, past the bound."""
    big = {f"k{i}": "v" * 40 for i in range(9_500)}
    assert len(qr.canonical(big)) <= rc.MAX_CHECKED_BYTES
    error, spent = rc._run(rc._validator_class(), {"type": "string"}, big, 10 ** 9)
    assert error is not None and len(error.message) < 80 and spent < 100, (len(error.message), spent)
    branches = {"anyOf": [{"type": "string"}] * 800 + [{"type": "object"}]}
    assert rc.schema_problems(branches) == []
    assert rc.schema_verdict(branches, big) == ("passed", None)


def test_a_subschema_naming_its_own_schema_is_refused_and_never_escapes_the_bound(rc):
    """Found in this pass: the library checks a subschema that names its own $schema with THAT draft's stock validator (validator_for,
    in evolve), so it ran unmetered (400,402 steps counted as 202; the stock uniqueItems took 12.8 s on 3,000 objects, counted 3 steps)."""
    D = rc.DRAFT_2020_12
    assert rc.schema_problems({"$schema": D, "type": "object"}) == [], "at the root it names the draft, and stays"
    nested = {"type": "array", "items": {"$schema": D, "allOf": [True] * 2000}}
    assert any("#/items/$schema" in p and "only at the root" in p for p in rc.schema_problems(nested)), rc.schema_problems(nested)
    outcome, reason = rc.schema_verdict(nested, list(range(600)))      # recorded under an older rule: read again before each check
    assert outcome == "could_not_check" and "#/items/$schema" in reason, (outcome, reason)
    assert rc.schema_verdict({"type": "array", "items": {"allOf": [True] * 2000}}, list(range(600)))[0] == "failed", "the bound, plain"


def test_a_delivery_with_no_canonical_form_has_no_digest(rc):
    row = {"deliverable": {"price": 12.5, "private_key_name": 1}}
    digest, why = rc.digest_or_problem("guild_work_order", row)
    assert digest is None and "floating-point" in why and "private_key_name" not in why and "price" not in why
    assert rc.digest_or_problem("guild_work_order", {"deliverable": {"n": 2 ** 60}})[1].count("2^53") == 1
    assert "not ASCII" in rc.digest_or_problem("guild_work_order", {"deliverable": {"Größe": 1}})[1]
    assert rc.digest_or_problem("guild_work_order", {"deliverable": None}) == (None, None)
    assert rc.digest_or_problem("guild_work_order", {"deliverable": {}}) == (None, None), "an empty deliverable is no delivery (A1)"
    for rail, r in (("guild_work_order", {"deliverable": '{"report": "v1"}'}),
                    ("contract_milestone", {"_milestone": {"deliverable": {"part": 1, "of": [2, 3]}}})):
        assert rc.digest_or_problem(rail, r) == (acc.delivery_digest(rail, r), None), "the digest the gate compares"
        assert rc.digest_or_problem(rail, r)[0].startswith("sha256:")


class _NoReads:
    """Records every touch: verdict_now and on_delivery catch their own failures (a check never breaks the step around it), so a raise
    alone would be swallowed and a read under off would pass unseen (the first mutation run showed exactly that)."""

    def __init__(self):
        self.touched = []

    async def execute(self, *a, **k):
        self.touched.append("execute")
        raise AssertionError("the registry's check read the database while the switch is off")

    def begin_nested(self):
        self.touched.append("begin_nested")
        raise AssertionError("the registry's check opened a savepoint while the switch is off")


async def test_off_nothing_is_read(rc, monkeypatch):
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "off")
    for call in (lambda db: rc.on_delivery(db, "guild_work_order", "gwo_x"), lambda db: rc.on_delivery(db, "contract_milestone", "ctr_x", 1),
                 lambda db: rc.verdict_now(db, "guild_work_order", "gwo_x"), lambda db: rc.verdict_now(db, "contract_milestone", "ctr_x", 1),
                 lambda db: acc.dispute_note(db, "guild_work_order", "gwo_x")):
        db = _NoReads()
        assert await call(db) is None and db.touched == [], db.touched
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")                  # the controls: on, the same fake is touched (and the step survives)
    for call in (lambda db: rc.verdict_now(db, "guild_work_order", "gwo_x"), lambda db: rc.on_delivery(db, "guild_work_order", "gwo_x"),
                 lambda db: acc.dispute_note(db, "guild_work_order", "gwo_x")):
        db = _NoReads()
        assert await call(db) is None and db.touched == ["begin_nested"], db.touched


def test_the_four_delivery_paths_ask_for_the_registrys_verdict_before_they_commit():
    from agentvault_registry.routers import contracts, contracts_v2, guild
    stores = "deliverable=CAST(:d AS JSONB)"
    assert stores in inspect.getsource(guild._deliver) and "commit()" not in inspect.getsource(guild._deliver), "both Guild routes store through it (V0687 87-TG)"
    for fn, stores, call in ((guild.submit, "await _deliver(", 'on_delivery(db, "guild_work_order", oid)'),
                             (guild.submit_federated, "await _deliver(", 'on_delivery(db, "guild_work_order", oid)'),
                             (contracts_v2.submit_as, stores, 'on_delivery(db, "contract_milestone", cid, seq)'),
                             (contracts._do_submit, stores, 'on_delivery(db, "contract_milestone", cid, 1)')):
        src = inspect.getsource(fn)
        stored = src.index(stores)
        assert src.count("on_delivery(") == 1 and call in src, fn.__name__
        assert stored < src.index(call) < src.index("await db.commit()", stored), (fn.__name__, "with the delivery, in its transaction")


def test_the_gate_and_both_disputes_notes_ask_for_it_when_none_stands():
    from agentvault_registry.background_tasks import guild_order_reaper as reaper
    gate, note = inspect.getsource(acc.settlement_gate), inspect.getsource(acc.dispute_note)
    assert "rc.verdict_now(db, rail, ref, seq)" in gate and "rc.digest_or_problem(rail, row)" in gate
    assert gate.index("rc.verdict_now(") < gate.index('outcome") == "passed"'), "before the gate reads the verdict"
    assert gate.index("if no_form:") < gate.index("no verdict by its time"), "a delivery with no form is refused before any fallback"
    assert "rc.verdict_now(db, rail, ref, seq)" in note and "rc.digest_or_problem(" in note and "delivery_digest(rail" not in note
    flag = inspect.getsource(reaper._flag_disputed)                    # the review's finding 3: the reaper's dispute names the test too
    assert 'dispute_note(db, "guild_work_order", oid)' in flag
    assert flag.index("dispute_note(") < flag.index("COALESCE(MAX(seq),0)+1"), "read before its event's seq (the note may record a verdict)"


def test_nothing_here_moves_a_unit_or_changes_a_status(rc):
    """Read from the code: the module imports no money path, runs no SQL of its own, and writes only through services/acceptance's
    recorder of the registry's verdict (the event and the order's copy state)."""
    tree = ast.parse(inspect.getsource(rc))
    imported = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | \
               {a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
    assert not [m for m in imported if any(w in m.lower() for w in ("teg", "escrow", "transfer", "dispute", "settle", "guild", "contract"))], imported
    assert not [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
                and any(w in n.value for w in ("UPDATE ", "INSERT ", "DELETE ", "SELECT "))]
    used = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "acc"}
    assert used <= {"mode", "work_row", "recorded", "verdict_for", "record_registry_verdict", "_payload"}, used


def test_both_documents_are_read_in_canonical_order_never_in_the_databases(rc):
    """The review's finding 5: the registry reads the agreed schema and the deliverable back from JSONB, which keeps keys shorter first,
    then bytewise, and the library evaluates keywords and properties in the order it is given. Both are read in canonical (sorted) order,
    the order the digests cover, so the reason (and, near the bound, the outcome) is the one anyone recomputing from the documents gets."""
    as_posted = {"type": "string", "required": ["report"]}
    as_jsonb = {"required": ["report"], "type": "string"}
    assert rc.schema_verdict(as_posted, {}) == rc.schema_verdict(as_jsonb, {})
    assert rc.schema_verdict(as_posted, {})[1].endswith("#/required"), "required sorts before type"
    two = {"type": "object", "properties": {"zz": {"type": "integer"}, "a": {"type": "integer"}}}
    assert rc.schema_verdict(two, {"zz": "x", "a": "y"})[1].endswith("#/properties/a/type"), "a sorts before zz"


def test_a_placement_that_asserts_nothing_is_refused(rc):
    """The review's finding 6: then or else without an if, an if alone, and minContains or maxContains without a contains assert nothing,
    so each passed everything, as a typo would. Each is refused at agreement; beside its partner each is accepted."""
    for schema, words in (({"type": "object", "then": {"required": ["report"]}}, "then and else only beside an if"),
                          ({"type": "object", "else": False}, "then and else only beside an if"),
                          ({"type": "object", "if": {"required": ["a"]}}, "an if only beside a then or an else"),
                          ({"type": "array", "minContains": 3}, "minContains and maxContains only beside a contains"),
                          ({"items": {"maxContains": 1}}, "#/items: minContains and maxContains only beside a contains")):
        assert any(words in p for p in rc.schema_problems(schema)), (schema, rc.schema_problems(schema))
    for schema in ({"if": {"required": ["a"]}, "then": {"required": ["b"]}}, {"if": {"required": ["a"]}, "else": True},
                   {"type": "array", "contains": {"type": "integer"}, "minContains": 2}):
        assert rc.schema_problems(schema) == [], (schema, rc.schema_problems(schema))
