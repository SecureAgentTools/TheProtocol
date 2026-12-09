"""Accountable specialised compute (V0683 83-PH, M4): the agreed test numeric-tolerance/v1.0.

    from theprotocol.compute import tolerance

``tolerance`` is byte for byte the registry's services/numeric_tolerance.py (both pin its SHA-256): the check a registry
runs when the poster shows a tolerance test's opening is the check a buyer runs here. Every comparison runs on integers:
numbers are decimal strings at a stated scale and epsilon is a rational, so two checkers agree exactly.

A poster commits to the opening before the run (``tolerance.digest_of(opening)`` is the agreement's ``opening_digest``),
and checks a delivery with ``tolerance.outcome(params, opening, delivery)``. ``theprotocol.registry.acceptance`` checks a
registry's tolerance verdict offline, and recomputes it when it is given the opening.
"""
from __future__ import annotations

from . import tolerance  # noqa: F401
from .tolerance import (  # noqa: F401
    METRICS, TEMPLATE, ToleranceError, canonical, digest_of, opening_problems, outcome, params_problems, rung_of,
)

__all__ = ["tolerance", "METRICS", "TEMPLATE", "ToleranceError", "canonical", "digest_of", "opening_problems", "outcome",
           "params_problems", "rung_of"]
