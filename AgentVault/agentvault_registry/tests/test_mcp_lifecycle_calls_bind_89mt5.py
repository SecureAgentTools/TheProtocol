"""89-MT5: every literal tool call of the tester's contract modules binds to its tool."""
import ast
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def test_every_literal_call_binds(tmp_path):
    out = tmp_path / "calls.json"
    r = subprocess.run([sys.executable, str(HERE / "mcp_lifecycle_call_survey.py"), str(out)],
                       capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stderr[-3000:]
    got = json.loads(out.read_text(encoding="utf-8"))
    assert got["seen"] > 500, got["seen"]
    assert got["bad"] == []


def test_the_scan_finds_a_call_that_does_not_bind():
    sys.path.insert(0, str(HERE))
    import mcp_lifecycle_call_survey as S

    source = (
        'rpc(T, {"peer_id": "1"}, jwt=j)\n'
        'ef.step(rpc, parse, "theprotocol_getQuantumAcceptance", "1", {"rail": "a", "nope": 1}, jwt)\n'
        'tool_row("theprotocol_getDownloadsManifest", outcomes, "1", True, code, {"files": []})\n'
        'outcomes.get("theprotocol_getQuantumAcceptance", {})\n'
        'lc()._read_back(bag, outcomes, "theprotocol_testWebhookAdmin", "SELECT 1 WHERE id = :id", {"id": "1"}, {}, "row")\n'
        '_read_back(bag, outcomes, T, "SELECT 1 WHERE e = :e", {"e": "x"}, {}, "row")\n')
    found = list(S.calls(ast.parse(source), {"T": "theprotocol_acceptComplianceBaseline"}))
    assert [(line, tool.split("_", 1)[1]) for line, tool, _k, _c in found] == [
        (1, "acceptComplianceBaseline"), (2, "getQuantumAcceptance")]
    problems = [S.problem(tool, keys, complete) for _line, tool, keys, complete in found]
    assert "expected_hash" in problems[0] and "nope" in problems[1]
    assert S.problem("theprotocol_getQuantumAcceptance", ["rail", "ref"], True) is None
