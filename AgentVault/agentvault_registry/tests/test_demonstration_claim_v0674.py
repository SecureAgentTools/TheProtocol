"""V0674 74-DM: the regulator claim's demonstration mark (services/regulator_role.normalize_claim, is_demonstration). Pure: no database, so it
runs in CI too. The claim takes `demonstration` (true, signed by the genesis inside the licence like the rest of the claim); a real claim is
unchanged byte for byte (no key at all); anything but a boolean is refused. The rest of 74-DM is tests/test_demonstration_regulator_v0674_db.py.
"""
from __future__ import annotations

import pytest

from agentvault_registry.services import regulator_role as rr

RAW = {"jurisdictions": ["DE"], "domains": ["financial"], "authority": "A (test)", "binding_domain": "regulator.example.org"}


def test_the_claim_carries_demonstration_only_when_it_is_one():
    assert rr.normalize_claim({**RAW, "demonstration": True})["demonstration"] is True                    # red before: dropped
    real = rr.normalize_claim(RAW)
    assert "demonstration" not in real and rr.normalize_claim({**RAW, "demonstration": False}) == real    # a real claim unchanged
    with pytest.raises(rr.RoleRefusal) as e:
        rr.normalize_claim({**RAW, "demonstration": "yes"})
    assert e.value.status == 422
    assert rr.is_demonstration({"demonstration": True}) and not rr.is_demonstration(real) and not rr.is_demonstration(None)


