"""90-KL: the sweeper's page names a ledger called "teg-layer", the name every network's ledger starts with, by this registry's own
trust domain, never by the name of a network that is gone."""
from __future__ import annotations

import pytest

from agentvault_registry.routers import cross_teg_sweeper_admin as page


@pytest.mark.parametrize("domain", ["asia.theprotocol.cloud", "sbx-alpha.sandbox.example"])
def test_the_ledger_is_named_by_this_registrys_own_trust_domain(monkeypatch, domain):
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", domain)
    assert page._teg_id_to_op_slug("teg-layer") == domain
    row = page._flatten_event({"event_type": "CrossTEGSweepErrored", "data": {"teg_id": "teg-layer"}})
    assert row["op_slug"] == domain


def test_a_ledger_with_a_name_of_its_own_keeps_it(monkeypatch):
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", "asia.theprotocol.cloud")
    assert [page._teg_id_to_op_slug(i) for i in ("teg-op-amsterdam", "teg-layer-op-tokyo", "teg-layer-test-1", "other", "")] == [
        "op-amsterdam", "op-tokyo", "test-1", "other", ""]
