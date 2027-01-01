"""92-UK2: the number of one move of locked units. The TEG writes it on the move's row, so a move asked again under the same
number is made once, for as long as the row lasts (the TEG's lock and unlock, their `transaction_id`)."""
import uuid

_SPACE = uuid.uuid5(uuid.NAMESPACE_URL, "urn:theprotocol:units-move")


def move_number(*parts: object) -> str:
    """The same number for the same parts, always; 36 characters, the width of the TEG's row id."""
    return str(uuid.uuid5(_SPACE, "\x1f".join(str(p) for p in parts)))
