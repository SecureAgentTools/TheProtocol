"""V0681 80-PP (order gwo_a17a1c0a7d5adbbdfffb95b0): a name that comes with no trust domain (a cross-frame contract envelope's home, a mirrored
card's origin, a registry a person types) is found by the peer it stands for, never through an inactive row.

Measured 2026-11-30: sbx-alpha logged PassportError "no ACTIVE peer registry 'Sandbox Gallery'" about once a minute
(contract_xframe.verify_envelope -> exchange_passport.fetch_home_jwks). Its row for Gallery is named by the federate step's slug
(sandbox-g, ACTIVE) while the envelope names the home by its card name. On EU the ACTIVE rows for the two regulators are 'rosa' and
'nila' and their card-named twins are INACTIVE: an envelope homed on 'Rosa Regulator' resolved only because _peer_base fell back to the
INACTIVE twin's address. services/peer_identity.peer_for_name_among is the rule (an ACTIVE row of that very name first, as before; else
the one peer whose row's name or signed card's registry name it is; never an inactive row) and peer_for_name its door.
RED before: the rule did not exist, _peer_base found no row for 'Sandbox Gallery' and took the inactive twin for 'Rosa Regulator'.
"""
import ast
import pathlib
from types import SimpleNamespace

import pytest

from agentvault_registry.services import exchange_passport as xp
from agentvault_registry.services import peer_identity as pi

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "agentvault_registry"


def card(name, td, frame=True):
    return {"identity": {"registry_name": name, "trust_domain": td, "public_url": f"https://{td}"},
            "federation": {"is_sovereign_frame": frame}}


def row(i, name, ptype, status, td, c=None, url=None):
    return SimpleNamespace(id=i, name=name, peer_type=ptype, status=status, trust_domain=td, cached_registry_card=c,
                           base_url=url or f"https://{name.lower().replace(' ', '-')}.row{i}.example")


ROSA = "rosa.theprotocol.cloud"
GALLERY = "sandbox-g.theprotocol.cloud"
# EU on 2026-11-30: the regulator's ACTIVE row named by its slug, its card-named twin INACTIVE, and ASIA's row beside its old twin
EU_ROWS = [row(1, "rosa", "frame", "ACTIVE", ROSA, card("Rosa Regulator", ROSA), url="https://rosa.theprotocol.cloud:8443"),
           row(2, "Rosa Regulator", "discovered", "INACTIVE", ROSA, card("Rosa Regulator", ROSA), url="https://rosa-twin.example"),
           row(3, "asia", "frame", "ACTIVE", "asia.theprotocol.cloud", card("ASIA", "asia.theprotocol.cloud")),
           row(4, "ASIA", "frame", "INACTIVE", "asia.theprotocol.cloud", card("ASIA", "asia.theprotocol.cloud")),
           row(5, "amsterdam", "cloud_operator", "ACTIVE", "eu.theprotocol.cloud", card("amsterdam", "eu.theprotocol.cloud", frame=False))]
# sbx-alpha on 2026-11-30: Gallery's row named by its slug; an old frame that is only inactive
ALPHA_ROWS = [row(129, "sandbox-g", "frame", "ACTIVE", GALLERY, card("Sandbox Gallery", GALLERY), url="https://sandbox-g.theprotocol.cloud:8443"),
              row(107, "sandbox-r", "frame", "ACTIVE", "sandbox-r.theprotocol.cloud", card("Sandbox Regulator", "sandbox-r.theprotocol.cloud")),
              row(108, "Sandbox Regulator", "frame", "INACTIVE", "sandbox-r.theprotocol.cloud", card("Sandbox Regulator", "sandbox-r.theprotocol.cloud")),
              row(16, "Northwind Cooperative", "frame", "INACTIVE", "northwind.theprotocol.cloud", card("Northwind Cooperative", "northwind.theprotocol.cloud"))]
# Nila on 2026-11-30: two ACTIVE discovered rows for Rosa, one of them named by the card
NILA_ROWS = [row(1, "rosa", "discovered", "ACTIVE", ROSA, card("Rosa Regulator", ROSA)),
             row(2, "Rosa Regulator", "discovered", "ACTIVE", ROSA, card("Rosa Regulator", ROSA))]


@pytest.mark.parametrize("rows,name,want", [
    (ALPHA_ROWS, "Sandbox Gallery", 129),        # a frame row named by its slug answers to its card name
    (ALPHA_ROWS, "sandbox-gallery", 129),        # in a published spelling (a SPIFFE path segment)
    (ALPHA_ROWS, "Sandbox Regulator", 107),      # the ACTIVE slug row, not the inactive row that carries the very name
    (EU_ROWS, "Rosa Regulator", 1),              # EU: by its trust domain's frame row, never the inactive twin
    (EU_ROWS, "ASIA", 3),                        # the case-insensitive ACTIVE row, as every name lookup gave it before
    (EU_ROWS, "amsterdam", 5),                   # an operator is its own row
    (NILA_ROWS, "Rosa Regulator", 2),            # an ACTIVE row of that very name comes first, as before
])
def test_a_name_finds_the_active_row_of_the_peer_it_stands_for(rows, name, want):
    found = pi.peer_for_name_among(rows, name)
    assert found is not None and found.id == want, (name, getattr(found, "name", None))


@pytest.mark.parametrize("rows,name", [
    (ALPHA_ROWS, "Northwind Cooperative"),       # an inactive row is refused, whatever it is named
    (ALPHA_ROWS, "Nobody"),
    (ALPHA_ROWS, ""),
])
def test_no_answer_for_an_inactive_row_or_an_unknown_name(rows, name):
    assert pi.peer_for_name_among(rows, name) is None


def test_two_peers_answering_one_card_name_are_never_guessed_between():
    other = "lab.example.org"
    rows = ALPHA_ROWS + [row(200, "lab", "frame", "ACTIVE", other, card("Sandbox Gallery", other))]
    assert pi.peer_for_name_among(rows, "Sandbox Gallery") is None


def _fake_db(rows):
    by_id = {r.id: r for r in rows}

    class Db:
        async def get(self, _model, key):
            return by_id.get(key)
    return Db()


async def _base(monkeypatch, rows, name, url_map=None):
    async def _rows(_db):
        return rows
    monkeypatch.setattr(pi, "peer_rows", _rows)
    monkeypatch.delenv("EXCHANGE_PASSPORT_URL_MAP", raising=False)
    if url_map:
        monkeypatch.setenv("EXCHANGE_PASSPORT_URL_MAP", url_map)
    return await xp._peer_base(_fake_db(rows), name)


async def test_the_passport_reaches_gallery_by_its_card_name(monkeypatch):
    assert await _base(monkeypatch, ALPHA_ROWS, "Sandbox Gallery") == "https://sandbox-g.theprotocol.cloud:8443"


async def test_eu_an_envelope_homed_on_rosa_regulator_reaches_the_active_rosa_row_not_the_inactive_twin(monkeypatch):
    """session-lead, work room seq 4262: EU's case, pinned."""
    assert await _base(monkeypatch, EU_ROWS, "Rosa Regulator") == "https://rosa.theprotocol.cloud:8443"


async def test_the_passport_refuses_an_inactive_row(monkeypatch):
    assert await _base(monkeypatch, ALPHA_ROWS, "Northwind Cooperative") is None
    with pytest.raises(xp.PassportError) as e:
        await xp.peer_request(_fake_db(ALPHA_ROWS), "Northwind Cooperative", "GET", "/x")
    assert "no ACTIVE peer registry" in str(e.value)


async def test_the_url_map_still_comes_first(monkeypatch):
    assert await _base(monkeypatch, ALPHA_ROWS, "Sandbox Gallery", '{"Sandbox Gallery": "https://mapped.example:31443/"}') == "https://mapped.example:31443"


# every site that takes a name a peer publishes about itself (or a person types for it) asks the one rule (the hand-in names the others)
SITES = {
    "services/exchange_passport.py": "_peer_base",
    "routers/agent_mtls.py": "_proxy_remote_probe",
    "services/contract_xframe.py": "_resolve_peer_name",
    "services/audit_grants.py": "_remote_grantee",
    "services/smart_transfer.py": "derive_route",
    "services/code_authority.py": "warm_peer_link",
    "routers/registry_card.py": "get_public_registry_card",
    "routers/federation_ballots.py": "_resolve_host",
}


@pytest.mark.parametrize("path,func", sorted(SITES.items()))
def test_each_published_name_site_asks_the_rule(path, func):
    tree = ast.parse((SRC / path).read_text())
    fn = next(n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == func)
    called = {(c.func.attr if isinstance(c.func, ast.Attribute) else getattr(c.func, "id", None)) for c in ast.walk(fn) if isinstance(c, ast.Call)}
    assert "peer_for_name" in called, f"{path}:{func} does not ask peer_identity.peer_for_name"
