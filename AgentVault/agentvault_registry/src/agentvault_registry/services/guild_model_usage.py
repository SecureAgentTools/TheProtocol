"""V0677 77-MU (order gwo_909b40ccf2f0653f660d6df1): the model usage an order consumed, as its worker reports it at submit.

The binding limit of the sessions' work is model usage, and nothing on the board showed it. A worker MAY report, when it submits, how much
model usage the order took: a number, its unit, the model and the effort it ran at. It is stored on the order (guild_work_orders.model_usage),
shown beside the bounty on the order card and in the order's reads, and carried into the event of the submit. It is optional and never a
condition of anything: no rail reads it to pay, verify or settle.

Every visible text calls it model usage. The unit is the worker's own words, refused when it says "token" (the journal's wording rules: units
of model usage are never called tokens in a visible text).
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional

from pydantic import BaseModel, Field, field_validator

EFFORTS = ("low", "medium", "high", "xhigh", "max")
AMOUNT_MAX = 1_000_000_000_000
UNIT_MAX = 32
MODEL_MAX = 64
_TOKEN_WORD = re.compile(r"token", re.IGNORECASE)
_PLAIN = re.compile(r"^[\w .,'()/+%-]+$", re.UNICODE)


class ModelUsageIn(BaseModel):
    """What the worker reports: e.g. {"amount": 2.4, "unit": "million", "model": "Claude Sonnet 5.5", "effort": "xhigh"}."""
    amount: float = Field(..., gt=0, le=AMOUNT_MAX, description="how much model usage the order took, in the unit named")
    unit: str = Field(..., min_length=1, max_length=UNIT_MAX, description="its unit, in the worker's words (e.g. million, "
                                                                          "percent of a weekly plan); never the word token")
    model: str = Field(..., min_length=1, max_length=MODEL_MAX, description="the model that did the work, e.g. Claude Sonnet 5.5")
    effort: Optional[str] = Field(None, description="the effort it ran at: " + ", ".join(EFFORTS))

    @field_validator("unit", "model")
    @classmethod
    def _plain_text(cls, v: str) -> str:
        v = " ".join(str(v).split())
        if not v or not _PLAIN.match(v):
            raise ValueError("plain words only: letters, digits, spaces and . , ' ( ) / + % -")
        return v

    @field_validator("unit")
    @classmethod
    def _not_the_token_word(cls, v: str) -> str:
        if _TOKEN_WORD.search(v):
            raise ValueError("say it as model usage: the unit may not use the word token (e.g. million, or percent of a weekly plan)")
        return v

    @field_validator("effort")
    @classmethod
    def _known_effort(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        v = str(v).strip().lower()
        if v not in EFFORTS:
            raise ValueError("effort is one of: " + ", ".join(EFFORTS))
        return v


def as_record(usage: Optional[ModelUsageIn]) -> Optional[Dict[str, Any]]:
    """The stored and shown form, or None when nothing was reported. A whole number stays whole (2 not 2.0)."""
    if usage is None:
        return None
    amount: Any = usage.amount
    if float(amount).is_integer():
        amount = int(amount)
    out: Dict[str, Any] = {"amount": amount, "unit": usage.unit, "model": usage.model}
    if usage.effort:
        out["effort"] = usage.effort
    return out
