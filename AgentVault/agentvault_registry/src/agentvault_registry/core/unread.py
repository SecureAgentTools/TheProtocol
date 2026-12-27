"""Order 89-AM: a read that fails is told apart from a read that finds nothing.

A reader answers None when the place could not be asked or gave no proper answer, and an empty list when it was asked and
holds nothing. A status route hands the None on: the numbers and lists of that part are null, never 0 and never empty, and
the answer names the place under "unread". A normal answer carries no such key.

The names are fixed words (the console has a label for each); no address and no error text goes into an answer.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional

logger = logging.getLogger(__name__)

PROMETHEUS = "prometheus"
EVENT_STORE = "event_store"
REDIS = "redis"
DATABASE = "database"
TEG = "teg"


async def prom_instant(client: Any, base_url: str, query: str, *, auth: Any = None) -> Optional[List[Dict[str, Any]]]:
    """The series an instant query answers. None: Prometheus could not be asked."""
    try:
        signed = {"auth": auth} if auth is not None else {}
        r = await client.get(f"{base_url}/api/v1/query", params={"query": query}, timeout=4.0, **signed)
        body = r.json() if r.status_code == 200 else None
        if body is not None and body.get("status") == "success":
            return body["data"]["result"] or []
        logger.warning("[unread] Prometheus answered %s", r.status_code)
    except Exception as e:
        logger.warning("[unread] Prometheus could not be asked: %s: %s", type(e).__name__, e)
    return None


async def event_list(client: Any, url: str, *, params: Dict[str, Any], headers: Dict[str, str],
                     timeout: float) -> Optional[List[Dict[str, Any]]]:
    """The events the Event Store answers, as a bare list or under "events". None: it did not answer."""
    try:
        r = await client.get(url, params=params, headers=headers, timeout=timeout)
        if r.status_code == 200:
            body = r.json()
            if isinstance(body, dict):
                body = body.get("events")
            if isinstance(body, list):
                return body
        logger.warning("[unread] Event Store answered %s for %s", r.status_code, params)
    except Exception as e:
        logger.warning("[unread] Event Store could not be read: %s: %s", type(e).__name__, e)
    return None


def when_read(read: Any, make: Callable[..., Any], *args: Any) -> Any:
    """`make(read, *args)`, or None when nothing was read."""
    return None if read is None else make(read, *args)


def total(table: Optional[Mapping[Any, float]], keep: Callable[[Any], bool] = lambda key: True) -> Optional[int]:
    """The sum of the values whose key `keep` takes, or None when the table was not read. 0 means read and nothing."""
    if table is None:
        return None
    return int(sum(value for key, value in table.items() if keep(key)))


def keys_of(*tables: Optional[Mapping[Any, Any]]) -> Optional[set]:
    """Every key of the tables that were read. None when none of them was."""
    read = [t for t in tables if t is not None]
    return set().union(*read) if read else None


def merged(reads: Iterable[Optional[List[Any]]]) -> Optional[List[Any]]:
    """The lists that were read, as one list. None when none of them was."""
    read = [r for r in reads if r is not None]
    return [item for r in read for item in r] if read else None


def named(answer: Dict[str, Any], **reads: Iterable[Any]) -> Dict[str, Any]:
    """`answer`, with "unread" naming each place (the argument's name) of which a read is None."""
    places = sorted(place for place, results in reads.items() if any(r is None for r in results))
    if places:
        answer["unread"] = places
    return answer
