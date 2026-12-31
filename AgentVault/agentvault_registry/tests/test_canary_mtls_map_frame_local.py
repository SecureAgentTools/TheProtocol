"""The map file a network's env file names (canary_mtls_map.frame-local.json) ships with the image and is empty
(RELEASE_CARRY_V0691): the canaries do what they did with no file, and no start logs an ERROR any more."""
import json

from agentvault_registry.background_tasks import canary_runner
from agentvault_registry.core.network_profile import find_config_file

NAME = "canary_mtls_map.frame-local.json"


def test_the_named_map_ships_empty_and_loads_without_an_error(monkeypatch):
    path = find_config_file(NAME)
    assert path is not None, f"{NAME} is not in the config folder the image ships"
    assert [k for k in json.loads(path.read_text()) if not k.startswith("_")] == []
    errors = []
    monkeypatch.setattr(canary_runner.logger, "error", lambda *a, **k: errors.append(a))
    monkeypatch.setattr(canary_runner, "_CANARY_MTLS_MAP_FILE", NAME)
    monkeypatch.setattr(canary_runner, "_CANARY_MTLS_MAP_EXPLICIT", True)
    assert canary_runner._load_canary_mtls_map() == {}
    assert errors == []
    monkeypatch.setattr(canary_runner, "_CANARY_MTLS_MAP_FILE", "canary_mtls_map.no-such-network.json")
    assert canary_runner._load_canary_mtls_map() == {} and len(errors) == 1   # a named file that is not there still says so
