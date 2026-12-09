import logging
from typing import Optional, Dict, Any

from fastapi import APIRouter, HTTPException, status, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
import pydantic

# Import local schemas and models
from agentvault_registry import schemas
from agentvault_registry.models import Agent
from agentvault_registry.database import get_db
from agentvault_registry.security import verify_agent_token, agent_token_refusal, agent_token_refusal_exception

# Import the AgentCard model from the core library for validation
try:
    from agentvault import AgentCard as AgentCardModel
    _agentvault_lib_available = True
except ImportError:
    AgentCardModel = None # type: ignore
    _agentvault_lib_available = False
    logging.warning("Could not import 'agentvault' library. Agent Card validation endpoint will skip validation.")


logger = logging.getLogger(__name__)

router = APIRouter()


async def get_current_agent(
    db: AsyncSession = Depends(get_db),
    token_data: dict = Depends(verify_agent_token)
) -> Agent:
    """
    Dependency to get the current authenticated agent.
    
    This function extracts the agent information from the current authenticated token.
    It expects an agent authentication token.
    
    Returns:
        Agent: The current authenticated agent
        
    Raises:
        HTTPException: If the agent is not found
    """
    # Get the agent DID from the token data
    agent_did = token_data.get("did")
    if not agent_did:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token"
        )
    
    # Fetch the agent from the database
    stmt = select(Agent).where(Agent.did == agent_did)
    result = await db.execute(stmt)
    agent = result.scalar_one_or_none()
    
    if not agent:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Agent not found"
        )
    
    if agent.status in ("suspended", "revoked"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Agent account is {agent.status}"
        )

    # §FEFRAME W3: an owner session token ends with the session that minted it; D6-281: a token minted from the agent's
    # credential ends when that credential is reset or rotated (security.agent_token_refusal asks both)
    owner_why = await agent_token_refusal(db, token_data, agent)
    if owner_why:
        raise agent_token_refusal_exception(token_data, owner_why)

    return agent

@router.post(
    "/validate-card",
    response_model=schemas.AgentCardValidationResponse,
    summary="Validate Agent Card Data",
    description="Validates the provided JSON data against the official TheProtocol Agent Card schema.",
    # §pass56 PR-5: tags= dropped; main.py:include_router supplies "Utilities"
)
async def validate_agent_card(
    request: schemas.AgentCardValidationRequest
) -> schemas.AgentCardValidationResponse:
    """
    Validates Agent Card JSON data.

    - **request**: The request body containing the `card_data` dictionary.
    """
    logger.info("Received request to validate agent card data.")

    if not _agentvault_lib_available or AgentCardModel is None:
        logger.warning("Skipping validation as core 'agentvault' library is unavailable.")
        return schemas.AgentCardValidationResponse(
            is_valid=True, # Treat as valid if we can't check
            detail="Validation skipped: Core library not available.",
            validated_card_data=request.card_data # Return original data
        )

    try:
        # Layer 1: Pydantic schema validation (agentvault library)
        validated_card = AgentCardModel.model_validate(request.card_data)
        validated_data = validated_card.model_dump(mode='json', by_alias=True)
        logger.info("Agent card schema validation passed.")

        # Layer 2: Strict field validation (matches create_agent_card in crud)
        _errors = []
        name = (validated_data.get("name") or "").strip()
        description = (validated_data.get("description") or "").strip()
        provider = validated_data.get("provider") or {}
        provider_name = (provider.get("name") or "").strip() if isinstance(provider, dict) else ""
        hri = (validated_data.get("humanReadableId") or "").strip()

        if not name:
            _errors.append("'name' is required and cannot be empty or whitespace-only")
        elif len(name) < 2:
            _errors.append("'name' must be at least 2 characters")
        elif len(name) > 200:
            _errors.append("'name' must not exceed 200 characters")

        if not description:
            _errors.append("'description' is required and cannot be empty. Add at least 5 characters explaining what your agent does.")
        elif len(description) < 5:
            _errors.append(f"'description' must be at least 5 characters (currently {len(description)}). Describe what your agent does.")

        if not provider_name:
            _errors.append("'provider.name' is required. Set this to your organization or developer name.")

        if not hri:
            _errors.append("'humanReadableId' is required. Use a URL-friendly slug like 'my-agent' or 'org/agent-name'.")

        # Layer 3 (V0660 (a)): the quantum workload extension, where the frame serves it (QUANTUM_WORKLOADS_MODE shadow
        # or on; off reads nothing). Checked on the card as a write would store it (canonicalized, which derives the
        # payment extension from a legacy pricing block). under on a failure is invalid; under shadow it is named.
        quantum_note = None
        from agentvault_registry.core.quantum_mode import quantum_workloads_mode
        from agentvault_registry.services import quantum_agent_card as _qac
        if _qac.served():
            import copy as _copy
            from agentvault_registry.services.a2a_v1.compat import canonicalize_card_data
            try:
                _as_stored = canonicalize_card_data(_copy.deepcopy(validated_data))
            except Exception:  # noqa: BLE001: the check reads the card as given when it cannot be canonicalized
                _as_stored = validated_data
            _qp = _qac.check(_as_stored)
            if _qp and quantum_workloads_mode() == "on":
                _errors.append(_qac.sentence(_qp))
            elif _qp:
                quantum_note = (_qac.sentence(_qp) + " Under QUANTUM_WORKLOADS_MODE=shadow a write is not refused for "
                                "this; under on it is.")
        # V0683 83-PH: the compute workload extension, the same way, under COMPUTE_WORKLOADS_MODE
        from agentvault_registry.core.compute_mode import compute_workloads_mode
        from agentvault_registry.services import compute_agent_card as _cac
        if compute_workloads_mode() != "off":
            import copy as _copy
            from agentvault_registry.services.a2a_v1.compat import canonicalize_card_data
            try:
                _as_stored_c = canonicalize_card_data(_copy.deepcopy(validated_data))
            except Exception:  # noqa: BLE001: the check reads the card as given when it cannot be canonicalized
                _as_stored_c = validated_data
            _cp = _cac.check(_as_stored_c)
            if _cp and compute_workloads_mode() == "on":
                _errors.append(_cac.sentence(_cp))
            elif _cp:
                compute_note = (_cac.sentence(_cp) + " Under COMPUTE_WORKLOADS_MODE=shadow a write is not refused for "
                                "this; under on it is.")
                quantum_note = f"{quantum_note} {compute_note}" if quantum_note else compute_note
        # V0683 83-PB: the physical profile extension, the same way, under PHYSICAL_PROFILES_MODE
        from agentvault_registry.core.physical_mode import physical_profiles_mode
        from agentvault_registry.services import physical_agent_card as _pac
        if physical_profiles_mode() != "off":
            import copy as _copy
            from agentvault_registry.services.a2a_v1.compat import canonicalize_card_data
            try:
                _as_stored_p = canonicalize_card_data(_copy.deepcopy(validated_data))
            except Exception:  # noqa: BLE001: the check reads the card as given when it cannot be canonicalized
                _as_stored_p = validated_data
            _pp = _pac.check(_as_stored_p)
            if _pp and physical_profiles_mode() == "on":
                _errors.append(_pac.sentence(_pp))
            elif _pp:
                physical_note = (_pac.sentence(_pp) + " Under PHYSICAL_PROFILES_MODE=shadow a write is not refused for "
                                 "this; under on it is.")
                quantum_note = f"{quantum_note} {physical_note}" if quantum_note else physical_note

        if _errors:
            detail = "Card schema is valid but fails strict field checks:\n" + "\n".join(f"  - {e}" for e in _errors)
            return schemas.AgentCardValidationResponse(
                is_valid=False,
                detail=detail,
                validated_card_data=validated_data,
            )

        if quantum_note:
            return schemas.AgentCardValidationResponse(
                is_valid=True,
                detail=quantum_note,
                validated_card_data=validated_data,
            )
        return schemas.AgentCardValidationResponse(
            is_valid=True,
            validated_card_data=validated_data,
        )
    except pydantic.ValidationError as e:
        # §TWOAGENT #12 (2026-09-23): this is the route whose job is to say what is wrong with a card, and it answered
        # "An internal error occurred" for every schema-invalid one.
        from agentvault_registry.crud.agent_card import card_validation_sentence
        sentence = card_validation_sentence(e)
        logger.info("Agent card data validation refused: %s", sentence)
        return schemas.AgentCardValidationResponse(
            is_valid=False,
            detail=sentence
        )
    except Exception as e:
        logger.exception("Unexpected error during agent card validation.")
        return schemas.AgentCardValidationResponse(
            is_valid=False,
            detail=f"An unexpected error occurred during validation: {type(e).__name__}"
        )
