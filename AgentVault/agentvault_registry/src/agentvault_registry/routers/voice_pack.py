"""V0677 77-M4: the speech pack's two routes (services/speech_pack.py holds the pin and the rules).

GET /api/v1/voice/pack                         the manifest: the switch's mode, the pack's version, the files' URL, and per group its
                                               bytes and files (path, size, sha256, state here, the kit's source). Always answers:
                                               the frame kit reads the pin from it before the operator turns the switch on.
GET /api/v1/public/speech-pack                 V0678 78-SP: the same pack in the console's shape (services/voice/speechPack.ts reads
                                               it); 200 always, mode off when the switch is off.
GET /api/v1/voice/pack/{version}/files/{path}  one pinned file's bytes, only while VOICE_INPUT_MODE is device or device+frame and
                                               only when the bytes on disk are exactly the pinned ones. A changed file is refused
                                               (409, never served); a path the pin does not name, or another version, is 404.

Public, like the console's own scripts (the pack is published open-source software, nothing of a person): the files carry the
version in their URL, so they are served immutable and a browser fetches them once. Rate-limited per address.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse

from agentvault_registry.middleware.rate_limiter import shared_limiter as limiter
from agentvault_registry.services import speech_pack

router = APIRouter(prefix="/api/v1/voice", tags=["Voice"])
# V0678 78-SP: the console's own route (services/voice/speechPack.ts, SPEECH_PACK_ROUTE), in the console's shape
public_router = APIRouter(prefix="/api/v1/public", tags=["Voice"])

_TYPES = {".js": "text/javascript", ".mjs": "text/javascript", ".wasm": "application/wasm", ".json": "application/json",
          ".onnx": "application/octet-stream"}


@router.get("/pack", summary="The speech pack's manifest: mode, version, files and their checksums")
async def get_voice_pack(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return speech_pack.manifest()


@public_router.get("/speech-pack", summary="The speech pack as the console reads it: mode, runtime, models, frame (200 always)")
async def get_speech_pack(response: Response):
    """The pack in the console's shape, from the same pin as /api/v1/voice/pack (services/speech_pack.console_pack): every file by
    its sha256 and size, every path on this registry's origin, a group named only when all of it is in place. With the pack
    switched off: 200 and mode off (a 404 here made every page that offers the microphone log a failed request)."""
    response.headers["Cache-Control"] = "no-store"
    return speech_pack.console_pack()


@router.get("/pack/{version}/files/{path:path}", summary="One file of the speech pack, served only with its pinned checksum")
@limiter.limit("120/minute")
async def get_voice_pack_file(version: str, path: str, request: Request, response: Response):
    f = speech_pack.BY_PATH.get(path)
    if version != speech_pack.VERSION or f is None:
        raise HTTPException(status_code=404, detail="no such file in this registry's speech pack")
    if speech_pack.mode() == "off":
        raise HTTPException(status_code=404, detail="the speech pack is off on this registry (VOICE_INPUT_MODE)")
    state, p = speech_pack.state(f)
    if state == "missing":
        raise HTTPException(status_code=404, detail=f"the speech pack's file {path} is not installed on this registry")
    if state != "ok":
        raise HTTPException(status_code=409, detail=(f"refused: the speech pack's file {path} does not match its pinned checksum; "
                                                     "it is not served (reinstall it with the frame kit's frame-speech-pack.py)"))
    ext = "." + path.rsplit(".", 1)[-1] if "." in path else ""
    return FileResponse(p, media_type=_TYPES.get(ext, "application/octet-stream"), headers={
        "ETag": f'"{f.sha256}"', "Cache-Control": "public, max-age=31536000, immutable",
        "X-Content-Type-Options": "nosniff"})
