"""V0677 77-A3 (order gwo_60790ebed1fd79586ab2a0d9; DESIGN_2026-11-25_AGREED_TESTS.md, part A3): the ci kind of an agreed test, without a
database.

  - ci is open: A1 refused it until its checker shipped (work room seq 2096); an agreement with its params is now taken, where before this
    part the same agreement read "not open yet";
  - its params are checked when it is agreed: the repository (owner/name on the host's code host), the base (the FULL id of the commit the
    work starts from: a branch moves between the agreement and the check), the named checks (1 to 20) and the declared paths (1 to 50,
    governed code's path rule), and nothing else;
  - the delivery names its commit as a code change's bounty order does, in the Guild submit's commits field: one full commit of the agreed
    repository; the public read names it only by its digest (V0650 (f): the commits are the parties'), and a delivery with no canonical
    JSON form reads as such instead of failing;
  - the rule and its words, and the canonical bytes and signature of a host checker's verdict, on the ONE vector the stack's host checker
    reads too (tests/fixtures/acceptance_ci_vector_v0677.json, its SHA-256 pinned in both repositories);
  - a ci verdict is taken only with the host checker's evidence BESIDE it, for the delivered commit, its outcome following from it and its
    reason the rule's own words; the verdict carries the evidence's digest only, because the verdict is recorded and public.
The verdicts on a real database: test_acceptance_ci_v0677_db.py. Red before this part: no module acceptance_ci, and ci not open. Red before
the review's fixes (2026-11-25): a branch base taken, the read naming the commit and raising on a fraction, the evidence inside the verdict,
a cancelled run read as a red check, a reason naming a path.
"""
from __future__ import annotations

import ast
import base64
import copy
import datetime as dt
import hashlib
import inspect
import json
import pathlib

from agentvault_registry.services import acceptance as acc
from agentvault_registry.services import quantum_receipts as qr

try:     # red as one failure per test, not a collection error
    from agentvault_registry.services import acceptance_ci as ci
except ImportError:
    ci = None

VECTOR_PATH = pathlib.Path(__file__).resolve().parent / "fixtures" / "acceptance_ci_vector_v0677.json"
# the same literal pins the stack's copy (scripts/codecheck/test_code_change_check_ci.py): one vector, byte for byte, in both repositories
VECTOR_SHA256 = "696dedc87828dc85c6053c1b7b7a4c0e33cc2b00249deafd41c4820e2bed5d50"
REPO = "theprotocol/AgentVault"
BASE = "8118b9959ab1e2c3d4e5f60718293a4b5c6d7e8f"
FULL = "6fe179462c0ffee0ddba11decafbadc0de5eed00"
S, I = "ci / sanity (push)", "ci / image-build (push)"
PARAMS = {"repository": REPO, "base": BASE, "checks": [S, I],
          "paths": ["agentvault_registry/src/agentvault_registry/services/", "agentvault_registry/tests/", "docs/grün/"]}
VERDICT_MEMBERS = {"type", "agreement_digest", "delivery_digest", "outcome", "evidence_digest", "reason", "checker", "signed_at", "signature"}


def _vector():
    return json.loads(VECTOR_PATH.read_text(encoding="utf-8"))


def _need():
    assert ci is not None, "services/acceptance_ci.py: the ci kind's rules (77-A3) are not here"


def test_ci_is_open_and_an_agreement_with_its_params_is_taken():
    doc = {"kind": "ci", "params": copy.deepcopy(PARAMS)}
    assert acc.check_agreement(doc) == [], "refused before this part (not open yet), taken after"
    assert "ci" in acc.KINDS_OPEN
    rec = acc.normalized(doc, {"rail": "guild_work_order", "ref": "gwo_x", "seq": None, "spec_digest": "sha256:" + "0" * 64})
    assert rec["checker"] == {"kind": "host_checker"} and rec["params"] == PARAMS
    # the one kind of checker of a ci test is the host checker: never an agent, never a key of the poster's own
    assert acc.check_agreement({**doc, "checker": {"kind": "agent", "did": "did:a:x"}})
    assert acc.check_agreement({**doc, "checker": {"kind": "host_checker", "key": {"kty": "OKP"}}})


def test_the_params_are_checked_when_agreed():
    _need()
    many = [f"ci / job{i} (push)" for i in range(21)]
    bad = {
        "no params": None,
        "params not an object": ["x"],
        "no repository": {k: v for k, v in PARAMS.items() if k != "repository"},
        "a repository with no owner": {**PARAMS, "repository": "AgentVault"},
        "the public code host's repository": {**PARAMS, "repository": "public:theprotocol/TheProtocol"},
        "a repository climbing out": {**PARAMS, "repository": "../AgentVault"},
        "a repository with a trailing newline": {**PARAMS, "repository": REPO + "\n"},
        "a base with a trailing newline": {**PARAMS, "base": BASE + "\n"},
        "a check with a trailing newline": {**PARAMS, "checks": ["ci / sanity (push)\n"]},
        "no base": {k: v for k, v in PARAMS.items() if k != "base"},
        "a base that is a branch (it moves between the agreement and the check)": {**PARAMS, "base": "v0677/sc-base"},
        "a base that is a branch named in hex": {**PARAMS, "base": "deadbeef"},
        "a base that is an option": {**PARAMS, "base": "--upload-pack=x"},
        "a short base commit": {**PARAMS, "base": "6fe1794"},
        "a base of 41 hex characters": {**PARAMS, "base": BASE + "0"},
        "no checks": {**PARAMS, "checks": []},
        "checks not a list": {**PARAMS, "checks": "ci / sanity (push)"},
        "a check twice": {**PARAMS, "checks": ["ci / sanity (push)", "ci / sanity (push)"]},
        "a check that is no text": {**PARAMS, "checks": [3]},
        "a check with a control character": {**PARAMS, "checks": ["ci / sanity\n(push)"]},
        "a check not in ASCII": {**PARAMS, "checks": ["ci / prüfung (push)"]},
        "a check of 201 characters": {**PARAMS, "checks": ["c" * 201]},
        "21 checks": {**PARAMS, "checks": many},
        "no paths": {**PARAMS, "paths": []},
        "paths not a list": {**PARAMS, "paths": "agentvault_registry/"},
        "an absolute path": {**PARAMS, "paths": ["/etc/passwd"]},
        "a path climbing out": {**PARAMS, "paths": ["agentvault_registry/../.."]},
        "a path twice": {**PARAMS, "paths": ["a/b", "a/b"]},
        "51 paths": {**PARAMS, "paths": [f"p{i}/" for i in range(51)]},
        "a stray member (a later version's tests and control)": {**PARAMS, "tests": ["t1"]},
    }
    for name, params in bad.items():
        doc = {"kind": "ci"} if params is None else {"kind": "ci", "params": params}
        assert acc.check_agreement(doc), name
        assert ci.params_problems(params), name
    assert ci.params_problems(PARAMS) == []
    assert "full id of the commit" in " ".join(ci.params_problems({**PARAMS, "base": "main"}))
    # the base is a full commit id (SHA-1, or SHA-256 for such a repository), and a declared path a file or a directory
    assert ci.params_problems({**PARAMS, "base": "a" * 64, "paths": ["README.md", "docs/"]}) == []


def test_the_delivery_names_its_commit_in_the_commits_field():
    _need()
    one = {"text": "done", "commits": [{"repo": REPO, "commit": FULL}]}
    assert ci.delivered_commit(PARAMS, one) == (FULL, None)
    assert ci.delivered_commit(PARAMS, {"commits": [{"repo": REPO, "commit": FULL.upper()}]}) == (FULL, None)
    for repo in ("https://git.theprotocol.cloud/theprotocol/AgentVault", "https://git.theprotocol.cloud/theprotocol/AgentVault.git",
                 "theprotocol/AgentVault.git", "ssh://git@git.theprotocol.cloud:2222/theprotocol/AgentVault.git", "TheProtocol/agentvault"):
        assert ci.delivered_commit(PARAMS, {"commits": [{"repo": repo, "commit": FULL}]}) == (FULL, None), repo
    twice = {"commits": [{"repo": REPO, "commit": FULL}, {"repo": REPO, "commit": FULL}, {"repo": "theprotocol/Agentvault2", "commit": "a" * 40}]}
    assert ci.delivered_commit(PARAMS, twice) == (FULL, None), "the same commit twice, and another repository's beside it"
    for deliverable, word in (({"text": "done"}, "names no commit"), (None, "names no commit"), ({"commits": "x"}, "names no commit"),
                              ({"commits": [{"repo": "theprotocol/Agentvault2", "commit": FULL}]}, "names no commit"),
                              ({"commits": [{"repo": REPO, "commit": FULL[:12]}]}, "full commit"),
                              ({"commits": [{"repo": REPO, "commit": FULL}, {"repo": REPO, "commit": "b" * 40}]}, "2 commits"),
                              ({"commits": ["x", {"repo": REPO}]}, "names no commit")):
        commit, problem = ci.delivered_commit(PARAMS, deliverable)
        assert commit is None and word in (problem or ""), (deliverable, problem)


def test_the_rule_and_its_words_on_the_shared_vector():
    _need()
    v = _vector()
    assert v["rule_params"] == PARAMS == v["agreement"]["params"]
    assert len(v["rule_cases"]) >= 18
    for case in v["rule_cases"]:
        assert ci.evidence_problems(v["rule_params"], case["evidence"]) == [], case["name"]
        assert ci.outcome_of(v["rule_params"], case["evidence"]) == (case["outcome"], case["reasons"]), case["name"]
    passed = next(c for c in v["rule_cases"] if c["evidence"] == v["evidence"])
    assert ci.reason_of(passed["reasons"]) == v["verdict_unsigned"]["reason"]
    assert not [c["name"] for c in v["rule_cases"] for p in c["evidence"]["outside"] if p in " ".join(c["reasons"])], \
        "a reason is public with its verdict: it names no path"


def test_the_shared_vector_is_the_one_both_repositories_pin_and_signs_byte_for_byte(monkeypatch):
    _need()
    raw = VECTOR_PATH.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == VECTOR_SHA256, "the vector changed: change it in both repositories, and both pins"
    v = json.loads(raw.decode("utf-8"))
    key = qr._crypto()[0].Ed25519PrivateKey.from_private_bytes(bytes.fromhex(v["test_key_seed_hex"]))
    assert base64.b64encode(qr._jwk_bytes(qr.public_jwk(key))).decode("ascii") == v["public_key_b64"]
    assert qr.digest_of(v["agreement"]) == v["agreement_digest"] == v["verdict_unsigned"]["agreement_digest"]
    assert qr.digest_of(v["deliverable"]) == v["delivery_digest"] == acc.delivery_digest("guild_work_order", {"deliverable": v["deliverable"]})
    assert ci.commit_digest(v["agreement_digest"], FULL) == v["commit_digest"]
    assert qr.digest_of(v["evidence"]) == v["evidence_digest"] == v["verdict_unsigned"]["evidence_digest"]
    assert qr.digest_of(v["evidence_utf8"]) == v["evidence_utf8_digest"]
    assert set(v["verdict_unsigned"]) == VERDICT_MEMBERS - {"signature"} == set(ci.VERDICT_MEMBERS) - {"signature"}
    signed = acc.sign_verdict(v["verdict_unsigned"], key)
    assert signed == v["verdict_signed"], "the registry's signature over the vector is the host checker's, byte for byte"
    assert hashlib.sha256(acc.signed_bytes(signed)).hexdigest() == v["signed_bytes_sha256"]
    assert qr.digest_of(signed) == v["verdict_digest"]
    monkeypatch.setenv("CODE_CHANGES_CHECKER_PUBLIC_KEY", v["public_key_b64"])
    assert acc.signature_problem(v["verdict_signed"], [acc._host_checker_jwk()]) is None
    changed = copy.deepcopy(v["verdict_signed"])
    changed["evidence_digest"] = "sha256:" + "0" * 64
    assert acc.signature_problem(changed, [acc._host_checker_jwk()]) == "the signature does not verify", "one digest changed"


def _row(deliverable, status="submitted"):
    return {"status": status, "deliverable": deliverable, "submitted_at": dt.datetime(2026, 11, 25, 20, 0, tzinfo=dt.timezone.utc)}


def test_a_ci_verdict_is_taken_with_its_evidence_beside_it_and_its_outcome_and_words_follow():
    _need()
    v = _vector()
    agreement, verdict, evidence, row = v["agreement"], v["verdict_signed"], v["evidence"], _row(v["deliverable"])
    assert ci.verdict_problem(agreement, verdict, evidence, "guild_work_order", row) is None

    def made(outcome=None, reason=None, evidence_digest=None, extra=None, drop=(), **ev_over):
        ev = copy.deepcopy(evidence)
        ev.update(ev_over)
        out = copy.deepcopy(verdict)
        out["outcome"] = outcome or out["outcome"]
        rule = ci.outcome_of(PARAMS, ev)[1] if not ci.evidence_problems(PARAMS, ev) else ["x"]
        out["reason"] = reason if reason is not None else ci.reason_of(rule)
        out["evidence_digest"] = evidence_digest or (qr.digest_of(ev) if not ci.evidence_problems(PARAMS, ev) else "sha256:" + "e" * 64)
        out.update(extra or {})
        for k in drop:
            out.pop(k, None)
        return out, ev

    other, no_facts = "c" * 40, next(c["evidence"] for c in v["rule_cases"] if c["evidence"]["commit"] is None)
    refused = {
        "no evidence beside it": (verdict, None),
        "the evidence inside the verdict (recorded with it, so public)": made(extra={"evidence": evidence}),
        "a stray member of the verdict": made(extra={"commit": FULL}),
        "no reason": made(drop=("reason",)),
        "a reason that names a path": made(outcome="failed", reason="1 touched path(s) outside the declared ones, such as docs/README.md",
                                           outside=["docs/README.md"], outside_count=1),
        "a reason in other words": made(reason="all good"),
        "evidence for another commit": made(commit=other),
        "evidence of another repository": made(repository="theprotocol/Agentvault2"),
        "evidence read against another base": made(base="d" * 40),
        "an evidence_digest that is not its evidence's": made(evidence_digest="sha256:" + "d" * 64),
        "passed where a named check failed": made(checks={S: "failure", I: "success"}, ci_state="failure"),
        "passed where a path is outside": made(outside=["docs/x.md"], outside_count=1),
        "failed where the rule passes": made(outcome="failed"),
        "a named check still running": made(checks={S: "pending", I: "success"}, ci_state="pending"),
        "a named check's run cancelled": made(checks={S: "cancelled", I: "success"}),
        "a check the agreement does not name": made(checks={S: "success", "ci / other (push)": "success"}),
        "a stray member of the evidence": made(note="x"),
        "another evidence type": made(type="theprotocol.code-change-check/1"),
        "a fraction in the evidence (no canonical form)": made(touched_count=2.5),
        "an outside path of 301 characters": made(outcome="failed", outside=["a" * 301], outside_count=1),
        "an evidence of 20 kB": made(note="x" * 20_000),
        "no facts while the delivery names its commit": made(outcome="could_not_check", **no_facts),
    }
    for name, (bad, ev) in refused.items():
        assert ci.verdict_problem(agreement, bad, ev, "guild_work_order", row), name
    assert "beside" in ci.verdict_problem(agreement, made(extra={"evidence": evidence})[0], evidence, "guild_work_order", row)
    # the delivery names no commit: the only verdict taken is the checker's could_not_check with no facts, in the rule's words
    nothing, ev = made(outcome="could_not_check", **no_facts)
    bare = _row({"text": "done, the commit is in the room"})
    assert nothing["reason"] == "the delivery names no single full commit of the agreed repository"
    assert ci.verdict_problem(agreement, nothing, ev, "guild_work_order", bare) is None
    assert ci.verdict_problem(agreement, verdict, evidence, "guild_work_order", bare), "facts for a commit the delivery does not name"
    # a milestone's delivery is read from the milestone
    assert ci.verdict_problem(agreement, verdict, evidence, "contract_milestone", {"_milestone": _row(v["deliverable"])}) is None


def test_the_public_read_names_the_delivered_commit_only_by_its_digest():
    _need()
    v = _vector()
    rec = {"agreement": v["agreement"], "agreement_digest": v["agreement_digest"]}
    view = ci.delivery_view("guild_work_order", _row(v["deliverable"]), rec)
    assert view == {"status": "submitted", "digest": v["delivery_digest"], "digest_problem": None, "submitted_at": "2026-11-25T20:00:00+00:00",
                    "commit_digest": v["commit_digest"], "commit_problem": None}
    assert FULL not in json.dumps(view) and FULL[:7] not in json.dumps(view), "V0650 (f): anyone else reads only that a commit was linked"
    bare = ci.delivery_view("guild_work_order", _row({"text": "done"}), rec)
    assert bare["commit_digest"] is None and bare["commit_problem"] == ci.no_commit_problem(REPO)
    # how many commits a delivery names, or in what form, is the parties': one sentence for every case
    for deliverable in ({"commits": [{"repo": REPO, "commit": FULL}, {"repo": REPO, "commit": "b" * 40}]},
                        {"commits": [{"repo": REPO, "commit": FULL[:12]}]}, {"commits": "x"}):
        view_ = ci.delivery_view("guild_work_order", _row({"text": "done", **deliverable}), rec)
        assert view_["commit_digest"] is None and view_["commit_problem"] == ci.no_commit_problem(REPO), deliverable
        assert FULL[:12] not in json.dumps(view_) and "2 commits" not in json.dumps(view_)
    attested = ci.delivery_view("guild_work_order", _row(v["deliverable"]), {"agreement": {"kind": "attested", "params": {}}})
    assert set(attested) == {"status", "digest", "digest_problem", "submitted_at"}, "a commit is named only for the test that is about it"
    assert ci.delivery_view("guild_work_order", {"status": "open"}, rec)["digest"] is None
    ms = ci.delivery_view("contract_milestone", {"status": "active", "_milestone": _row(v["deliverable"])}, rec)
    assert ms["status"] == "submitted" and ms["commit_digest"] == v["commit_digest"]


def test_a_delivery_with_no_canonical_json_form_reads_as_such_for_any_kind():
    """The review: a Guild deliverable is any JSON object (SubmitIn.deliverable: dict); with a fraction, a non-ASCII key or an integer past
    2^53 - 1 it has no canonical JSON form, and the read raised (a 500 for every agreed test of any kind)."""
    _need()
    v = _vector()
    recs = ({"agreement": v["agreement"], "agreement_digest": v["agreement_digest"]},
            {"agreement": {"kind": "attested", "params": {}}, "agreement_digest": "sha256:" + "1" * 64})
    for deliverable, hidden in (({"text": "done", "confidence": 0.93}, "confidence"), ({"Prüfung": "bestanden"}, "Prüfung"),
                                ({"text": "done", "count": 2 ** 60}, "count"), ({"text": "done", "deep": [[[[1.5]]]]}, "deep")):
        for rec in recs:
            view = ci.delivery_view("guild_work_order", _row(deliverable), rec)
            assert view["digest"] is None and view["digest_problem"] == ci.NO_CANONICAL_FORM, deliverable
            assert hidden not in json.dumps(view, ensure_ascii=False), "where the value sits stays the parties'"


def test_the_ci_rules_are_asked_where_an_agreement_a_verdict_and_the_read_are_made():
    check = inspect.getsource(acc.check_agreement)
    assert "acceptance_ci.params_problems(" in check
    fv = inspect.getsource(acc.file_verdict)
    assert fv.index("signature_problem(") < fv.index("acceptance_ci.verdict_problem(") < fv.index("_record("), \
        "after the signature, before anything is recorded"
    assert "acceptance_ci.delivery_view(" in inspect.getsource(acc.state_of)


def test_nothing_in_the_ci_kind_moves_a_unit_or_changes_a_status():
    """Read from the code, not the prose: no money module is imported, and no SQL is run at all (the rules are pure)."""
    _need()
    tree = ast.parse(inspect.getsource(ci))
    imported = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | \
               {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imported |= {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
    assert not [m for m in imported if any(w in m.lower() for w in ("teg", "escrow", "transfer", "dispute", "settle", "sqlalchemy"))], imported
    calls = {n.func.attr for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
    assert not calls & {"execute", "commit", "flush", "scalar", "scalars", "mappings"}, calls
