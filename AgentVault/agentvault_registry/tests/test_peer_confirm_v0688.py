"""V0688 87-CR: what the confirmation of a crawl-written peer row says outside the route: the MCP tool's schema and the three docs chapters.

No database: the route and the row's change are tests/test_peer_confirm_v0688_db.py.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

import agentvault_registry
from agentvault_registry import schemas
from agentvault_registry.mcp import tools_developer

PKG = Path(agentvault_registry.__file__).resolve().parent
DOCS = PKG / "static" / "new_registry_frontend" / "src" / "assets" / "docs"


def _tool(name):
    return next(t for t in tools_developer.DEVELOPER_TOOL_SCHEMAS if t["name"] == name)


def test_the_update_tool_names_the_fields_of_an_update_and_confirm_as_a_boolean():
    updates = _tool("theprotocol_updateFederationPeer")["inputSchema"]["properties"]["updates"]
    assert updates["type"] == "object"
    assert set(updates["properties"]) == {"description", "admin_contact_email", "discovery_auth_info", "confirm"}
    assert updates["properties"]["confirm"]["type"] == "boolean" and updates["properties"]["confirm"]["description"]


def test_the_tools_updates_are_the_routes_fields():
    updates = _tool("theprotocol_updateFederationPeer")["inputSchema"]["properties"]["updates"]["properties"]
    assert set(updates) == set(schemas.PeerRegistryUpdate.model_fields)


def test_confirm_is_optional_and_unset_by_default():
    assert schemas.PeerRegistryUpdate().confirm is None
    assert "confirm" not in schemas.PeerRegistryUpdate(description="x").model_dump(exclude_unset=True)
    assert schemas.PeerRegistryUpdate(confirm=True).model_dump(exclude_unset=True) == {"confirm": True}


def test_the_three_chapters_that_describe_a_peer_row_a_crawl_wrote_say_how_to_confirm_it():
    for page in ("operator/03_federation.md", "oracle/05_federation.md", "operator/15_frame_federation.md"):
        text = (DOCS / page).read_text(encoding="utf-8")
        assert '{"confirm": true}' in text and "/api/v1/federation/peers/" in text, page
        assert "—" not in text.split("confirm")[1][:400], page


# ---- V0688 87-CR review: only a crawl writes a crawl contact -----------------------------------------------------------------------------------

CRAWL_FORMS = ["bfs-discovered@theprotocol.cloud", "BFS-Discovered@TheProtocol.Cloud", " bfs-discovered@theprotocol.cloud ", "admin@local", "Admin@Local",
               "  ADMIN@LOCAL"]
AUTH = {"type": "api_key", "api_key_header_name": "X-Key"}
LANES = {"trust_domain": "peer.example.org", "bundle_endpoint_url": "https://peer.example.org:8443", "federation_endpoint_url": "https://peer.example.org:8443"}


@pytest.mark.parametrize("contact", ["bfs-discovered@theprotocol.cloud", "BFS-Discovered@TheProtocol.Cloud"])
def test_a_developers_request_for_a_peer_row_cannot_name_a_crawl_contact(contact):
    """EmailStr takes the first (a real address); the second is `admin@local`, which EmailStr refuses on its own."""
    with pytest.raises(ValidationError) as e:
        schemas.PeerRegistryCreate(name="peer-one", base_url="https://peer.example.org", admin_contact_email=contact, discovery_auth_info=AUTH)
    assert "discovery" in str(e.value)
    ok = schemas.PeerRegistryCreate(name="peer-one", base_url="https://peer.example.org", admin_contact_email="ops@example.org", discovery_auth_info=AUTH)
    assert ok.admin_contact_email == "ops@example.org"


def test_an_update_cannot_set_a_crawl_contact_and_may_still_set_another_or_none():
    with pytest.raises(ValidationError):
        schemas.PeerRegistryUpdate(admin_contact_email="bfs-discovered@theprotocol.cloud")
    with pytest.raises(ValidationError):
        schemas.PeerRegistryUpdate(admin_contact_email="admin@local")
    assert schemas.PeerRegistryUpdate(admin_contact_email="ops@example.org").admin_contact_email == "ops@example.org"
    assert schemas.PeerRegistryUpdate(description="x").admin_contact_email is None
    assert schemas.PeerRegistryUpdate(confirm=True).model_fields_set == {"confirm"}


@pytest.mark.parametrize("contact", CRAWL_FORMS)
def test_a_joining_registrys_admission_request_cannot_name_a_crawl_contact(contact):
    from agentvault_registry.routers.federation_admission import AdmissionRequest
    with pytest.raises(ValidationError):
        AdmissionRequest(registry_name="Peer", registry_operator_did="did:theprotocol:x", registry_public_url="https://peer.example.org",
                         admin_contact_email=contact, policy_json={})
    assert AdmissionRequest(registry_name="Peer", registry_operator_did="did:theprotocol:x", registry_public_url="https://peer.example.org",
                            admin_contact_email="ops@example.org", policy_json={}).admin_contact_email == "ops@example.org"


@pytest.mark.parametrize("contact", CRAWL_FORMS)
def test_neither_invitation_payload_can_carry_a_crawl_contact(contact):
    """The inviting registry's contact becomes the contact of the peer row an approval makes."""
    with pytest.raises(ValidationError):
        schemas.FrameInvitationCreate(name="peer", contact_email=contact, initiator_nonce="a" * 32, **LANES)
    with pytest.raises(ValidationError):
        schemas.FrameInvitationOutboundCreate(target_registry_url="https://peer.example.org", contact_email=contact)
    assert schemas.FrameInvitationCreate(name="peer", contact_email="ops@example.org", initiator_nonce="a" * 32, **LANES).contact_email == "ops@example.org"
    assert schemas.FrameInvitationOutboundCreate(target_registry_url="https://peer.example.org", contact_email="ops@example.org").contact_email == "ops@example.org"


@pytest.mark.parametrize("stored, made", [
    ("ops@example.org", "ops@example.org"), ("  ops@example.org ", "ops@example.org"),
    ("bfs-discovered@theprotocol.cloud", "admin@unknown.invalid"), ("Admin@Local", "admin@unknown.invalid"),     # an invitation stored before the rule
    ("", "admin@unknown.invalid"), (None, "admin@unknown.invalid")])
def test_a_row_made_from_a_stored_invitation_takes_its_contact_unless_it_is_a_crawls(stored, made):
    from agentvault_registry.core import peer_credentials
    assert peer_credentials.contact_of_request(stored) == made
    assert not peer_credentials.crawl_written({"admin_contact_email": made})


@pytest.mark.parametrize("contact", CRAWL_FORMS)
def test_the_two_addresses_are_the_ones_the_crawls_write(contact):
    """The list the rule reads is the list `crawl_written` reads, and each address is what a crawl writes (main.py's walk, federation_sync's fan-out)."""
    from agentvault_registry.core import peer_credentials
    assert peer_credentials.is_crawl_contact(contact) and peer_credentials.crawl_written({"admin_contact_email": contact})
    with pytest.raises(ValueError):
        peer_credentials.refuse_crawl_contact(contact)
    assert peer_credentials.refuse_crawl_contact("ops@example.org") == "ops@example.org"
    src = (PKG / "main.py").read_text(encoding="utf-8") + (PKG / "background_tasks" / "federation_sync.py").read_text(encoding="utf-8")
    assert all(a in src for a in peer_credentials.CRAWL_CONTACTS)


def test_every_writer_of_a_peer_rows_contact_is_either_a_crawl_or_cannot_name_a_crawl_contact():
    """Who can put a crawl contact on a peer row: the scan finds every place the package builds a PeerRegistry with a contact or assigns one, and each
    must be one of: a crawl (the two sites that write the crawl addresses, as literals), a value that went through `contact_of_request`, a field of a payload
    whose validator refuses a crawl contact (PeerRegistryCreate, AdmissionRequest), or a literal that is not a crawl's. A new writer fails here until it is one."""
    import ast
    from agentvault_registry.core import peer_credentials
    ok_calls = {"contact_of_request", "_contact_of_request"}
    validated = {"peer_data.admin_contact_email", "request.admin_contact_email"}      # schemas.PeerRegistryCreate, routers/federation_admission.AdmissionRequest
    crawls = {"main.py": "bfs-discovered@theprotocol.cloud", "background_tasks/federation_sync.py": "admin@local"}
    found = []
    for path in sorted(PKG.rglob("*.py")):
        rel = path.relative_to(PKG).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            value = None
            if isinstance(node, ast.Call):
                for kw in node.keywords:
                    if kw.arg == "admin_contact_email":       # any call: the walk builds its rows through an alias (`_PR`)
                        value = kw.value
            elif isinstance(node, ast.Assign):
                if any(isinstance(t, ast.Attribute) and t.attr == "admin_contact_email" for t in node.targets):
                    value = node.value
            if value is None:
                continue
            found.append(rel)
            if isinstance(value, ast.Constant):
                assert rel in crawls and value.value == crawls[rel] or not peer_credentials.is_crawl_contact(value.value), (rel, value.lineno)
            elif isinstance(value, ast.Call):
                assert (ast.unparse(value.func).split(".")[-1]) in ok_calls, f"{rel}:{value.lineno}: a peer row's contact from {ast.unparse(value)}"
            else:
                assert ast.unparse(value) in validated, f"{rel}:{value.lineno}: a peer row's contact from {ast.unparse(value)} can name a crawl contact"
    assert len(found) >= 10 and {"main.py", "background_tasks/federation_sync.py", "routers/frame_invitations.py", "routers/cloud_operators.py",
                                "routers/operator_self_service.py", "crud/crud_peer_registry.py", "routers/federation_admission.py"} <= set(found)


def test_the_two_crawl_sites_write_the_two_contacts_the_rule_names():
    assert (PKG / "main.py").read_text(encoding="utf-8").count("admin_contact_email='bfs-discovered@theprotocol.cloud'") == 1
    assert (PKG / "background_tasks" / "federation_sync.py").read_text(encoding="utf-8").count('admin_contact_email="admin@local"') == 1
