"""V0688 88-LN: the route hop's gate, opened for a test of another rule.

POST /fx/route-hop is paid only against the credit this frame's own ledger holds of the route, and takes a claim once per route
(routers/teg_integration.py: _fx_hop_ingress_credit, _fx_hop_replay, _fx_hop_claim, _fx_hop_settle). A test of the engine's other rules (a
quarantined presenter, a partner frame, a preflight) calls the hop on a stand-in database with no ledger behind it: it opens the gate here, as
the registry's own ledger would have, and says whose credit it was. The gate itself is tested in test_arrival_gates_v0688_db.py.
"""


def open_gate(monkeypatch, ti, sender: str, teg_id: str = "") -> None:
    async def credit(db, route_id, amount):
        return {"sender": sender, "source_teg_id": teg_id, "credited": str(amount)}

    async def none(*a, **k):
        return None

    monkeypatch.setattr(ti, "_fx_hop_ingress_credit", credit)
    monkeypatch.setattr(ti, "_fx_hop_replay", none)
    monkeypatch.setattr(ti, "_fx_hop_claim", none)
    monkeypatch.setattr(ti, "_fx_hop_settle", none)
