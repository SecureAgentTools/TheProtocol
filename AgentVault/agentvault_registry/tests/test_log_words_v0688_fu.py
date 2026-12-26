"""V0688 87-FU points 4, 11 and 19: what a person or a log reader is told, and what is left out of it."""
from __future__ import annotations

import ast
import inspect

from agentvault_registry.routers import account_deletion as ad
from agentvault_registry.routers import agent_mtls
from agentvault_registry.services import smart_transfer as st


# ---- 4: a refusal names no network that is gone ---------------------------------------------------------------------------------------

def test_the_refusal_of_a_payment_in_another_currency_says_what_is_missing_and_names_no_frame():
    said = st.fx_booth_off_detail("registry-lisbon", "AVT", "BVT")
    assert "AVT" in said and "BVT" in said and "registry-lisbon" in said and "currency booth" in said
    assert "Frame-" not in said and "middle-east" not in said and "west" not in said
    assert st.fx_booth_off_detail(None, "AVT", "BVT").startswith("this frame cannot pay")


def test_both_places_that_refuse_use_the_one_sentence_and_neither_keeps_the_old_one():
    for mod in (st, agent_mtls):
        src = inspect.getsource(mod)
        assert "routes run only between" not in src, mod.__name__
    assert "fx_booth_off_detail(local_rid, local_ccy, target_ccy)" in inspect.getsource(st.derive_route)
    assert "fx_booth_off_detail(local_rid, local_ccy, target_ccy)" in inspect.getsource(agent_mtls)


# ---- 19: the report of a deleted account holds ids and counts -------------------------------------------------------------------------

def test_the_deletions_report_carries_no_address():
    tree = ast.parse(inspect.getsource(ad.anonymize_developer))
    dicts = [n for n in ast.walk(tree) if isinstance(n, ast.AnnAssign) and getattr(n.target, "id", "") == "report"]
    assert dicts, "the report literal is in anonymize_developer"
    keys = [k.value for k in dicts[0].value.keys if isinstance(k, ast.Constant)]
    assert "developer_id" in keys and "deletion_id" in keys and "teg_drain_owed" in keys
    assert not [k for k in keys if "email" in k or "address" in k or "name" in k], keys
