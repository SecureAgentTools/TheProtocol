"""The frame's own speech service, through this registry (V0677 77-M5, DESIGN_2026-11-25_MICROPHONE.md tier B).

    POST /api/v1/speech/transcribe   a take of speech (a 16 kHz mono 16-bit WAV, at most 60 seconds, its language in
                                     X-Speech-Language) from a signed-in person or agent; answers {"text"}

The console's client (services/voice/frameEngine.ts, 77-M1) speaks exactly this. The take goes to the speech sidecar over the
Unix socket the two share (SPEECH_SERVICE_SOCKET) and to nothing else; the sidecar has no network of its own. It is held in
memory and dropped when the text is made. Nothing of its content is logged here: the counters count takes, seconds of audio
and refusals, by outcome. Offered only while VOICE_INPUT_MODE is device+frame (off unless an operator turns it on).

Answers: 404 while the switch is not device+frame; 413 for a take over the limit (refused before more of it is read); the
sidecar's own 400/415 for a take that is not the console's shape; 503 with Retry-After when the sidecar is busy (one take at a
time per frame, a short queue: the console says "busy, try again"); 502 when the sidecar is not running, cannot be reached or
holds a model that is not the pinned one (an operator's problem, never said as busy); 504 when a take took too long."""
from __future__ import annotations

import hashlib
import os
from typing import Optional

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Request

from agentvault_registry.security import get_current_actor_for_read
from agentvault_registry.services import speech_pack

router = APIRouter(prefix="/api/v1/speech", tags=["Speech"])

MAX_SECONDS = 60
MAX_BODY = 44 + MAX_SECONDS * 16000 * 2 + 4096   # the sidecar's own limit: the header, 60 s of samples, a list chunk
_BYTES_PER_SECOND = 16000 * 2

try:  # metrics are best-effort; never let observability break a take
    from prometheus_client import Counter

    _TAKES = Counter("registry_speech_takes_total", "Takes sent to the frame's speech service, by outcome", ["outcome"])
    _AUDIO_SECONDS = Counter("registry_speech_audio_seconds_total", "Seconds of audio turned into text")
except Exception:  # pragma: no cover
    _TAKES = _AUDIO_SECONDS = None


def _count(outcome: str, seconds: float = 0.0) -> None:
    try:
        if _TAKES is not None:
            _TAKES.labels(outcome=outcome).inc()
        if seconds and _AUDIO_SECONDS is not None:
            _AUDIO_SECONDS.inc(seconds)
    except Exception:  # noqa: BLE001
        pass


def socket_path() -> str:
    return speech_pack.speech_socket_path()


def _timeout() -> float:
    try:
        return max(10.0, min(900.0, float(os.environ.get("SPEECH_REGISTRY_TIMEOUT") or 240)))
    except ValueError:
        return 240.0


async def _read_capped(request: Request) -> bytes:
    declared = request.headers.get("content-length")
    if declared is not None:
        try:
            if int(declared) > MAX_BODY:
                raise HTTPException(status_code=413, detail=f"a take is at most {MAX_SECONDS} seconds")
        except ValueError:
            raise HTTPException(status_code=400, detail="bad length")
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > MAX_BODY:
            raise HTTPException(status_code=413, detail=f"a take is at most {MAX_SECONDS} seconds")
    return bytes(buf)


@router.post("/transcribe", summary="Turn one take of speech into text on this frame's own speech service")
async def transcribe(
    request: Request,
    _actor: dict = Depends(get_current_actor_for_read),
    x_speech_language: Optional[str] = Header(default=None),
):
    if speech_pack.mode() != "device+frame":
        _count("off")
        raise HTTPException(status_code=404, detail="the frame's speech service is off on this registry")
    if not speech_pack.frame_service_present():
        _count("not_running")
        raise HTTPException(status_code=502, detail="the frame's speech service is not running")
    caller = caller_key(_actor)
    transport = httpx.AsyncHTTPTransport(uds=socket_path())
    # V0678 78-M5F: a place first, before a byte of the take is read: busy (every place taken) and one take at a time per
    # caller are answered at once, so a slow or headers-only upload never holds the registry waiting on a full sidecar.
    try:
        async with httpx.AsyncClient(transport=transport, timeout=10.0) as client:
            rv = await client.post("http://speech/reserve", headers={"X-Speech-Caller": caller})
    except httpx.TransportError:
        _count("unreachable")
        raise HTTPException(status_code=502, detail="the frame's speech service could not be reached")
    held = _answer(rv)
    if rv.status_code != 200 or not isinstance(held.get("ticket"), str):
        _refuse(rv.status_code, held)
    ticket = held["ticket"]
    try:
        body = await _read_capped(request)
    except BaseException:
        _count("refused")
        await _release(transport, ticket)
        raise
    seconds = max(0, len(body) - 44) / _BYTES_PER_SECOND
    try:
        async with httpx.AsyncClient(transport=transport, timeout=_timeout()) as client:
            r = await client.post("http://speech/transcribe", content=body,
                                  headers={"Content-Type": "audio/wav", "X-Speech-Language": (x_speech_language or "")[:16],
                                           "X-Speech-Ticket": ticket, "X-Speech-Caller": caller})
    except httpx.TimeoutException:
        _count("timeout")
        raise HTTPException(status_code=504, detail="the take took too long to read")
    except httpx.TransportError:
        _count("unreachable")
        raise HTTPException(status_code=502, detail="the frame's speech service could not be reached")
    finally:
        body = b""   # the take is dropped here
    answer = _answer(r)
    if r.status_code == 200 and isinstance(answer.get("text"), str):
        _count("ok", seconds)
        return {"text": answer["text"]}
    _refuse(r.status_code, answer)


def _answer(r) -> dict:
    try:
        a = r.json()
    except ValueError:
        return {}
    return a if isinstance(a, dict) else {}


def caller_key(actor) -> str:
    """The caller as the sidecar knows it: an opaque hash of the signed-in principal (never its name, never logged)."""
    actor = actor or {}
    if actor.get("kind") == "agent":
        who = f"agent:{actor.get('agent_did')}"
    else:
        dev = actor.get("developer")
        who = f"developer:{getattr(dev, 'id', None)}"
    return hashlib.sha256(who.encode()).hexdigest()[:24]


async def _release(transport, ticket: str) -> None:
    try:
        async with httpx.AsyncClient(transport=transport, timeout=5.0) as client:
            await client.post("http://speech/release", headers={"X-Speech-Ticket": ticket})
    except Exception:  # noqa: BLE001 - the reservation expires on its own
        pass


def _refuse(status_code: int, answer: dict):
    """The sidecar's refusal as the console reads it: busy and one-per-caller as 503/429 with Retry-After (both say "busy,
    try again"); a take of another shape as its 400/413/415; a run past its time 504; anything else 502, never busy."""
    reason = answer.get("reason")
    if status_code == 503 and reason in ("busy", "waited_too_long"):
        _count("busy")
        raise HTTPException(status_code=503, detail="busy, try again", headers={"Retry-After": "2"})
    if status_code == 429:
        _count("one_per_caller")
        raise HTTPException(status_code=429, detail="one take at a time, try again", headers={"Retry-After": "2"})
    if status_code in (400, 413, 415):
        _count("refused")
        raise HTTPException(status_code=status_code, detail=str(answer.get("error") or "not a take"))
    if status_code == 504:
        _count("timeout")
        raise HTTPException(status_code=504, detail="the take took too long to read")
    _count("failed")
    detail = "the frame's speech model is not the pinned one" if reason == "model_unverified" \
        else "the frame's speech service could not read the take"
    raise HTTPException(status_code=502, detail=detail)
