"""V0682 82-S4 (F24 of the 12-04 plan): an operator's TEG runs as production, and its database gives it what production asks.

The TEG reads ENVIRONMENT unset as production (AgentVault agentvault_teg_layer_mvp core/environment.py). A production TEG
stops at boot when its database sets no 15 s statement timeout (main.py's engine-invariant check), and the operator
bundle's TEG database set none (its four production operators' TEGs log the check failing at every boot). The bundle's
TEG database now sets -c statement_timeout=15000, and its TEG states no environment but production.
RED on stack 29159f60: the bundle's teg-db has no command at all. Controls: the rule reads the teg-db block only (the
registry's database is not the TEG's), and a stated development is refused.
"""
import re
from pathlib import Path

COMPOSE = Path(__file__).resolve().parents[1] / "nginx-templates" / "docker-compose.operator.yml"
TIMEOUT = re.compile(r"(?:^|\s)-c\s+statement_timeout=15000(?:\s|$)")


def _block(text, svc):
    m = re.search(rf"^  {re.escape(svc)}:\s*$", text, re.M)
    assert m, f"no {svc} service in the operator compose"
    nxt = re.compile(r"^  [a-z0-9_-]+:\s*$|^[a-z]", re.M).search(text, m.end())
    return text[m.start():nxt.start() if nxt else len(text)]


def _teg_db_sets_the_timeout(text):
    cmd = re.search(r"^    command:[ \t]*(.*?)\s*$", _block(text, "teg-db"), re.M)
    return bool(cmd and TIMEOUT.search(cmd.group(1)))


def _teg_states(text):
    m = re.search(r"^      ENVIRONMENT:[ \t]*(.*?)\s*$", _block(text, "teg-layer"), re.M)
    return None if m is None else m.group(1).strip().strip("'\"")


def test_the_operator_teg_database_sets_the_15s_statement_timeout():
    assert _teg_db_sets_the_timeout(COMPOSE.read_text(encoding="utf-8"))


def test_the_operator_teg_states_no_environment_but_production():
    assert _teg_states(COMPOSE.read_text(encoding="utf-8")) in (None, "", "production")


def test_control_the_timeout_on_another_database_does_not_count():
    text = COMPOSE.read_text(encoding="utf-8")
    block = _block(text, "teg-db")
    stripped = text.replace(block, re.sub(r"(?m)^    command:.*\n", "", block))
    assert not _teg_db_sets_the_timeout(stripped)
    db = _block(stripped, "db")
    moved = stripped.replace(db, db.replace("    image:", "    command: postgres -c statement_timeout=15000\n    image:", 1))
    assert "statement_timeout=15000" in _block(moved, "db") and not _teg_db_sets_the_timeout(moved)


def test_control_a_stated_development_is_seen():
    text = COMPOSE.read_text(encoding="utf-8")
    block = _block(text, "teg-layer")
    assert "    environment:\n" in block
    stated = text.replace(block, block.replace("    environment:\n", "    environment:\n      ENVIRONMENT: development\n", 1))
    assert _teg_states(stated) == "development"
