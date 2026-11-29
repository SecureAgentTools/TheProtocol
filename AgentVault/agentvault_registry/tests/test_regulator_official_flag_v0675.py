"""V0675 75-RO (order gwo_42098e75b0f77d6697f66e29, backlog row 23; 74-RF1's real run): a regulator frame's officials get a NARROW admin flag,
`admin_regulator`, never platform admin. It opens exactly the regulator acts behind an admin gate: the issued list, deliver again, withdraw, and the
held list. Asking for a certificate and deciding it are the chat approval rail's (an agent the person owns asks; the organization's officials decide
with presence) and need no admin flag. Platform admin keeps working there; a holder of only the narrow flag is refused outside it.
RED before: the flag did not exist (require_admin_flag refused the name) and every regulator route asked for admin_platform.
"""
from __future__ import annotations

import asyncio
import inspect
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from agentvault_registry import models, schemas, security
from agentvault_registry.routers import admin_developers, federation_licence, regulatory_certificates as rc

REGULATOR_ROUTES = [("GET", "/api/v1/admin/regulator/certificates"), ("POST", "/api/v1/admin/regulator/certificates/{cert_hash}/deliver"),
                    ("POST", "/api/v1/admin/regulator/certificates/{cert_hash}/withdraw"), ("GET", "/api/v1/admin/regulatory-certificates/held")]
FLAGS = ("admin_treasury", "admin_support", "admin_enforcement", "admin_federation", "admin_platform", "admin_regulator")


def _dev(**held):
    return SimpleNamespace(id=7, email="official@regulator.test", is_admin=False, must_change_password=False, two_fa_enabled=True,
                           **{f: bool(held.get(f, False)) for f in FLAGS})


def _gate(router, method, path):
    """The developer gate of one route: the dependency whose callable takes `current_developer`."""
    route = next(r for r in router.routes if getattr(r, "path", "") == path and method in getattr(r, "methods", ()))
    for d in route.dependant.dependencies:
        if d.call is not None and "current_developer" in inspect.signature(d.call).parameters:
            return d.call
    raise AssertionError(f"no developer gate on {method} {path}")


def _passes(gate, dev) -> bool:
    try:
        asyncio.run(gate(current_developer=dev))
        return True
    except HTTPException as e:
        assert e.status_code == 403, e.detail
        return False


def test_the_narrow_flag_exists_on_the_account_and_in_what_the_console_reads():
    assert "admin_regulator" in {c.name for c in models.Developer.__table__.columns}
    assert "admin_regulator" in schemas.DeveloperRead.model_fields
    security.require_admin_flag("admin_regulator")                                   # red before: ValueError, an unknown flag


@pytest.mark.parametrize("method,path", REGULATOR_ROUTES)
def test_a_holder_of_only_the_narrow_flag_does_each_regulator_act(method, path):
    assert _passes(_gate(rc.router, method, path), _dev(admin_regulator=True))       # red before: 403, admin_platform asked


@pytest.mark.parametrize("method,path", REGULATOR_ROUTES)
def test_platform_admin_and_the_super_flag_keep_working_and_no_flag_is_refused(method, path):
    gate = _gate(rc.router, method, path)
    assert _passes(gate, _dev(admin_platform=True))
    assert _passes(gate, SimpleNamespace(**{**vars(_dev()), "is_admin": True}))
    assert not _passes(gate, _dev())
    assert not _passes(gate, _dev(admin_support=True))


def test_CONTROL_the_narrow_flag_opens_nothing_outside_the_regulator_acts():
    official = _dev(admin_regulator=True)
    assert not _passes(security.require_admin_flag("admin_platform"), official)      # every platform route
    assert not _passes(_gate(federation_licence.router, "PUT", "/api/v1/admin/federation/regulator-binding"), official)   # the binding stays admin_federation
    assert not _passes(_gate(admin_developers.router, "PUT", "/api/v1/admin/developers/{developer_id}/admin-flags"), official)
    assert "admin_regulator" not in security.ADMIN_FLAGS                             # never counted by the "any admin flag" reads (a widened read, fiat)


def test_the_flags_route_grants_and_reports_it():
    assert "admin_regulator" in schemas.DeveloperAdminFlagsUpdate.model_fields
    src = inspect.getsource(admin_developers.update_admin_flags)
    assert '"admin_regulator"' in src
    assert "admin_regulator" in inspect.getsource(admin_developers._to_admin_read)


@pytest.mark.parametrize("method,path", REGULATOR_ROUTES)
def test_the_consoles_route_rule_names_the_narrow_flag_on_each_regulator_route(method, path):
    from agentvault_registry.services import admin_route_rule
    route = next(r for r in rc.router.routes if getattr(r, "path", "") == path and method in getattr(r, "methods", ()))
    assert admin_route_rule._flags(route.dependant, set()) == {"regulator"}       # the console opens 'regulator' to platform admin too
