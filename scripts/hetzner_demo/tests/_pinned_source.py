"""82-CA: the registry's source as this stack tree pins it, for the tests that read it.

These tests read <stack>/AgentVault's WORKING TREE, which on the host stood at V0509 from 2026-10-01 while the stack pinned
later cuts: they checked V0509's code. A stack worktree or a clone without the pin's objects skips them, as before.
"""
import importlib.util
import pathlib

import pytest

REPO = pathlib.Path(__file__).resolve().parents[3]
_spec = importlib.util.spec_from_file_location("pinned_agentvault_tests", REPO / "scripts" / "hetzner_demo" / "pinned_agentvault.py")
pa = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pa)


def registry_source(rel: str, module_level: bool = False) -> str:
    """agentvault_registry/<rel> at the stack's pin."""
    try:
        return pa.read_file(REPO, f"{pa.PKG_REL}/{rel}")
    except pa.PinError:
        pytest.skip("the registry source is not beside this tree", allow_module_level=module_level)
