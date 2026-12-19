"""V0686 86-PJ: the state a test leaves in `core/mtls_auth` is the test's own, and ends with it.

`core/mtls_auth` keeps process-wide state: the binding (armed, the holds read, the last try), the partner trust domains, the
peer trust copy and its clock. Several tests arm or fill it, and one of them (tests/test_partner_binding_holds_v0685_db.py)
left a worker armed holding two trust domains, which refused every good certificate of the tests that ran next in that worker:
tests/test_cert_chain_verification.py and tests/test_registry_proxy_trust.py failed in the whole run of 2026-12-15 and passed
alone, and the same order can produce it again whenever another test does what that one did.

So every test is run between a snapshot and a restore of that module's data names (numbers, strings, sets, tuples; the
containers in place, since callers hold them). The restore runs after the test's own fixtures have been undone, so it
also covers a monkeypatch that was taken AFTER the value changed (it would put back the changed value). A module this
process had not imported when the test began is not imported here (a test may set the environment before its first
import): its binding names are put back to the values the module is born with when the test ended.
"""
from __future__ import annotations

import sys

import pytest

_MODULE = "agentvault_registry.core.mtls_auth"
_PLAIN = (bool, int, float, str, bytes, type(None), frozenset, tuple)
# what the module holds when it has just been imported, for a module this process first imported inside a test
_BORN = {"_BINDING_HOLDS": frozenset, "_BINDING_READ_STARTED": lambda: 0.0, "_BINDING_LAST_TRY": lambda: 0.0,
         "_BINDING_LAST_ERROR": lambda: "", "_BINDING_ARMED": lambda: False, "_BINDING_WARNED": dict,
         "_PARTNER_BINDING_DOMAINS": frozenset, "_PARTNER_TRUST_DOMAINS": frozenset}


def _snapshot(mod):
    plain, held = {}, {}
    for name, value in list(vars(mod).items()):
        if name.startswith("__"):
            continue
        if isinstance(value, _PLAIN):
            plain[name] = value
        elif isinstance(value, (dict, list, set)):
            held[name] = (value, type(value)(value))
    return plain, held


def _restore(mod, snapshot):
    plain, held = snapshot
    for name, value in plain.items():
        if getattr(mod, name, value) is not value:
            setattr(mod, name, value)
    for name, (obj, copy) in held.items():
        if getattr(mod, name, None) is not obj:
            setattr(mod, name, obj)
        if isinstance(obj, dict):
            obj.clear()
            obj.update(copy)
        elif isinstance(obj, list):
            obj[:] = copy
        else:
            obj.clear()
            obj.update(copy)


@pytest.fixture(autouse=True)
def _mtls_auth_state_ends_with_the_test():
    mod = sys.modules.get(_MODULE)
    before = _snapshot(mod) if mod is not None else None
    yield
    mod = sys.modules.get(_MODULE)
    if mod is None:
        return
    if before is not None:
        _restore(mod, before)
        return
    for name, born in _BORN.items():
        if hasattr(mod, name):
            setattr(mod, name, born())
