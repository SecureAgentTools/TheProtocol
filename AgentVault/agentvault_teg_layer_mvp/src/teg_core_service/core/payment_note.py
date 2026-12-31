"""90-SM3 (DESIGN_90SM.md C20): one rule more for the text of a payment.

The exchange and the conversion find their moves again by the note of the move alone (`exref:<key>`, `fxref:<key>`, written by
/admin/exchange/move and /admin/fx/move), and an index holds each such note once. A payment's note is free text, so an account's
own payment could stand under such a name, and the move that comes later under it would be refused for good. So a route that
takes an account's own payment refuses a note that begins so; it asks this after it has answered a repeated request, so a
payment that is through is still answered. `ref:` stays free: people write "ref: 4711", and no index holds it.
"""
from typing import Optional

from .error_handling import ErrorCode, TEGException

EXCHANGE_NOTE_STARTS = ("exref:", "fxref:")
EXCHANGE_NOTE_REFUSAL = "A note cannot begin with exref: or fxref:. The exchange uses those two for its own payments."


def exchange_note_refusal(message: Optional[str]) -> Optional[str]:
    """Why an account's own payment cannot carry this note, or None."""
    return EXCHANGE_NOTE_REFUSAL if str(message or "").startswith(EXCHANGE_NOTE_STARTS) else None


def refuse_exchange_note(message: Optional[str]) -> None:
    """422 with the code of an invalid input when the note begins like one of the exchange's marks."""
    why = exchange_note_refusal(message)
    if why:
        raise TEGException(status_code=422, error_code=ErrorCode.VALIDATION_INVALID_INPUT, message=why,
                           metadata={"field": "message"})
