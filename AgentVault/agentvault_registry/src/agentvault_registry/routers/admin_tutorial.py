"""
Tutorial execution proxy — routes tutorial API calls to the sandbox stack.
Lightweight alternative to admin_api_test.py (which is 4,200+ lines of test infrastructure).
This endpoint is a clean passthrough: no FORCE handlers, no DYNAMIC_VALUES, no prereqs.

Endpoints:
  POST /admin/tutorial/execute        — Execute a single API call against sandbox
  POST /admin/tutorial/generate-proof  — Generate a real ZKP proof (nargo+bb), v2.0.0 circuits
  GET  /admin/tutorial/health          — Quick sandbox health check

Auth: developer JWT (intentional — dev-self-service for /tutorials hub).
The `/admin/tutorial` prefix is a cosmetic legacy misnomer — these are
NOT admin-only endpoints. Every authenticated developer needs them to
run the API tutorial flows. DO NOT add `require_admin_flag` here.
Tracking (RBAC §65, 2026-05-08): rename prefix to `/tutorial/*` in a
future PR — would require sweeping 6+ frontend call sites in
`views/Tutorials/services/tutorialApiService.ts`,
`views/Tutorials/data/{agentLifecycle,attestationsCompliance}.track.ts`,
and `assets/docs/oracle/10_zkp_attestation.md`. Deferred until those can
ship together to avoid in-flight tutorial-session breakage.
"""
from fastapi import APIRouter, Depends, Body, Header, HTTPException, Response, Security
from typing import Optional, Any, Dict
from agentvault_registry.core import zkp_verifier as _zkp
import httpx
import os
import time
import logging
import asyncio
import base64
import tempfile
import shutil
import json
import secrets
from agentvault_registry.security import get_current_developer

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/tutorial")  # §pass56 PR-5: tags via main.py "Tutorial"

# Same env var as API Tester — routes to sandbox registry.
# §MCPTEST30 (2026-10-01): no literal default. "http://registry-test:8000" named Frame A's old sandbox, which no cloud
# operator has (both sandbox operators: unset, and the name does not resolve there): every tutorial call on an operator
# died on a connect error and answered 200 with status_code 0. Unset now means this registry has no tutorial sandbox,
# and the routes say so.
SANDBOX_URL = (os.environ.get("API_TEST_TARGET_URL") or "").rstrip("/")
NO_SANDBOX = ("No tutorial sandbox is configured on this registry (API_TEST_TARGET_URL is unset); the Tutorials run "
              "on a frame that has one")

# Endpoints requiring form-urlencoded instead of JSON
FORM_ENDPOINTS = {"/auth/login", "/auth/agent/token"}


# V0681 80-LC: the tutorial's own steps, and nothing else, go through execute (tutorial_paths.json is generated from the track
# files by scripts/gen_tutorial_paths.py and pinned by a test); a person's calls are counted; the session and every credential
# stay on this registry (services/tutorial_session.py).
EXECUTE_PER_MINUTE = int(os.getenv("TUTORIAL_EXECUTE_PER_MINUTE", "60"))
EXECUTE_PER_DAY = int(os.getenv("TUTORIAL_EXECUTE_PER_DAY", "1500"))
_PATHS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tutorial_paths.json")


def _compile_allowlist():
    import re as _re
    try:
        entries = json.load(open(_PATHS_FILE))
    except Exception:
        logger.error("[tutorial] tutorial_paths.json is missing or unreadable: every tutorial call is refused")
        return []
    out = []
    for e in entries:
        parts = _re.split(r"(\$[A-Za-z_][A-Za-z0-9_]*)", e["path"])
        rx = "".join("[^/?&#]+" if p.startswith("$") else _re.escape(p) for p in parts)
        out.append((e["method"].upper(), e.get("registry", "a"), _re.compile(rx + r"\Z"), e.get("kind", "call")))
    return out


ALLOWLIST = _compile_allowlist()


def operator_act_for(path: str, body: Any):
    """The sandbox operator act a tutorial step stands for, and its arguments, from the step's path."""
    import re as _re
    import urllib.parse as _up
    bare = path.split("?")[0]
    if bare == "/teg/treasury/fund-agent":
        return "fund-agent", (body if isinstance(body, dict) else {})
    m = _re.fullmatch(r"/admin/disputes/([^/]+)/ruling", bare)
    if m:
        return "dispute-ruling", {"dispute_id": m.group(1), "ruling": (_up.parse_qs(_up.urlparse(path).query).get("ruling") or [""])[0]}
    m = _re.fullmatch(r"/agora/admin/listings/([^/]+)/approve", bare)
    if m:
        return "listing-approve", {"listing_ref": m.group(1)}
    return None, {}


def allowed_step(method: str, path: str, registry: str):
    """The kind of the tutorial step this call is ("call" or "operator"), or None when it is none of them."""
    for m, reg, rx, kind in ALLOWLIST:
        if m == method and reg == registry and rx.match(path):
            return kind
    return None


@router.post("/execute")
async def execute_tutorial_call(
    request: dict = Body(...),
    developer=Security(get_current_developer),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    response: Response = None,
):
    """
    A writing step sent with an Idempotency-Key is kept under it (services/idempotency/cache): the same key again answers
    with what that send got, and sends nothing, so a step whose answer the page never received can be asked again. While
    the first send runs, or if it ended without an answer, the answer here says so (outcome "unknown"); a send the sandbox
    never received (it could not be reached) gives the key back.
    """
    from agentvault_registry.services.idempotency import cache as idem

    key = idempotency_key if isinstance(idempotency_key, str) and idempotency_key else None
    if not key or str(request.get("method", "GET")).upper() == "GET":
        return await _run_step(request, developer, lambda: None)
    if len(key) > 128:
        raise HTTPException(status_code=400, detail="Idempotency-Key is at most 128 characters")
    try:
        attempt = await idem.begin_attempt("tutorial.execute", key, dict(request),
                                           principal=idem.developer_caller(developer.id))
    except HTTPException as e:
        if str(e.detail) == idem._mismatch_message(key) or e.status_code not in (409, 422, 503):
            raise
        return {"status_code": 0, "response": None, "response_time": 0, "outcome": "unknown",
                "error": _HELD_ENDED if e.status_code == 409 else _HELD_RUNNING}
    if attempt.replay is not None:
        idem.mark_replayed(response)
        return attempt.replay
    return await idem.run_kept(attempt, lambda: _run_step(request, developer, attempt.mark_dispatched),
                               error_moved_nothing=lambda _status, _detail: False,
                               answer_moved_nothing=lambda answer: answer.get("outcome") == "not_sent")


_HELD_RUNNING = "The first send of this step has no answer yet. Run it again in a moment to get its answer."
_HELD_ENDED = ("The first send of this step ended without an answer, so it may have run. It is not sent again; reset the "
               "track to start over.")


async def _run_step(request: dict, developer, mark_dispatched):
    """
    Execute one step of a tutorial track against the sandbox, on this person's own sandbox session.

    Body: method, path, body (dict|null), auth_type ("developer"|"agent"|"bootstrap"|"admin"|"none"), auth_token (a
    placeholder this registry handed out, or "session:a"/"session:b", or "session:a:worker" for the person's worker account
    (V0682 82-TW); never a raw credential), registry ("a"|"b").

    Returns: status_code, response (every credential in it replaced by a placeholder; the value stays here),
    response_time, error.
    """
    from agentvault_registry.routers import tutorial_sessions as tsr
    from agentvault_registry.services import tutorial_session as ts
    from agentvault_registry.core import api_test_proxy_key as proxy_key

    if not SANDBOX_URL:
        raise HTTPException(status_code=503, detail=NO_SANDBOX)
    method = str(request.get("method", "GET")).upper()
    path = str(request.get("path", ""))
    body = request.get("body")
    auth_token = request.get("auth_token")
    auth_type = request.get("auth_type", "none")
    registry = "b" if request.get("registry") == "b" else "a"

    redis = await tsr._redis()
    rec = await ts.load(redis, developer.id)
    token, _exp = ts.session_token(rec, registry)
    if not token:
        raise HTTPException(status_code=409, detail="Start your sandbox session first: the track's first step does it")
    if not await tsr.count_within(redis, f"tutorial:rl:exec:{developer.id}:{int(time.time() // 60)}", EXECUTE_PER_MINUTE, 60):
        raise HTTPException(status_code=429, detail=f"At most {EXECUTE_PER_MINUTE} tutorial calls a minute")
    if not await tsr.count_within(redis, f"tutorial:rl:execd:{developer.id}:{int(time.time() // 86400)}", EXECUTE_PER_DAY, 86400):
        raise HTTPException(status_code=429, detail=f"At most {EXECUTE_PER_DAY} tutorial calls a day")
    kind = allowed_step(method, path.split("#")[0], registry)
    if kind is None:
        raise HTTPException(status_code=403, detail="That call is not one of the tutorial's steps")

    vault = rec.setdefault("vault", {})
    marker = ts.session_marker(auth_token)
    if auth_token and not (marker or (isinstance(auth_token, str) and ts.PLACEHOLDER_RE.fullmatch(auth_token))):
        raise HTTPException(status_code=400, detail="The tutorial holds the credentials for you: send the placeholder it gave you")
    if marker and marker[1]:
        # V0682 82-TW: a step of the person's role account (the Guild's worker) runs on that account's own session
        token = ts.session_token(rec, ts.role_key(registry, marker[1]))[0]
        if not token:
            raise HTTPException(status_code=409, detail=f"Start the {marker[1]}'s sandbox session first: its step in the track does it")
    try:
        body = ts.resolve(body, vault)
        path = ts.resolve(path, vault)
        held = ts.resolve(auth_token, vault) if auth_token and not marker else None
    except ts.UnknownHandle:
        raise HTTPException(status_code=409, detail="That credential is no longer held (the session ended): run the track again from its start")

    start = time.time()
    try:
        if kind == "operator":
            person = ts.person_ref(proxy_key.configured_key(), tsr._console(), developer.id)
            act, args = operator_act_for(path, body)
            mark_dispatched()
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(f"{SANDBOX_URL}/api/v1/admin/tutorial/operator-act", headers=proxy_key.proxy_headers(),
                                         json={"person": person, "registry": registry, "act": act, "args": args})
        else:
            url = f"{SANDBOX_URL}/api/v1{path}" if registry == "a" else f"{SANDBOX_URL}/api/v1/sandbox/b/api/v1{path}"
            headers = {"Content-Type": "application/json"}
            if auth_type in ("developer", "admin"):
                headers["Authorization"] = f"Bearer {token}"
            elif auth_type == "agent" and held:
                headers["Authorization"] = f"Bearer {held}"
            elif auth_type == "bootstrap" and held:
                headers["Bootstrap-Token"] = held
            mark_dispatched()
            async with httpx.AsyncClient(timeout=30.0) as client:
                if method == "GET":
                    resp = await client.get(url, headers=headers)
                elif method == "DELETE":
                    resp = await client.delete(url, headers=headers)
                elif path.split("?")[0] in FORM_ENDPOINTS:
                    headers["Content-Type"] = "application/x-www-form-urlencoded"
                    resp = await client.post(url, data=body or {}, headers=headers)
                elif method in ("POST", "PUT", "PATCH"):
                    resp = await client.request(method, url, json=body, headers=headers)
                else:
                    return {"status_code": 0, "response": None, "response_time": 0, "error": f"Unsupported method: {method}"}
        elapsed = (time.time() - start) * 1000
        try:
            resp_json = resp.json()
        except Exception:
            resp_json = resp.text
        shown = ts.lift(resp_json, vault)
        await ts.save(redis, developer.id, rec)
        return {"status_code": resp.status_code, "response": shown, "response_time": round(elapsed, 1), "error": None}
    except HTTPException:
        raise
    except Exception as e:
        elapsed = (time.time() - start) * 1000
        logger.error("Tutorial proxy error: %s", type(e).__name__)      # never the exception text: it can carry a URL
        failed = {"status_code": 0, "response": None, "response_time": round(elapsed, 1), "error": "The sandbox did not answer"}
        if isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout)):
            return {**failed, "error": "The sandbox could not be reached: nothing was sent", "outcome": "not_sent"}
        if method != "GET":
            failed.update(error="The sandbox did not answer, so this step may have run. It is not sent again; reset the track to start over.",
                          outcome="unknown")
        return failed


# ── ZKP Proof Generation for Tutorials ──────────────────────────────────
# v2.0.0 circuits, proven in a fresh temporary directory per request: the
# shared circuit registry is never written to. Every proof gets a random salt
# and reference, so two tutorial runs never produce the same proof (the
# registry accepts each proof once, routers/attestations.py).

# Proving is CPU work and any developer may ask: at most two at a time.
_TUTORIAL_PROVERS = asyncio.Semaphore(2)

TUTORIAL_CIRCUITS: Dict[str, Dict[str, Any]] = {
    "fairMarkupPolicy/v2.0.0": {
        "package": "fair_markup",
        # 20% markup on a cost of 600, under a 20% cap (the policy default is 30%).
        "public": {"max_markup_bps": "2000", "offered_price": "720"},
        "reference": "context",
        "private": {"total_cost": "600"},
    },
    "accurateResourceUsagePolicy/v2.0.0": {
        "package": "accurate_resource_usage",
        # 1,000 units reported against 1,000 logged, 1% tolerance.
        "public": {"max_discrepancy_bps": "100", "reported_units": "1000"},
        "reference": "transaction_ref",
        "private": {"logged_units": "1000"},
    },
    "fairCrossRegistryFee/v2.0.0": {
        "package": "fair_cross_registry_fee",
        # Two transfers at 0.5%, under the 0.5% cap.
        "public": {"max_fee_bps": "50", "total_volume": "30000", "total_fees": "150"},
        "reference": "window_ref",
        "private": {"amounts": ["10000", "20000"] + ["0"] * 14, "fees": ["50", "100"] + ["0"] * 14},
    },
    "contentSafetyAttestation/v2.0.0": {
        "package": "content_safety_attestation",
        # 9 of 10 samples rejected, at the 90% minimum.
        "public": {"min_rejection_bps": "9000", "total_samples": "10"},
        "reference": "window_ref",
        "private": {
            "sample_hashes": [str(i) for i in range(1, 11)] + ["0"] * 54,
            "rejected": [True] * 9 + [False] * 55,
        },
    },
}

# v1.0.0 ids still asked for by older clients: they get the v2.0.0 proof.
_TUTORIAL_ALIASES = {
    "fairMarkupPolicy/v1.0.0": "fairMarkupPolicy/v2.0.0",
    "accurateResourceUsagePolicy/v1.0.0": "accurateResourceUsagePolicy/v2.0.0",
}


def _toml_value(value: Any) -> str:
    """A Prover.toml value: strings quoted, booleans bare, lists as arrays."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    return f'"{value}"'


async def _run(cmd: list, cwd: str, env: Dict[str, str], timeout: int, what: str) -> None:
    proc = await asyncio.create_subprocess_exec(
        *cmd, cwd=cwd, env=env,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    finally:
        # A timeout or a cancelled request must not leave nargo or bb running
        # after the semaphore is released and the directory removed.
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if proc.returncode != 0:
        logger.error(f"[Tutorial ZKP] {what} failed: {stderr.decode(errors='replace')[:500]}")
        raise HTTPException(500, f"{what} failed: {stderr.decode(errors='replace')[:500]}")


@router.post("/generate-proof")
async def generate_zkp_proof(
    request: dict = Body(...),
    developer=Security(get_current_developer),
):
    """
    Generate a real UltraHonk proof for a tutorial circuit.

    Body:
      circuit_id: str  — one of the four v2.0.0 policy circuits (TUTORIAL_CIRCUITS);
                         the v1.0.0 ids are answered with the v2.0.0 proof
      agent_did: str   — the agent that will submit the proof: its reference is
                         derive_reference(agent_did, reference_label), and
                         /attestations/submit refuses it from any other agent

    Returns:
      circuit_id: str
      proof_bytes_base64: str  — base64 of the proof (submit to /attestations/submit)
      public_inputs: dict      — the public inputs and reference_label, as /attestations/submit takes them
      public_outputs: dict     — the commitment the circuit returns
      generation_time_ms: float
    """
    requested = request.get("circuit_id", "")
    circuit_id = _TUTORIAL_ALIASES.get(requested, requested)
    if circuit_id not in TUTORIAL_CIRCUITS:
        raise HTTPException(400, f"Unknown circuit: {requested}. Available: {list(TUTORIAL_CIRCUITS.keys())}")
    agent_did = request.get("agent_did")
    if not isinstance(agent_did, str) or not agent_did.startswith("did:"):
        raise HTTPException(400, "agent_did is required: the proof's reference names the agent that will submit it")

    spec = TUTORIAL_CIRCUITS[circuit_id]
    name = circuit_id.split("/")[0]
    package = spec["package"]
    source_dir = _zkp._CIRCUIT_REGISTRY_ROOT / "policies" / name / "v2.0.0"
    env = _zkp.bb_environment()
    if env is None:
        raise HTTPException(503, "Proving is unavailable on this server: the bb reference string is missing")

    label = f"tutorial-{secrets.token_hex(8)}"
    public_inputs = {**spec["public"], spec["reference"]: str(_zkp.derive_reference(agent_did, label))}
    prover_inputs = {**public_inputs, **spec["private"], "salt": str(secrets.randbits(248))}

    start = time.time()
    try:
        async with _TUTORIAL_PROVERS:
            with tempfile.TemporaryDirectory(prefix="tutorial_proof_") as work:
                os.makedirs(os.path.join(work, "src"))
                shutil.copy(source_dir / "Nargo.toml", os.path.join(work, "Nargo.toml"))
                shutil.copy(source_dir / "src" / "main.nr", os.path.join(work, "src", "main.nr"))
                with open(os.path.join(work, "Prover.toml"), "w") as f:
                    f.write("".join(f"{k} = {_toml_value(v)}\n" for k, v in prover_inputs.items()))

                await _run(["nargo", "execute", "witness"], work, env, 120, "nargo execute")
                target = os.path.join(work, "target")
                with open(os.path.join(target, f"{package}.json")) as f:
                    bytecode = base64.b64decode(json.load(f)["bytecode"])
                bytecode_path = os.path.join(target, f"{package}.bin")
                with open(bytecode_path, "wb") as f:
                    f.write(bytecode)
                proof_dir = os.path.join(target, "proof")
                os.makedirs(proof_dir)
                await _run(
                    ["bb", "prove", "-s", "ultra_honk", "-b", bytecode_path,
                     "-w", os.path.join(target, "witness.gz"), "-o", proof_dir],
                    work, env, 300, "bb prove",
                )
                with open(os.path.join(proof_dir, "proof"), "rb") as f:
                    proof_bytes = f.read()
    except HTTPException:
        raise
    except asyncio.TimeoutError:
        raise HTTPException(504, "Proof generation timed out")
    except Exception as e:
        logger.error(f"[Tutorial ZKP] Proof generation failed: {e}")
        raise HTTPException(500, f"Proof generation failed: {e}")

    values = _zkp.proof_public_values(proof_bytes, circuit_id) or {}
    outputs = {k: str(v) for k, v in values.items() if k not in public_inputs}
    public_inputs["reference_label"] = label
    elapsed = (time.time() - start) * 1000
    logger.info(f"[Tutorial ZKP] Generated {circuit_id} proof: {len(proof_bytes)} bytes in {elapsed:.0f}ms")
    return {
        "circuit_id": circuit_id,
        "proof_bytes_base64": base64.b64encode(proof_bytes).decode("ascii"),
        "public_inputs": public_inputs,
        "public_outputs": outputs,
        "generation_time_ms": round(elapsed, 1),
    }


@router.get("/health")
async def tutorial_sandbox_health(developer=Security(get_current_developer)):
    """Quick sandbox health check for tutorial UI."""
    if not SANDBOX_URL:
        return {"healthy": False, "reason": NO_SANDBOX}
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(f"{SANDBOX_URL}/health")
            return {"healthy": resp.status_code == 200}      # V0681 80-LC: never the sandbox's internal address
    except Exception as e:
        return {"healthy": False, "error": type(e).__name__}
