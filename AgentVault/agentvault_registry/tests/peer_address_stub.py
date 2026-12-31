"""V0691 90-SM: for a test of what happens AFTER a peer ledger's address is known. The address is found as the code finds
it (the cache, then the topology); that it shows that registry's own name is taken as given here and is tested in
test_ledger_address_90sm_db.py. No administrator's row is read: the harnesses' databases are stand-ins."""


def address_is_shown(monkeypatch, ti) -> None:
    async def _no_row(db, registry_id, trust_domain=""):
        return ""

    async def _domain(db, registry_id, receiver_did=None):
        return "peer.example"

    async def _shown(address, trust_domain, registry_id):
        return ""
    monkeypatch.setattr(ti, "_admin_row_address", _no_row)
    monkeypatch.setattr(ti, "_expected_trust_domain", _domain)
    monkeypatch.setattr(ti, "_why_not_that_registry", _shown)
    ti._forget_shown_names()
