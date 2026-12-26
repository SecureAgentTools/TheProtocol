"""87-TS (V0687): no credential value stands in a page or a result file of the treaty suite. The same shapes as the registry side's
`mask_secrets` (api_tests/federation_suite/treaty/report.py): payment, API-key and capability tokens (apt_, avreg_, att_, dpt_), a JWT or a signed
document in compact form (eyJ...), a bearer value, and the value under a key that names a secret. A masked value keeps its prefix and says [masked].
The first full run (2026-12-20) left one whole payment token in a row's answer text; the doors file carried four signed licence lists (public
documents a partner may read on purpose, masked all the same: no scanner can tell them from a credential)."""
import re

_SHAPES = (
    re.compile(r"\b(apt_|avreg_|att_|dpt_)([A-Za-z0-9_\-]*)"),
    re.compile(r"\b(eyJ)([A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{4,}(?:\.[A-Za-z0-9_\-]*)?)"),
    re.compile(r"\b([Bb]earer )([A-Za-z0-9_\-\.=]{12,})"),
    re.compile(r"(\"(?:token|access_token|refresh_token|id_token|client_secret|plain_api_key|api_key|password|secret|bootstrap_token|private_key)\"\s*:\s*\")"
               r"([^\"]*)"),
)


def _one(m):
    head, tail = m.group(1), m.group(2)
    return m.group(0) if (not tail or tail.endswith("[masked]")) else f"{head}...[masked]"


def mask_secrets(text):
    """`text` with every credential value replaced by its prefix and [masked]; anything that is not a string is returned as it is."""
    if not isinstance(text, str) or not text:
        return text
    for shape in _SHAPES:
        text = shape.sub(_one, text)
    return text


def mask_tree(v):
    """The same over a parsed JSON value: every string in it."""
    if isinstance(v, str):
        return mask_secrets(v)
    if isinstance(v, dict):
        return {k: mask_tree(x) for k, x in v.items()}
    if isinstance(v, list):
        return [mask_tree(x) for x in v]
    return v
