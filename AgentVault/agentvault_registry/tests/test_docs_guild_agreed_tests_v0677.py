"""V0677 77-A7 (order gwo_c8e0a15a562dcb8d88a68305; DESIGN_2026-11-25_AGREED_TESTS.md, part A7): chapter 26 documents agreed tests, and every
example in its section is the code's own answer.

The section "Agreed Tests: Accepted by a Test Named Beforehand" (static/.../assets/docs/oracle/26_guild.md) says: the two documents, the kinds open
today, the gate at the verify step, the switch, the routes, the MCP tools and the SDK's offline check. Pinned here against the code (and run
through the real routes on a real Postgres by tests/test_mcp_acceptance_tools_v0677_db.py):
  * the agreement example is a body the route takes and an agreement the registry accepts, for the golden order; its recorded digest is the golden one;
  * the verdict example IS the verdict the registry's own functions make for the golden order (tests/test_acceptance_golden_vector_v0677.py);
  * every refusal in its tables is a code the rail raises, at the status the table says; the gate's two codes are raised at 409;
  * the switch's words and its off sentence are the code's; "attested is open today" is KINDS_OPEN, so a kind opening reddens this test until
    the chapter says so; the quoted refusal of a kind not open is the registry's own sentence;
  * every route it names is a route of the app; every tool it names is dispatched; its links land on headings of the chapter;
  * the offline check's output is the SDK's, line for line (theprotocol-sdk tests/test_acceptance_offline.py pins the same lines).
RED before: the chapter names no agreed test.
"""
from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest

from agentvault_registry.routers import acceptance as R
from agentvault_registry.services import acceptance as acc
from agentvault_registry.services import quantum_receipts as qr

HERE = Path(__file__).resolve().parent
CHAPTER = HERE.parent / "src" / "agentvault_registry" / "static" / "new_registry_frontend" / "src" / "assets" / "docs" / "oracle" / "26_guild.md"
HEADING = "## Agreed Tests: Accepted by a Test Named Beforehand"

_spec = importlib.util.spec_from_file_location("golden_vector_v0677", HERE / "test_acceptance_golden_vector_v0677.py")
G = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(G)

# the SDK's own output for the golden order (theprotocol-sdk tests/test_acceptance_offline.py EXPECTED_LINES)
OFFLINE_LINES = [
    "ok   the agreement is a theprotocol.acceptance/1 as a registry records it (attested, checked by the agent "
    "did:theprotocol:6f1e3c2a-9b8d-4e7f-a1c2-b3d4e5f60718)",
    "ok   the verdict names this agreement (sha256:db2b2cb9b82dd82c)",
    "ok   the agreement binds this work and its spec (guild_work_order gwo_5e1d2c3b4a5f60718293a4b5)",
    "ok   the verdict names this delivery (sha256:8ee7a843098663e2)",
    "ok   the verdict is a theprotocol.acceptance-verdict/1 (passed)",
    "ok   the verdict names the agreed checker",
    "ok   the checker is neither party of the work",
    "ok   the verdict's Ed25519 signature verifies",
    "ok   it is signed with a key of the agreed checker",
    "ok   the verdict is the one the registry recorded (sha256:6047339336ddb660)",
    "VALID: the agreed checker's verdict on this delivery: the test (attested) PASSED (10 of 10 checked)",
]


def _chapter() -> str:
    return CHAPTER.read_text(encoding="utf-8")


def _section() -> str:
    text = _chapter()
    assert HEADING in text, "chapter 26 has no section on agreed tests"
    return text.split(HEADING, 1)[1].split("\n## ", 1)[0]


def _flat(t: str) -> str:
    return re.sub(r"\s+", " ", t)


def _blocks(lang: str):
    return [b for lg, b in re.findall(r"^```([a-z]*)\n(.*?)^```", _section(), re.S | re.M) if lg == lang]


def slugify(text: str) -> str:
    """The console's heading anchors (composables/docs/useDocsMarkdown.ts slugify)."""
    s = re.sub(r"[^\w\s-]", "", text.lower()).strip()
    return re.sub(r"^-+|-+$", "", re.sub(r"[\s_-]+", "-", s))


def test_the_section_says_its_parts_in_order_and_no_unfinished_sentence():
    s = _section()
    last = -1
    for sub in ("### The agreement", "### The verdict", "### The gate at the verify step", "### Checking a verdict offline"):
        at = s.find(sub)
        assert at > last, f"{sub!r} is missing or out of order"
        last = at
    assert "TODO" not in s and "TBD" not in s and "XXX" not in s
    t = _flat(s)
    for words in ("A dispute stays a person's ruling", "never arbitration", "it moves no unit of its own", "once and never changed after",
                  "before its first bid", "one verdict per delivery", "a poster never names a key of its own"):
        assert words in t, words


def test_the_switch_its_words_and_its_off_sentence_are_the_codes():
    s = _section()
    rows = re.findall(r"^\| `([a-z]+)` \| ", s, re.M)
    assert tuple(rows[:3]) == acc.MODES
    assert f"`403 {R.SWITCHED_OFF}`" in s
    assert "`GUILD_ACCEPTANCE_MODE`, off unless set" in s and "`guild_acceptance_mode`" in s
    ops = _chapter().split("\n## Operations: Running a Guild\n", 1)[1]
    assert re.search(r"^\| `GUILD_ACCEPTANCE_MODE` \| `off` \|", ops, re.M), "the operator's table names the switch"


def test_the_agreement_example_is_a_body_the_route_takes_and_an_agreement_the_registry_accepts():
    (body,) = [json.loads(b) for b in _blocks("json") if '"agreement"' in b and '"rail"' in b]
    model = R.AgreeIn(**body)                                               # the route's own body model
    assert set(body) <= set(R.AgreeIn.model_fields) and model.rail == "guild_work_order"
    assert acc.check_agreement(body["agreement"]) == []
    assert (body["ref"], body["agreement"]["checker"]["did"]) == (G.ORDER_ID, G.ATTESTOR)
    _order, agreement, _v = G._documents()
    assert acc.normalized(body["agreement"], agreement["binding"]) == agreement      # what the registry records for it
    assert qr.digest_of(agreement) == G.AGREEMENT_DIGEST


def test_the_verdict_example_is_the_one_the_registrys_own_functions_make():
    (verdict,) = [json.loads(b) for b in _blocks("json") if '"theprotocol.acceptance-verdict/1"' in b]
    _order, agreement, made = G._documents()
    assert verdict == made
    assert acc.signature_problem(verdict, [qr.public_jwk(G._key())]) is None
    assert qr.digest_of(verdict) == G.VERDICT_DIGEST and verdict["agreement_digest"] == qr.digest_of(agreement)
    assert f"the delivery `{json.dumps(G.DELIVERABLE)}` of the order above" in _flat(_section())    # the delivery it was made for


def test_the_kinds_open_today_are_the_codes_and_the_quoted_refusal_is_the_registrys_sentence(monkeypatch):
    t = _flat(_section())
    m = re.search(r"\*\*The kinds\.\*\* (.+?) (?:is|are) open today", t)
    assert m, "chapter 26 says which kinds are open today"
    assert set(re.findall(r"`([a-z_]+)`", m.group(1))) == set(acc.KINDS_OPEN), \
        "a kind opened or closed: say so in chapter 26's agreed tests (the kinds open today)"
    for kind in acc.KINDS:
        assert f"`{kind}`" in t, kind
    # 90-DT: the chapter quotes the two refusals a registry gives today (a word that is no kind; a switched kind whose
    # switch is off), each as the start of the registry's own sentence; the route's detail is "<code>: <sentence>"
    no_kind = re.search(r"a word that is no kind answers `(invalid: kind: one of) \.\.\.`", t)
    assert no_kind
    said = "invalid: " + "; ".join(acc.check_agreement({"kind": "no-such-kind", "params": {}}))
    assert said.startswith(no_kind.group(1)), said
    switched = re.search(r"where its switch is off answers `(invalid: kind: tolerance is not open on this registry \()\.\.\.\)`", t)
    assert switched
    monkeypatch.setattr(acc, "kinds_open", lambda: tuple(acc.KINDS_OPEN))                    # a registry that serves no compute workloads
    said = "invalid: " + "; ".join(acc.check_agreement({"kind": "tolerance", "params": {}}))
    assert said.startswith(switched.group(1)), said
    assert "is not open yet" not in t


def test_every_refusal_in_its_tables_is_raised_by_the_rail_at_that_status():
    rows = re.findall(r"^\| [^|]+ \| `(\d{3}) ([a-z_]+)` \|$", _section(), re.M)
    assert len(rows) >= 12, rows
    src = Path(acc.__file__).read_text(encoding="utf-8")
    raised: dict = {}
    for m in re.finditer(r"AcceptanceRefusal\((\d{3}), \"([a-z_]+)\"", src):
        raised.setdefault(m.group(2), set()).add(m.group(1))
    # V0683 83-PB: a witness's refusals come from acceptance_witness (witness_problem returns (code, sentence), and both of
    # its callers raise that at 409)
    from agentvault_registry.services import acceptance_witness as aw
    wsrc = Path(aw.__file__).read_text(encoding="utf-8")
    for m in re.finditer(r"AcceptanceRefusal\((\d{3}), \"([a-z_]+)\"", wsrc):
        raised.setdefault(m.group(2), set()).add(m.group(1))
    assert "AcceptanceRefusal(409, why[0], why[1])" in wsrc and "AcceptanceRefusal(409, wwhy[0], wwhy[1])" in src
    problem = wsrc.split("async def witness_problem", 1)[1].split("\nasync def ", 1)[0]
    for code in re.findall(r'return "([a-z_]+)", ', problem):
        raised.setdefault(code, set()).add("409")
    for status, code in rows:
        assert status in raised.get(code, set()), f"{code} is documented at {status}, raised at {sorted(raised.get(code, []))}"
    gate = Path(acc.__file__).read_text(encoding="utf-8").split("async def settlement_gate", 1)[1].split("\nasync def ", 1)[0]
    for code in ("acceptance_verdict_failed", "acceptance_verdict_required"):
        assert f'"{code}"' in gate and f"`409 {code}`" in _section(), code
    assert "raise HTTPException(status.HTTP_409_CONFLICT" in gate


def _app_routes():
    from agentvault_registry.main import app
    out = set()
    try:   # FastAPI 0.14x includes routers lazily: the effective routes come from iter_route_contexts (scripts/gen_reference_docs.py)
        from fastapi.routing import iter_route_contexts
        for c in iter_route_contexts(app.routes):
            path, methods = getattr(c, "path_format", None), getattr(c, "methods", None)
            if path:
                out |= {(m, path) for m in (methods or ())}
    except ImportError:
        pass
    out |= {(m, r.path_format) for r in app.routes if getattr(r, "path_format", None) for m in (getattr(r, "methods", None) or ())}
    return out


def _served(method: str, path: str, routes) -> bool:
    """A named path (its {placeholders} and $VARIABLES stand for one segment each) is served when a route of that method has a placeholder
    where it has one, and the same literal everywhere else (a literal it names may fill a route's placeholder: guild_work_order for {rail})."""
    want = ["{}" if re.fullmatch(r"\{[^}]+\}|\$[A-Z]+", seg) else seg for seg in path.strip("/").split("/")]
    for m, p in routes:
        segs = p.strip("/").split("/")
        if m == method and len(segs) == len(want) and all(r.startswith("{") or r == w for r, w in zip(segs, want)):
            return True
    return False


def test_every_route_it_names_is_a_route_of_the_registry():
    named = set(re.findall(r"`(GET|POST|PUT|PATCH|DELETE)\s+(/api/v1/[A-Za-z0-9_\-/{}]+)`", _section()))
    named |= {("GET", p) for p in re.findall(r'curl -s "\$API(/api/v1/[^"]+)"', _section())}
    assert len(named) >= 8, named
    routes = _app_routes()
    assert len(routes) > 500, "the reader saw too few routes: it is not seeing the app"
    missing = sorted((m, p) for m, p in named if not _served(m, p, routes))
    assert not missing, f"the section names routes the app does not serve: {missing}"
    assert not _served("GET", "/api/v1/acceptance/guild_work_order", routes), "control: a path no route serves is not served"


def test_every_tool_it_names_is_dispatched_and_the_reference_lists_the_three_routes():
    from agentvault_registry.mcp import server as S
    t = _section()
    tools = {"theprotocol_" + n for n in re.findall(r"`((?:agree|file|get)Acceptance\w+)`", t)}
    assert tools == {"theprotocol_agreeAcceptanceTest", "theprotocol_fileAcceptanceVerdict", "theprotocol_getAcceptanceTest"}
    assert tools <= set(S.TOOL_DISPATCH)
    ref = _chapter().split("\n## Endpoint Reference\n", 1)[1].split("\n## ", 1)[0]
    for row in ("`POST /acceptance`", "`POST /acceptance/verdicts`", "`GET /acceptance/{rail}/{ref}`"):
        assert row in ref, row
    assert "`agreeAcceptanceTest`, `fileAcceptanceVerdict` and `getAcceptanceTest`" in ref


def test_its_links_land_on_headings_of_the_chapter():
    anchors = {slugify(h) for h in re.findall(r"^#{2,4} (.+)$", _chapter(), re.M)}
    linked = set(re.findall(r"\]\(#([a-z0-9-]+)\)", _section())) | {"agreed-tests-accepted-by-a-test-named-beforehand"}
    assert linked and linked <= anchors, sorted(linked - anchors)
    assert "](#agreed-tests-accepted-by-a-test-named-beforehand)" in _chapter().split(HEADING, 1)[1].split("\n## Deadlines", 1)[1]


def test_the_offline_check_is_the_sdks_command_and_output_line_for_line():
    s = _section()
    (bash,) = _blocks("bash")
    assert "python -m theprotocol.registry.acceptance --agreement test.json --order order.json --key attestor-key.json" in bash
    (out,) = _blocks("text")
    assert out.strip().splitlines() == OFFLINE_LINES
    for digest in (G.AGREEMENT_DIGEST, G.DELIVERY_DIGEST, G.VERDICT_DIGEST):
        assert digest[:23] in out
    assert "pip install 'theprotocol-sdk[verify]'" in s
    assert "It exits 3 for a valid verdict that says `failed` or `could_not_check`" in _flat(s)


def test_the_kinds_open_are_stated_where_the_mode_is_and_the_offline_check_says_what_anchors_a_verdict():
    """The review of the first pass: registry-config states the kinds a poster may name (services/acceptance.KINDS_OPEN, none while off;
    tests/test_acceptance_agreement_shapes_v0677.py pins the field); the SDK takes the registry's record of a verdict only from the test's read
    and holds an unsigned verdict of a kind the registry recomputes to that record (theprotocol-sdk tests/test_acceptance_offline.py)."""
    t = _flat(_section())
    assert ("states the mode as `guild_acceptance_mode` and the kinds a poster may name there now as `guild_acceptance_kinds` (none while it "
            "is off)") in t
    assert "never from a digest the file carries" in t
    assert "it is valid only as the one the read records, and a `hash_match` outcome is recomputed from the delivery" in t


@pytest.mark.parametrize("phrase", ["the worker may deliver again"])
def test_it_promises_no_second_delivery_the_submit_routes_refuse(phrase):
    """The submit routes take a delivery only from awarded (an order) or pending (a milestone): the chapter promises no redelivery after a
    failed verdict (A1's refusal sentence does; named in the hand-in as found on the way)."""
    assert phrase not in _flat(_section())
