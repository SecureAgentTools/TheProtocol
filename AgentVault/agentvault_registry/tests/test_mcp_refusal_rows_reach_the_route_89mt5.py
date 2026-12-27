"""89-MT5: every refusal row's call gets as far as its route, or the tool's own words are the ones the row pins."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent


@pytest.fixture(scope="module")
def survey(tmp_path_factory):
    out = tmp_path_factory.mktemp("refusals") / "rows.json"
    r = subprocess.run([sys.executable, str(HERE / "mcp_refusal_row_survey.py"), str(out)],
                       capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(out.read_text(encoding="utf-8"))


def says_the_pinned_words(row, text=None) -> bool:
    """Any of the row's words, case and all, as the evaluation reads them (test_flow_mcp_lifecycle)."""
    text = str(row.get("answer") or "") if text is None else text
    return any(w in text for w in row.get("words") or [])


def stopped_short(rows) -> dict:
    """The rows that are red before their route can say anything: nothing is sent and the tool's own answer is not the
    pinned one, or the route's validation refuses the form and the row pins neither its words nor "... returned HTTP"."""
    bad = {}
    for name, row in rows.items():
        if says_the_pinned_words(row):
            continue
        # ADMIN_ROUTE, PEER_ROUTE and SWITCHED say whom a route admits or what turns it off; they refuse no form
        found = [f for f in row.get("found") or [] if f[0] not in ("ADMIN_ROUTE", "PEER_ROUTE", "SWITCHED")]
        if not row.get("sent"):
            bad[name] = f"nothing was sent: {row.get('raised') or row.get('answer')}"
        elif found and not (says_the_pinned_words(row, json.dumps(found))
                            or any(w.endswith("returned HTTP") for w in row.get("words") or [])):
            bad[name] = f"the route's validation refuses it: {found}"
    return bad


def test_the_survey_saw_the_refusal_rows(survey):
    assert len(survey) > 300
    assert not [n for n, row in survey.items() if row.get("missing")]
    assert survey["theprotocol_getQuantumAcceptance"]["sent"], survey["theprotocol_getQuantumAcceptance"]


def test_what_counts_as_stopped_short():
    own_words = "rail must be one of guild_work_order, contract_milestone (got 'guild')"
    rows = {
        "stopped_by_the_tool": {"sent": [], "found": [], "words": ["no_quantum_acceptance"], "answer": own_words},
        "does_not_bind": {"sent": [], "found": [], "words": ["not found"], "raised": "TypeError: missing 'reason'"},
        "form_refused": {"sent": ["POST /x"], "found": [["MISSING", "body -> a Field required"]], "words": ["not found"]},
        "tools_own_refusal": {"sent": [], "found": [], "words": ["never there", "rail must be"], "answer": own_words},
        "reaches_the_handler": {"sent": ["GET /x"], "found": [["ADMIN_ROUTE", "admins"]], "words": ["not found"]},
        "asks_for_the_422": {"sent": ["POST /x"], "found": [["MISSING", "a Field required"]], "words": ["Field required"]},
        "any_http_answer": {"sent": ["POST /x"], "found": [["TYPE", "not an integer"]], "words": ["t returned HTTP"]},
    }
    assert sorted(stopped_short(rows)) == ["does_not_bind", "form_refused", "stopped_by_the_tool"]


def test_every_refusal_row_reaches_its_route(survey):
    assert not stopped_short(survey)


def test_the_sentinel_of_a_row_is_the_agent_the_survey_signs_in_as():
    """As on a live run, where a tier 2 row signs in as the sentinel: a tool that acts only for its caller sees itself."""
    sys.path.insert(0, str(HERE))
    import mcp_refusal_row_fill as R    # never the survey itself here: it replaces httpx's send for the whole process

    assert R.filled({"upgrader_agent_did": "${sentinel_did}"}) == {"upgrader_agent_did": R.CALLER}
    assert R.filled("${other_agent_did}") != R.CALLER

