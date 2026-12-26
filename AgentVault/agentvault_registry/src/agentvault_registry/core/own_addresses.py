"""This host's own public addresses, for the outbound guard (V0688 87-CR).

An address this host answers on is a public address, so the guard's address rule lets a dial to it through, and behind that address sit
every port the host publishes: the two web ports (443, the console, and 8443, the federation lane) and, besides them, the ports Docker
publishes for the host's other services. A sibling on this host is served on the two web ports only. A request to this host's own
address on any other port is therefore refused by the guard (reason `own_port`), unless the client was built for a place that has a
reason to dial one (a frame's SPIRE bundle endpoint is a published port: `own_ports=True`).

The set of own addresses is, in this order:

    OWN_PUBLIC_ADDRESSES   a comma-separated list of addresses (IPv4 or IPv6) this host is reached on; an entry that is no address is left
                           out and said once
    PUBLIC_IP              the host's public address, as routers/agent_locations reads it
    PUBLIC_HOSTNAME        a name (default api.theprotocol.cloud) whose answers, both families, are this host's addresses: looked up at
                           most every DNS_TTL_SECONDS, a failed lookup keeps the last answer and is tried again after DNS_RETRY_SECONDS

`is_own` judges an IPv4-mapped IPv6 address as the IPv4 address it carries.

What the set holds is said in two places, so a read-back can confirm the host's address without it being copied into an env file: one INFO
line whenever the set changes (`[own-addresses] ...`, each source with its addresses) and the gauge registry_own_addresses{source} (how many
addresses each source holds: env, public_ip, dns; dns 0 = no lookup has answered). `warm()` asks once at start, so both exist before the
first request.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import socket
import time
from typing import Any, Awaitable, Callable, Dict, FrozenSet, Iterable, Optional, Tuple, Union

logger = logging.getLogger(__name__)

__all__ = ["DNS_RETRY_SECONDS", "DNS_TIMEOUT_SECONDS", "DNS_TTL_SECONDS", "ENV_ADDRESSES", "ENV_HOSTNAME", "ENV_IP", "OWN_ADDRESSES_GAUGE",
           "SAME_HOST_PORTS", "is_own", "own_addresses", "parse_addresses", "port_class", "reset", "sources", "warm"]

# the two ports a sibling on this host is served on through the host's public address: the console (443) and the federation lane (8443)
SAME_HOST_PORTS = (443, 8443)

ENV_ADDRESSES = "OWN_PUBLIC_ADDRESSES"
ENV_IP = "PUBLIC_IP"
ENV_HOSTNAME = "PUBLIC_HOSTNAME"
DEFAULT_HOSTNAME = "api.theprotocol.cloud"

DNS_TTL_SECONDS = 300.0       # the answers of the name are this old at most
DNS_RETRY_SECONDS = 30.0      # after a failed lookup, the next one is this far off
DNS_TIMEOUT_SECONDS = 3.0     # one lookup; the request that asked never waits longer for it

try:  # pragma: no cover - import guard: metrics never decide a request
    from prometheus_client import Gauge as _Gauge
    OWN_ADDRESSES_GAUGE = _Gauge(
        "registry_own_addresses",
        "How many of this host's own public addresses the outbound guard holds, by source (env, public_ip, dns)",
        ["source"], multiprocess_mode="livemax",
    )
except Exception:  # pragma: no cover
    OWN_ADDRESSES_GAUGE = None

_Address = Union[ipaddress.IPv4Address, ipaddress.IPv6Address]
Lookup = Callable[[str], Awaitable[Iterable[Any]]]

_dns: FrozenSet[_Address] = frozenset()
_dns_at: float = float("-inf")
_dns_ok: bool = False          # a lookup has answered once
_dns_task: Optional["asyncio.Task[Any]"] = None   # the lookup under way
_warned: set = set()
_published: Optional[Tuple[FrozenSet[_Address], FrozenSet[_Address], FrozenSet[_Address]]] = None   # (env, public_ip, dns) last said


def reset() -> None:
    """Forget the looked-up answers (the next call looks again). For tests."""
    global _dns, _dns_at, _dns_ok, _dns_task, _published
    _dns, _dns_at, _dns_ok, _dns_task, _published = frozenset(), float("-inf"), False, None, None
    _warned.clear()


def port_class(port: Any) -> str:
    """The label a port carries in the guard's own-address counter: "443", "8443" or "other" (a caller chooses the port, so the set is fixed)."""
    return str(port) if port in SAME_HOST_PORTS else "other"


def sources() -> Dict[str, list]:
    """The addresses each source holds as of the last time the set was said (empty before the first call)."""
    env, ip, dns = _published or (frozenset(), frozenset(), frozenset())
    return {"env": sorted(map(str, env)), "public_ip": sorted(map(str, ip)), "dns": sorted(map(str, dns))}


def _say(env: FrozenSet[_Address], ip: FrozenSet[_Address], dns: FrozenSet[_Address]) -> None:
    """Gauge and one log line, when the composition is not what was last said."""
    global _published
    state = (env, ip, dns)
    if state == _published:
        return
    _published = state
    if OWN_ADDRESSES_GAUGE is not None:
        try:
            for name, found in (("env", env), ("public_ip", ip), ("dns", dns)):
                OWN_ADDRESSES_GAUGE.labels(source=name).set(len(found))
        except Exception:  # never let bookkeeping change the decision
            pass
    held = sources()
    logger.info("[own-addresses] the set holds %d address(es): env=%s public_ip=%s dns=%s (dns answered: %s)",
                len(env | ip | dns), held["env"], held["public_ip"], held["dns"], "yes" if _dns_ok else "no")


def _normal(value: Any) -> Optional[_Address]:
    """`value` as an address, an IPv4-mapped IPv6 address as the IPv4 address it carries; None for what is no address."""
    if isinstance(value, (ipaddress.IPv4Address, ipaddress.IPv6Address)):
        ip: Optional[_Address] = value
    else:
        try:
            ip = ipaddress.ip_address(str(value).strip().strip("[]").split("%", 1)[0])
        except ValueError:
            return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def parse_addresses(text: Any) -> FrozenSet[_Address]:
    """The addresses of a comma-separated list; an entry that is no address is left out and said once."""
    found = set()
    for part in str(text or "").split(","):
        part = part.strip()
        if not part:
            continue
        ip = _normal(part)
        if ip is None:
            if part not in _warned:
                _warned.add(part)
                logger.warning("[own-addresses] %s holds an entry that is not an address; it is left out", ENV_ADDRESSES)
            continue
        found.add(ip)
    return frozenset(found)


def is_own(address: Any, own: Iterable[_Address]) -> bool:
    """Whether `address` is one of `own`."""
    ip = _normal(address)
    return ip is not None and ip in own


async def _lookup(name: str) -> Iterable[Any]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(name, 443, type=socket.SOCK_STREAM)
    return [i[4][0] for i in infos]


async def _refresh(name: str, lookup: Lookup, now: Callable[[], float]) -> None:
    global _dns, _dns_at, _dns_ok
    try:
        raw = await asyncio.wait_for(lookup(name), DNS_TIMEOUT_SECONDS)
        answered = frozenset(ip for ip in (_normal(a) for a in raw) if ip is not None)
        if answered:
            _dns, _dns_ok = answered, True
            _dns_at = now() + DNS_TTL_SECONDS
    except Exception:  # noqa: BLE001 - the last set stands; a lookup never decides a request by failing
        pass


async def _looked_up(now: Callable[[], float], lookup: Lookup) -> FrozenSet[_Address]:
    """The answers of the host's name: the last good set, refreshed when it is DNS_TTL_SECONDS old (DNS_RETRY_SECONDS after a failure).
    The first lookup of a process is one task that every request asking meanwhile waits for (DNS_TIMEOUT_SECONDS at most); a refresh
    after that is made by the request that finds the set old, and the others read the last set meanwhile."""
    global _dns_at, _dns_task
    loop = asyncio.get_running_loop()
    t = now()
    task = _dns_task
    if task is not None and not task.done() and task.get_loop() is loop:
        if not _dns_ok:
            await asyncio.shield(task)
        return _dns
    if t < _dns_at:
        return _dns
    _dns_at = t + DNS_RETRY_SECONDS            # a failed lookup is tried again after this; a good one moves it to DNS_TTL_SECONDS
    name = (os.getenv(ENV_HOSTNAME, "") or DEFAULT_HOSTNAME).strip()
    task = _dns_task = loop.create_task(_refresh(name, lookup, now))
    await asyncio.shield(task)
    return _dns


async def own_addresses(*, lookup: Optional[Lookup] = None, now: Callable[[], float] = time.monotonic) -> FrozenSet[_Address]:
    """This host's own public addresses (the module's text names the three sources)."""
    env = parse_addresses(os.getenv(ENV_ADDRESSES, ""))
    ip = _normal(os.getenv(ENV_IP, ""))
    pinned = frozenset({ip}) if ip is not None else frozenset()
    dns = await _looked_up(now, lookup or _lookup)
    _say(env, pinned, dns)
    return frozenset(env | pinned | dns)


async def warm() -> None:
    """Ask once at start, so the set is held and said before the first request that needs it."""
    try:
        await own_addresses()
    except Exception:  # noqa: BLE001 - a warm-up never stops a start
        logger.debug("[own-addresses] warm-up skipped", exc_info=True)
