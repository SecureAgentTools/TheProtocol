"""91-QR: a registry that does not answer is waited for. This module says what silence is, how long one waits between two tries, and
keeps since when each registry has been silent. The lines of a room (services/chat_federation), the returns of an exchange route
(background_tasks/fx_router_keeper) and the payments on their way through another network (routers/teg_integration) ask it.

Since when a registry is silent stands in the shared store, by the address its lines go to: every worker reads it. A store that is
away says nothing: nobody then counts as silent for long, and each try is judged by its own answer."""
from __future__ import annotations

import logging
import os
import re
import time
from datetime import datetime, timezone
from typing import Dict, Optional

logger = logging.getLogger(__name__)

# No answer at all is silence too. Every other status is an answer, a refusal included.
SILENT_STATUSES = frozenset((408, 425, 429, 502, 503, 504))
NO_ANSWER = "no answer: "          # how a try that got no HTTP answer is written down (services/chat_federation._post_envelope)
# our ledger's words for a two-phase send whose far ledger did not answer (agentvault_teg_layer_mvp, cross_teg/coordinator)
LEDGER_NO_ANSWER = "no answer from the target ledger"
DEFAULT_DAYS = 14.0
LONG_SILENT_S = 6 * 3600           # from here a registry's waiting lines ring their own alarm no more
MAX_GAP_S = 3600.0
SINCE_KEY = "federation:silent_since"      # a hash: address -> when its first try without an answer was made
WOKE_KEY = "federation:woke:"              # + address: when it last answered after a silence
WOKE_TTL_S = 24 * 3600


def is_silence(status: Optional[int]) -> bool:
    """`status` is the HTTP status of the answer; None where there was none: no connection, no certificate, a timeout, or a call this
    registry would not make because what it must check the other side with is too old."""
    return status is None or status in SILENT_STATUSES


def silent_detail(detail: object) -> bool:
    """A delivery's failure as it is written down ("HTTP <status>: ...", or NO_ANSWER and the error): was it silence?"""
    text = str(detail or "")
    if text.startswith(NO_ANSWER):
        return True
    m = re.match(r"^HTTP (\d{3})\b", text)
    return bool(m) and int(m.group(1)) in SILENT_STATUSES


def days() -> float:
    """How long a silent registry is waited for (CHAT_FEDERATION_SILENCE_DAYS)."""
    try:
        v = float(os.getenv("CHAT_FEDERATION_SILENCE_DAYS", "") or DEFAULT_DAYS)
    except ValueError:
        return DEFAULT_DAYS
    return v if v > 0 else DEFAULT_DAYS


def gap_s(age_s: float) -> float:
    """The wait until the next try: half of the age of what waits, at least a second, at most an hour."""
    return min(MAX_GAP_S, max(1.0, age_s / 2))


async def _store():
    from ..background_tasks.leader import get_redis
    return await get_redis()


async def heard_nothing(base: str) -> None:
    """A try to `base` got no answer: since now, if it was not silent already."""
    try:
        r = await _store()
        if r is not None:
            await r.hsetnx(SINCE_KEY, base, datetime.now(timezone.utc).isoformat())
    except Exception as e:  # noqa: BLE001
        logger.debug("[91-QR] the silence of %s could not be noted: %s", base, type(e).__name__)


async def heard(base: str) -> bool:
    """`base` answered, or called here with a checked certificate. True when it had been silent: what waits for it is due now."""
    try:
        r = await _store()
        if r is None or not await r.hdel(SINCE_KEY, base):
            return False
        await r.set(WOKE_KEY + base, str(time.time()), ex=WOKE_TTL_S)
        return True
    except Exception as e:  # noqa: BLE001
        logger.debug("[91-QR] the answer of %s could not be noted: %s", base, type(e).__name__)
        return False


async def woke_at(base: str) -> float:
    """When `base` last answered after a silence (unix seconds), 0 when it has not within a day."""
    try:
        r = await _store()
        v = await r.get(WOKE_KEY + base) if r is not None else None
        return float(v) if v else 0.0
    except Exception:  # noqa: BLE001
        return 0.0


async def silent_since() -> Dict[str, datetime]:
    """address -> since when it has been silent."""
    try:
        r = await _store()
        held = await r.hgetall(SINCE_KEY) if r is not None else {}
    except Exception as e:  # noqa: BLE001
        logger.debug("[91-QR] the silent registries could not be read: %s", type(e).__name__)
        return {}
    out: Dict[str, datetime] = {}
    for base, at in (held or {}).items():
        base, at = (x.decode() if isinstance(x, bytes) else str(x) for x in (base, at))
        try:
            out[base] = datetime.fromisoformat(at)
        except ValueError:
            continue
    return out


async def long_silent() -> Dict[str, datetime]:
    """Those silent for more than six hours."""
    now = datetime.now(timezone.utc)
    return {b: at for b, at in (await silent_since()).items() if (now - at).total_seconds() > LONG_SILENT_S}
