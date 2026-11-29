"""V0677 77-A3 (order gwo_60790ebed1fd79586ab2a0d9; DESIGN_2026-11-25_AGREED_TESTS.md, part A3): the `ci` kind of an agreed test.

The rest of agreed tests is services/acceptance.py (77-A1): the agreement, the verdict, its signature, the one gate. This module holds what
is particular to `ci` and asks no database itself.

THE AGREEMENT's params, checked when it is agreed (acceptance.check_agreement), and nothing else:
  {repository: owner/name of a repository on the host's code host,
   base:       the FULL id of the commit the work starts from; the touched paths are read from its merge base with the delivered commit
               (a branch moves between the agreement and the check: work merged into it first would read as no change at all, and a
               change outside the declared paths merged into it first would not be counted),
   checks:     the commit status contexts that must be green on the delivered commit, 1 to 20, as the code host names them,
   paths:      the declared paths, 1 to 50 (governed code's path rule): a touched path is one of them or sits under one}
THE DELIVERY names its commit as a code change's bounty order does: one {repo, commit} of the Guild submit's `commits` field (stored as
  deliverable.commits; a contract milestone's provider puts the same list in its deliverable), whose repo is the agreed repository
  (owner/name, or a URL whose path is it) and whose commit is the FULL commit id. None, a short id or two different commits: the checker
  cannot check it. A delivery's commits are the parties' (V0650 (f), routers/guild.py SubmitIn): the public read names the delivered commit
  only by its digest (commit_digest: the digest of {agreement_digest, commit}), which the host checker matches against its own mirror.
THE CHECKER is the host checker (CODE_CHANGES_CHECKER_PUBLIC_KEY; its host script is the stack's scripts/codecheck/code_change_check.py
  ci-verdict). It reads the agreement and the delivery from GET /api/v1/acceptance/{rail}/{ref}, every status of the commit from its code
  host and the touched paths and the secret scan from its mirror, and signs a theprotocol.acceptance-verdict/1 whose evidence_digest is the
  digest of what it read. That EVIDENCE (theprotocol.acceptance-ci-evidence/1) is filed BESIDE the verdict, checked here, and never
  recorded: the rails' event logs are public, and they keep the verdict and hashes only (quantum's rule, services/quantum_acceptance.py):
    {type, repository, base, commit, merge_base, ci_state, checks: {each named check: its state}, touched_count,
     outside: [the first touched paths outside the declared ones], outside_count, secret_findings}
  and, when the delivery names no commit it can check, the same members with commit null and no facts. A named check's state: success;
  pending (a run of it is under way); cancelled (its runs were cancelled before one finished); skipped (its run skipped it); missing (no
  status at all); or what a run that finished reported (failure, error, and any other word: red).
THE RULE (outcome_of), the same in both repositories word for word, pinned by one shared vector (tests/fixtures/acceptance_ci_vector_v0677.json):
  failed           the commit changes nothing against the base, touches a path outside the declared ones, holds a secret shape in a
                   touched file, or a named check is red (any state but success, pending, cancelled, missing or skipped): decided as soon
                   as it is seen;
  no verdict yet   otherwise, while a named check is pending or cancelled (a re-run may finish it), or one is missing or skipped while the
                   commit's CI has not finished (or not started): past the verdict's time the poster's own check decides;
  could_not_check  the delivery names no single full commit of the repository, or a named check did not run (CI finished without it,
                   or skipped it): the order falls back to the poster's own check (acceptance.settlement_gate);
  passed           every named check green, every touched path inside the declared ones, no secret shape.
  A verdict's reason is the rule's own words for its evidence (reason_of): it is recorded with the verdict, and public, so it names no
  path and no commit.
THE NAMED TESTS AND THEIR CONTROL (V0677 77-A3b, order gwo_b7e05450b4aa02b8b5ac7f78; the design's "a test names its own control"): a ci
  agreement may also name `tests` (1 to 20 test ids: a test file's path from the repository's root, ending .py, then ::its class or
  function) and, with them, its `control`: how those same tests must fail. {kind: base} (the delivery's other changes undone, the named
  tests' own files kept), {kind: paths, paths} (these paths as they are on the base; never a named test's own file) or {kind: patch, path}
  (a patch, a file of the delivery, applied; never one that changes a named test's own file). The checker runs the tests on the delivered
  commit and then under the control, in a container with no network and no secrets, and signs the record's second version
  (theprotocol.acceptance-ci-evidence/2): the first version's members and tests {each: its state on the commit}, control (the agreed one),
  under_control {each: its state there}, runner_image (the id of the image they ran in). A test's state: passed, failed, error, timed_out
  or not_run. The rule, after the first version's (tests/fixtures/acceptance_ci_vector_v2_v0677.json):
  failed           a named test does not pass on the delivered commit (failed, error or timed out);
  could_not_check  a named test did not run on the commit, or under the control;
  no_control       a named test passes under the control too: it proves nothing, and that is not a pass (a ci verdict's outcome only);
  passed           every named test passes on the commit and fails under the control (failed, error or timed out there).
  A ci agreement without tests is checked by the first version, exactly as before.
The registry takes a ci verdict only when its evidence is for the agreed repository and base and for the delivered commit, its outcome
follows from it by the rule, and its reason is the rule's words (verdict_problem): the checker signs the facts, and the registry checks they
say what the outcome says. Nothing here moves a unit, reads or writes the database, or changes a status.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Mapping, Optional, Tuple
from urllib.parse import urlparse

from . import quantum_receipts as qr
from .code_changes import MAX_PATH_LEN, MAX_PATHS, _malformed as _malformed_path, path_inside

EVIDENCE_TYPE = "theprotocol.acceptance-ci-evidence/1"
PARAMS = ("repository", "base", "checks", "paths")
EVIDENCE_MEMBERS = frozenset({"type", "repository", "base", "commit", "merge_base", "ci_state", "checks", "touched_count", "outside",
                              "outside_count", "secret_findings"})
# V0677 77-A3b (DESIGN_2026-11-25_AGREED_TESTS.md, "a test names its own control"): a ci agreement may name the tests to run on the
# delivered commit and how those same tests must fail (its control). The checker runs both and signs the record's second version; a ci
# agreement without them is checked by the first version, as before.
EVIDENCE_TYPE_2 = "theprotocol.acceptance-ci-evidence/2"
TEST_PARAMS = ("tests", "control")
EVIDENCE_MEMBERS_2 = EVIDENCE_MEMBERS | frozenset({"tests", "control", "under_control", "runner_image"})
CONTROL_KINDS = ("base", "paths", "patch")
TEST_STATES = ("passed", "failed", "error", "timed_out", "not_run")
FAILS = ("failed", "error", "timed_out")             # a test that does not pass: on the commit a failure, under the control what it must do
NO_CONTROL = "no_control"                             # the tests pass under the control too: they prove nothing, and that is not a pass
MAX_TESTS, MAX_TEST_ID = 20, 400
MAX_EVIDENCE_BYTES_2 = 40_000                        # the second version names each test twice (on the commit, under the control)
# A1's verdict (services/acceptance.py), the evidence's digest only: a ci verdict carries these and nothing else
VERDICT_MEMBERS = frozenset({"type", "agreement_digest", "delivery_digest", "outcome", "evidence_digest", "reason", "checker", "signed_at",
                             "signature"})
MAX_CHECKS, MAX_CHECK_LEN, MAX_OUTSIDE_LISTED, MAX_REASON, MAX_EVIDENCE_BYTES = 20, 200, 10, 300, 16_000
GREEN, WAITING, NOT_RUN = "success", ("pending", "cancelled"), ("missing", "skipped")
CI_STATES = ("success", "failure", "error", "pending", "none", "unknown")
CI_NOT_FINISHED = ("pending", "none")
NO_CANONICAL_FORM = ("the delivery has no canonical JSON form (it holds a fraction, an integer past 2^53 - 1 or a key that is not ASCII): "
                     "no verdict can name it")

_REPO = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
_COMMIT = re.compile(r"^[0-9a-f]{40}([0-9a-f]{24})?$")
_CHECK = re.compile(r"^[ -~]{1,%d}$" % MAX_CHECK_LEN)
_STATE = re.compile(r"^[a-z_]{1,40}$")
_TEST_ID = re.compile(r"^[A-Za-z0-9_./-]{1,250}\.py(::[A-Za-z0-9_.=,\[\]-]{1,140}){0,3}$")
_IMAGE = re.compile(r"^sha256:[0-9a-f]{64}$")


def has_tests(params: Any) -> bool:
    """77-A3b: whether a ci agreement names its tests and their control (the record's second version), else the first version's rule."""
    return isinstance(params, dict) and any(k in params for k in TEST_PARAMS)


def test_file(test_id: str) -> str:
    """The file a test id names (the part before its first '::')."""
    return test_id.split("::", 1)[0]


def _tests_problems(params: Mapping[str, Any]) -> List[str]:
    out: List[str] = []
    if not all(k in params for k in TEST_PARAMS):
        return ["params: tests and control come together: the tests that must pass on the delivered commit, and how they must fail"]
    tests = params.get("tests")
    if (not isinstance(tests, list) or not 1 <= len(tests) <= MAX_TESTS or len(set(map(str, tests))) != len(tests)
            or not all(isinstance(t, str) and len(t) <= MAX_TEST_ID and _TEST_ID.fullmatch(t) and not _malformed_path(test_file(t))
                       for t in tests)):
        out.append(f"params.tests: 1 to {MAX_TESTS} different test ids (a test file's path from the repository's root, ending .py, then "
                   f"::its class or function, at most {MAX_TEST_ID} characters each)")
    c = params.get("control")
    kind = c.get("kind") if isinstance(c, dict) else None
    if kind not in CONTROL_KINDS:
        out.append("params.control: {kind: base} (the tests fail with the delivery's other changes undone), {kind: paths, paths: [...]} "
                   "(they fail with these paths as they are on the base), or {kind: patch, path: ...} (they fail with that patch, a file "
                   "of the delivery, applied)")
    elif kind == "base" and set(c) != {"kind"}:
        out.append("params.control: {kind: base} names nothing else")
    elif kind == "paths" and (set(c) != {"kind", "paths"} or not isinstance(c.get("paths"), list) or not 1 <= len(c["paths"]) <= MAX_PATHS
                              or any(_malformed_path(p) for p in c["paths"]) or len(set(c["paths"])) != len(c["paths"])):
        out.append(f"params.control: {{kind: paths, paths: 1 to {MAX_PATHS} different paths (relative, forward slashes, no '..')}}")
    elif kind == "paths" and isinstance(tests, list) and any(isinstance(t, str) and path_inside(test_file(t), c["paths"]) for t in tests):
        out.append("params.control: its paths never hold a named test's own file (the tests must still be there to fail)")
    elif kind == "patch" and (set(c) != {"kind", "path"} or _malformed_path(c.get("path"))):
        out.append("params.control: {kind: patch, path: the patch file's path in the delivered commit (relative, forward slashes, no '..')}")
    return out


# ── the agreement ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def params_problems(params: Any) -> List[str]:
    """What is wrong with a ci agreement's params, else []."""
    if not isinstance(params, dict):
        return ["params: {repository, base, checks, paths} (a ci test names its repository, base, checks and declared paths)"]
    out: List[str] = []
    extra = sorted(str(k) for k in set(params) - set(PARAMS) - set(TEST_PARAMS))
    if extra:
        out.append(f"params: unknown members: {', '.join(extra)} (a ci test names {', '.join(PARAMS)}, and may name "
                   f"{' and '.join(TEST_PARAMS)})")
    repo = params.get("repository")
    if not isinstance(repo, str) or not _REPO.fullmatch(repo) or ".." in repo:
        out.append("params.repository: owner/name of a repository on the host's code host")
    base = params.get("base")
    if not isinstance(base, str) or not _COMMIT.fullmatch(base):
        out.append("params.base: the full id of the commit the work starts from (a branch moves between the agreement and the check)")
    checks = params.get("checks")
    if (not isinstance(checks, list) or not 1 <= len(checks) <= MAX_CHECKS
            or not all(isinstance(c, str) and _CHECK.fullmatch(c) and c == c.strip() for c in checks) or len(set(checks)) != len(checks)):
        out.append(f"params.checks: 1 to {MAX_CHECKS} different status contexts that must be green on the delivered commit "
                   f"(printable ASCII, up to {MAX_CHECK_LEN} characters each)")
    paths = params.get("paths")
    if (not isinstance(paths, list) or not 1 <= len(paths) <= MAX_PATHS or any(_malformed_path(p) for p in paths)
            or len(set(paths)) != len(paths)):
        out.append(f"params.paths: 1 to {MAX_PATHS} different declared paths (relative, forward slashes, no '..')")
    if has_tests(params):
        out.extend(_tests_problems(params))
    return out


# ── the delivery ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def _repo_name(repo: Any) -> str:
    """owner/name as a delivery names its repository: owner/name, owner/name.git, or a URL whose path is that."""
    s = str(repo or "").strip()
    if "://" in s:
        s = urlparse(s).path
    s = s.strip("/")
    return s[:-4] if s.endswith(".git") else s


def deliverable_of(rail: str, row: Mapping[str, Any]) -> Any:
    from . import acceptance as acc
    d = row.get("deliverable") if rail == "guild_work_order" else (row.get("_milestone") or {}).get("deliverable")
    return acc._payload(d) if d is not None else None


def delivered_commit(params: Mapping[str, Any], deliverable: Any) -> Tuple[Optional[str], Optional[str]]:
    """(the full commit the delivery names for the agreed repository, None) or (None, why there is none to check)."""
    repo = params.get("repository")
    want = str(repo or "").lower()          # a code host names owner/name in any case; the label only picks the agreed repository's entry
    commits = deliverable.get("commits") if isinstance(deliverable, dict) else None
    named = sorted({str(c.get("commit") or "").strip().lower() for c in (commits if isinstance(commits, list) else [])
                    if isinstance(c, dict) and _repo_name(c.get("repo")).lower() == want and c.get("commit")})
    if not named:
        return None, (f"the delivery names no commit of {repo}: the Guild submit's commits field carries "
                      f"{{repo: {repo}, commit: the full commit id}}")
    if len(named) > 1:
        return None, f"the delivery names {len(named)} commits of {repo}: an agreed ci test checks one"
    if not _COMMIT.fullmatch(named[0]):
        return None, f"the delivery names its commit of {repo} in short: the agreed test checks the full commit id"
    return named[0], None


def no_commit_problem(repo: Any) -> str:
    """The public read's one sentence for a delivery that names no single full commit: how many it names, or in what form, is the
    parties' (V0650 (f): anyone else reads only that commits were linked)."""
    return (f"the delivery names no single full commit of {repo}: the Guild submit's commits field carries "
            f"{{repo: {repo}, commit: the full commit id}}")


def commit_digest(agreement_digest: Any, commit: str) -> str:
    """How the public read names the delivered commit: the digest of {agreement_digest, commit}. Whoever holds the repository can match it
    against its commits, as the host checker does in its mirror; anyone else reads only that a commit was linked (V0650 (f))."""
    return qr.digest_of({"agreement_digest": agreement_digest, "commit": commit})


def delivery_view(rail: str, row: Mapping[str, Any], recorded: Mapping[str, Any]) -> Dict[str, Any]:
    """For the public read: the delivery standing by its digest, so a checker finds the delivery it judges (the deliverable itself stays
    the parties'), and for a ci test the commit the test is about, by its digest only. `recorded` is the agreement event's payload. A delivery
    with no canonical JSON form has no digest: the read says so, in words that name no member of it, instead of failing."""
    from . import acceptance as acc
    agreement = recorded.get("agreement") or {}
    work = row if rail == "guild_work_order" else (row.get("_milestone") or {})
    sub = acc.submitted_at(rail, row)
    try:
        digest, digest_problem = acc.delivery_digest(rail, row), None
    except (qr.ReceiptError, RecursionError):   # never the error's own text: it names where in the deliverable the value sits
        digest, digest_problem = None, NO_CANONICAL_FORM
    view: Dict[str, Any] = {"status": work.get("status"), "digest": digest, "digest_problem": digest_problem,
                            "submitted_at": sub.isoformat() if sub else None}
    if agreement.get("kind") == "ci":
        params = agreement.get("params") or {}
        commit, _detail = delivered_commit(params, deliverable_of(rail, row))
        view["commit_digest"] = commit_digest(recorded.get("agreement_digest"), commit) if commit else None
        view["commit_problem"] = None if commit else no_commit_problem(params.get("repository"))
    return view


# ── the verdict ───────────────────────────────────────────────────────────────────────────────────────────────────────────

def _count(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= qr.MAX_INT


def evidence_problems(params: Mapping[str, Any], ev: Any) -> List[str]:
    """What is wrong with the shape of a ci verdict's evidence, else []."""
    if not isinstance(ev, dict):
        return [f"a ci verdict is filed with the host checker's evidence beside it ({EVIDENCE_TYPE})"]
    try:
        size = len(qr.canonical(ev))
    except (qr.ReceiptError, RecursionError):
        return ["evidence: canonical JSON (no fraction, no integer past 2^53 - 1, ASCII keys)"]
    second = has_tests(params)
    cap = MAX_EVIDENCE_BYTES_2 if second else MAX_EVIDENCE_BYTES
    if size > cap:
        return [f"evidence: at most {cap} bytes"]
    members, kind = (EVIDENCE_MEMBERS_2, EVIDENCE_TYPE_2) if second else (EVIDENCE_MEMBERS, EVIDENCE_TYPE)
    if set(ev) != members:
        return [f"evidence: the members {', '.join(sorted(members))} ({kind})"]
    out: List[str] = []
    if ev["type"] != kind:
        out.append(f"evidence.type: {kind}")
    if second and ev["control"] != params.get("control"):
        out.append("evidence.control: the agreed control, as agreed")
    if ev["commit"] is None:
        if (ev["merge_base"], ev["ci_state"], ev["checks"], ev["touched_count"], ev["outside"], ev["outside_count"],
                ev["secret_findings"]) != (None, None, {}, None, [], None, None):
            out.append("evidence: with no commit it carries no facts")
        if second and (ev["tests"], ev["under_control"], ev["runner_image"]) != ({}, {}, None):
            out.append("evidence: with no commit no test ran")
        return out
    named = list(params.get("checks") or [])
    if not isinstance(ev["commit"], str) or not _COMMIT.fullmatch(ev["commit"]):
        out.append("evidence.commit: the full commit id")
    if not isinstance(ev["merge_base"], str) or not _COMMIT.fullmatch(ev["merge_base"]):
        out.append("evidence.merge_base: the full commit id")
    if ev["ci_state"] not in CI_STATES:
        out.append(f"evidence.ci_state: one of {', '.join(CI_STATES)}")
    checks = ev["checks"]
    if not isinstance(checks, dict) or set(checks) != set(named) or not all(isinstance(s, str) and _STATE.fullmatch(s) for s in checks.values()):
        out.append("evidence.checks: each named check, with its state")
    outside = ev["outside"]
    if (not isinstance(outside, list) or len(outside) > MAX_OUTSIDE_LISTED
            or not all(isinstance(p, str) and 0 < len(p) <= MAX_PATH_LEN for p in outside)):
        out.append(f"evidence.outside: at most {MAX_OUTSIDE_LISTED} paths of up to {MAX_PATH_LEN} characters")
    if not (_count(ev["touched_count"]) and _count(ev["outside_count"]) and _count(ev["secret_findings"])):
        out.append("evidence: touched_count, outside_count and secret_findings are counts")
    elif isinstance(outside, list) and (len(outside) != min(ev["outside_count"], MAX_OUTSIDE_LISTED)
                                        or ev["outside_count"] > ev["touched_count"] or ev["secret_findings"] > ev["touched_count"]):
        out.append(f"evidence: the counts do not fit the paths (the first {MAX_OUTSIDE_LISTED} outside paths are listed)")
    if second:
        tests = list(params.get("tests") or [])
        for member in ("tests", "under_control"):
            got = ev[member]
            if not isinstance(got, dict) or set(got) != set(tests) or not all(v in TEST_STATES for v in got.values()):
                out.append(f"evidence.{member}: each named test, with one of {', '.join(TEST_STATES)}")
        if not (isinstance(ev["runner_image"], str) and _IMAGE.fullmatch(ev["runner_image"])):
            out.append("evidence.runner_image: the id (sha256:...) of the image the tests ran in")
    return out


def outcome_of(params: Mapping[str, Any], ev: Mapping[str, Any]) -> Tuple[Optional[str], List[str]]:
    """The rule: (passed | failed | could_not_check, its words) for well-formed evidence (evidence_problems), or (None, its words) while a
    named check has not finished: no verdict yet. The words name counts and the agreement's own checks, never a path or a commit."""
    if ev.get("commit") is None:
        return "could_not_check", ["the delivery names no single full commit of the agreed repository"]
    named = list(params.get("checks") or [])
    states = ev["checks"]
    failed: List[str] = []
    if ev["touched_count"] == 0:
        failed.append("the delivered commit changes nothing against its base")
    if ev["outside_count"]:
        failed.append(f"{ev['outside_count']} touched path(s) outside the declared ones")
    if ev["secret_findings"]:
        failed.append(f"{ev['secret_findings']} touched file(s) hold a secret shape")
    failed += [f"the check {n!r} is {states[n]}" for n in named if states[n] != GREEN and states[n] not in WAITING and states[n] not in NOT_RUN]
    if failed:
        return "failed", failed
    unfinished = ev["ci_state"] in CI_NOT_FINISHED
    if any(states[n] in WAITING for n in named) or (unfinished and any(states[n] in NOT_RUN for n in named)):
        waiting: List[str] = []
        for n in named:
            if states[n] == "pending":
                waiting.append(f"the check {n!r} is still running")
            elif states[n] == "cancelled":
                waiting.append(f"the check {n!r} was cancelled (a re-run may finish it)")
            elif states[n] == "missing" and unfinished:
                waiting.append(f"the check {n!r} has no status yet")
            elif states[n] == "skipped" and unfinished:
                waiting.append(f"the check {n!r} was skipped while the commit's CI has not finished")
        return None, waiting
    not_run = [n for n in named if states[n] in NOT_RUN]
    if not_run:
        return "could_not_check", [f"the check {n!r} did not run on the commit ({states[n]})" for n in not_run]
    checked = (f"{len(named)} named check(s) green; {ev['touched_count']} touched path(s), each inside the declared ones; "
               "no secret shape")
    if not has_tests(params):
        return "passed", [checked]
    # 77-A3b: the named tests on the delivered commit, then under the control; the words name counts only
    tests, on, under = list(params.get("tests") or []), ev["tests"], ev["under_control"]
    bad = [t for t in tests if on[t] in FAILS]
    if bad:
        return "failed", [f"{len(bad)} of {len(tests)} named test(s) do not pass on the delivered commit"]
    missing = [t for t in tests if on[t] == "not_run"]
    if missing:
        return "could_not_check", [f"{len(missing)} of {len(tests)} named test(s) did not run on the delivered commit"]
    unrun = [t for t in tests if under[t] == "not_run"]
    if unrun:
        return "could_not_check", [f"{len(unrun)} of {len(tests)} named test(s) did not run under the control"]
    proving = [t for t in tests if under[t] in FAILS]
    if len(proving) != len(tests):
        return NO_CONTROL, [f"{len(tests) - len(proving)} of {len(tests)} named test(s) pass under the control too: they prove nothing"]
    return "passed", [checked, f"{len(tests)} named test(s) pass on the commit and fail under the control"]


def reason_of(words: List[str]) -> str:
    """A ci verdict's reason: the rule's words, joined (at most MAX_REASON characters)."""
    return "; ".join(words)[:MAX_REASON]


def verdict_problem(agreement: Mapping[str, Any], verdict: Mapping[str, Any], evidence: Any, rail: str,
                    row: Mapping[str, Any]) -> Optional[str]:
    """For a ci agreement (acceptance.file_verdict asks it after the signature): None when the verdict carries A1's members only, its
    evidence (filed beside it) is the host checker's for the agreed repository and base and for the delivered commit, its outcome follows
    from that evidence by the rule and its reason is the rule's words; else why not."""
    params = agreement.get("params") or {}
    if set(verdict) != VERDICT_MEMBERS:
        return (f"a ci verdict carries {', '.join(sorted(VERDICT_MEMBERS))} and nothing else: its evidence is filed beside it, checked "
                "and never recorded (the verdict is, and is public)")
    problems = evidence_problems(params, evidence)
    if problems:
        return "; ".join(problems)
    if verdict.get("evidence_digest") != qr.digest_of(evidence):
        return "evidence_digest is not the digest of the evidence filed beside the verdict"
    if evidence["repository"] != params.get("repository") or evidence["base"] != params.get("base"):
        return "the evidence reads another repository or base than the agreed ones"
    commit, _why = delivered_commit(params, deliverable_of(rail, row))
    if evidence["commit"] != commit:
        return ("the evidence is for another commit than the one the delivery names" if commit else
                "the delivery names no commit the checker can check: its only verdict is could_not_check, with no facts")
    outcome, words = outcome_of(params, evidence)
    if outcome is None:
        return "a named check had not finished when the checker read the commit: no verdict yet"
    if outcome != verdict.get("outcome"):
        return f"the outcome {verdict.get('outcome')!r} does not follow from the evidence (the agreed rule gives {outcome})"
    if verdict.get("reason") != reason_of(words):
        return ("the reason is not the rule's own words for this evidence: it is recorded with the verdict, and public, so it names no path "
                "and no commit")
    return None
