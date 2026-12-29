"""V0671 71-K1 (order gwo_1f7349c5): chapter 41 of the console's documentation, "Governed Code Changes: A Contribution From Fork to Release".
The V0667 pipeline (the public code host, the signed host checker, the independent review, the members' ballot, the maintainer's veto window, the exact-commit
merge and its bounty, the code passport, the contributor track) was spread over chapters 06, 20, 35, 38 and 40 and the operator guide. One chapter walks it end to end
and links out. Pinned the way chapter 40 is (tests/test_docs_distributions_chapter_v0667.py):

  * the chapter exists, is registered once in the reader (services/oracleChapters.ts since V0672 72-OR2, its place in Build in _order.json) and
    shows no unfinished sentence;
  * it says the eight steps and who may take part (EU governs, a member proposes, reviews and votes, an independent review, the maintainer alone vetoes);
  * NO COMMAND WITHOUT A ROUTE: every `METHOD /api/v1/...` it names is a route of the registry, found in the routers' source with its own method;
  * every refusal in its table is a code the rail raises, with the status it raises it at (a status the source does not use reddens this test);
  * every MCP tool it names is in the server's dispatch; every chapter it links is a chapter of the reader;
  * a planned thing is said to be planned in the same sentence (the Rego invariants).
RED: the chapter does not exist.
"""
from __future__ import annotations

import re
from pathlib import Path

_HERE = Path(__file__).resolve().parent
SRC = _HERE.parent / "src" / "agentvault_registry"
FE = SRC / "static" / "new_registry_frontend" / "src"
DOCS = FE / "assets" / "docs" / "oracle"
CHAPTER = DOCS / "41_governed_code_changes.md"
READER = FE / "services" / "oracleChapters.ts"      # V0672 72-OR2: the chapter table (OracleView takes it from here)
ORDER = FE / "assets" / "docs" / "oracle" / "_order.json"   # ... and its section and place are the declared order's
ROUTERS = SRC / "routers"


def _text() -> str:
    assert CHAPTER.exists(), "oracle/41_governed_code_changes.md does not exist"
    return CHAPTER.read_text(encoding="utf-8")


def _flat(t: str) -> str:
    return re.sub(r"\s+", " ", t)


def test_the_chapter_is_registered_in_the_reader_once():
    src = READER.read_text(encoding="utf-8")
    assert src.count("import ch41 from '@/assets/docs/oracle/41_governed_code_changes.md?raw'") == 1
    assert len(re.findall(r"\{ id: '41',", src)) == 1
    assert re.search(r"\{ id: '41', title: 'Governed Code Changes', subtitle: '(?:[^'\\]|\\.)+', content: ch41,", src)
    import json
    build = next(sec for sec in json.loads(ORDER.read_text(encoding="utf-8"))["sections"] if sec["name"] == "Build")
    assert build["ids"].count("41") == 1


def test_the_chapter_says_the_eight_steps_in_order():
    t = _flat(_text())
    last = -1
    for words in ("forks the code on the public code host", "signs what it read", "proposed", "independent member", "ballot", "veto window", "merged",
                  "carries it, built once, proven and rolled"):
        at = t.find(words)
        assert at > last, f"{words!r} is missing or out of order"
        last = at


def test_the_chapter_says_who_may_take_part_and_who_decides():
    t = _flat(_text())
    # 90-DT: the chapter names the setting that says which registry governs, never a network's live value
    for words in ("One registry governs code", "CODE_CHANGES_GOVERNING_REGISTRY", "every write answers 403", "A member proposes, reviews and votes", "developer passport",
                  "never done for you", "never review their own change", "one approval is needed, two for a sensitive change",
                  "veto and the go are one account's alone", "A merge is a record and a release is a release"):
        assert words in t, words


def test_the_chapter_says_what_a_proposal_refuses_and_what_never_opens():
    t = _flat(_text())
    for words in ("up to 50", "160 characters", "6,000", "never both", "never votable", "policy backstop", "own_bounty", "sensitive"):
        assert words in t, words


def test_no_unfinished_sentence_and_only_a_flow_diagram_is_fenced():
    t = _text()
    assert "TODO" not in t and "TBD" not in t and "XXX" not in t
    for lang, _body in re.findall(r"^```([a-z]*)\n(.*?)^```", t, re.S | re.M):
        assert lang == "mermaid", f"a fenced block here must be the flow diagram, not {lang!r} (a docs example is run before it is written)"


def test_every_api_path_the_chapter_names_is_a_route_of_the_registry():
    t = _text()
    named = re.findall(r"`(GET|POST|PUT|PATCH|DELETE)\s+(/api/v1/[A-Za-z0-9_\-/{}]+)`", t)
    assert len(named) >= 10, named
    declared: set[tuple[str, str]] = set()
    for f in ROUTERS.glob("*.py"):
        for m in re.finditer(r"@router\.(get|post|put|patch|delete)\(\s*\"(/api/v1/[^\"]+)\"", f.read_text(encoding="utf-8")):
            declared.add((m.group(1).upper(), m.group(2)))

    def shape(p: str) -> str:
        return re.sub(r"\{[^}]+\}", "{}", p)
    have = {(m, shape(p)) for m, p in declared}
    missing = sorted({(m, p) for m, p in named if (m, shape(p)) not in have})
    assert not missing, f"the chapter names routes that no router declares: {missing}"


def test_every_refusal_in_the_table_is_raised_by_the_rail_at_that_status():
    t = _text()
    rows = re.findall(r"^\| `([a-z_]+)` \| ([0-9]{3}(?: or [0-9]{3})?) \|", t, re.M)
    assert len(rows) >= 12, rows
    svc = (SRC / "services" / "code_changes.py").read_text(encoding="utf-8")
    raised: dict[str, set[str]] = {}
    for m in re.finditer(r"CodeChangeRefusal\((?:503 if code == \"no_checker\" else )?(?:422 if code == \"unsigned\" else )?(\d{3}), \"([a-z_]+)\"", svc):
        raised.setdefault(m.group(2), set()).add(m.group(1))
    # 90-DT: the repository account's refusals are the rail's too (services/repo_accounts.py, answered by routers/code_changes.py)
    acc = (SRC / "services" / "repo_accounts.py").read_text(encoding="utf-8")
    for m in re.finditer(r"RepoAccountRefusal\((\d{3}), \"([a-z_]+)\"", acc):
        raised.setdefault(m.group(2), set()).add(m.group(1))
    for code, status in rows:
        want = set(status.split(" or "))
        assert code in raised, f"{code} is not a code the rail raises"
        assert want <= raised[code], f"{code} is documented at {sorted(want)} but raised at {sorted(raised[code])}"
        assert raised[code] <= want, f"{code} is raised at {sorted(raised[code])}, the chapter says {sorted(want)}"


def test_every_mcp_tool_the_chapter_names_is_in_the_servers_dispatch():
    t = _text()
    tools = sorted(set(re.findall(r"`(theprotocol_[A-Za-z]+)`", t)))
    assert len(tools) >= 7, tools
    server = (SRC / "mcp" / "server.py").read_text(encoding="utf-8")
    missing = [x for x in tools if f'"{x}"' not in server]
    assert not missing, f"tools the chapter names that the server does not dispatch: {missing}"


def test_every_chapter_it_links_is_a_chapter_of_the_reader():
    t = _text()
    nums = sorted(set(re.findall(r"\]\(/docs/(\d+)\)", t)))
    assert len(nums) >= 6, nums
    reader = READER.read_text(encoding="utf-8")
    for n in nums:
        assert re.search(r"\{ id: '%s'," % n, reader), f"/docs/{n} is no chapter of the reader"


def test_the_invariants_are_said_to_bind_nothing_in_their_own_sentence():
    # 90-DT: the invariants are built and watched (services/opa_invariants.py) where OPA runs, and bind nothing yet
    t = _flat(_text())
    assert re.search(r"Rego invariants are built and watched, not yet binding: where the registry runs OPA \(`OPA_ENABLED`", t), \
        "the policy invariants are watched, not binding, and only where OPA runs: say so in the same sentence"
    assert not re.search(r"Rego invariants[^.]*are planned", t)
