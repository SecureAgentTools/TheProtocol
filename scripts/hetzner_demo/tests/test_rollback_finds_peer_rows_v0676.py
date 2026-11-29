"""V0676 76-AR (session-release, 2026-11-25; found by the rehearsal 73-R3b): a rollback finds a frame's peer rows. Its first read took the
admin peers list's "peers" key while the route answers {"items": [...]}, so it saw no rows at all; and a frame stood up again sits beside a
retired row of the same trust domain at another address and a row learned under another name.
    python3 -m pytest scripts/hetzner_demo/tests/test_rollback_finds_peer_rows_v0676.py -q"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import standup_federate as sf  # noqa: E402

ROWS = [
    {"id": 108, "name": "Sandbox Regulator", "status": "INACTIVE", "trust_domain": "sandbox-r.theprotocol.cloud", "base_url": "https://sandbox-r.theprotocol.cloud"},
    {"id": 107, "name": "sandbox-r", "status": "ACTIVE", "trust_domain": None, "base_url": "https://sandbox-r.theprotocol.cloud:8443"},
    {"id": 3, "name": "Sandbox Beta", "status": "ACTIVE", "trust_domain": "sandbox-b.theprotocol.cloud", "base_url": "https://sandbox-b.theprotocol.cloud:8443"},
]


def test_every_shape_of_the_admin_list_reads():
    assert sf.peer_list_rows({"items": ROWS, "pagination": {}}) == ROWS
    assert sf.peer_list_rows({"peers": ROWS}) == ROWS
    assert sf.peer_list_rows(ROWS) == ROWS
    assert sf.peer_list_rows({"detail": "x"}) == [] and sf.peer_list_rows(None) == []


def test_rows_are_found_by_trust_domain_address_and_name_active_first():
    got = sf.rows_naming_frame(ROWS, name="sandbox-r", trust_domain="sandbox-r.theprotocol.cloud", url="https://sandbox-r.theprotocol.cloud")
    assert [r["id"] for r in got] == [107, 108]        # the live row first, the retired one too; Beta not
    by_addr = sf.rows_naming_frame(ROWS, name="", trust_domain="", url="https://sandbox-r.theprotocol.cloud:9999")
    assert {r["id"] for r in by_addr} == {107, 108}     # the host, whatever the port
    assert sf.rows_naming_frame(ROWS, name="Sandbox Regulator", trust_domain="", url="") == [ROWS[0]]
    assert sf.rows_naming_frame(ROWS, name="nobody", trust_domain="nobody.example", url="https://nobody.example") == []
    both = sf.rows_naming_frame(ROWS, name=("Sandbox Regulator", "sandbox-r"), trust_domain="", url="")
    assert [r["id"] for r in both] == [107, 108]       # several names: every row learned under any of them
