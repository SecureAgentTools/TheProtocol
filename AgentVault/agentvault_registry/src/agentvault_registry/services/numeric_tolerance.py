"""numeric-tolerance/v1.0: an agreed test checked in exact arithmetic (TheProtocol V0683 83-PH, M4).

One file, byte for byte the same in the registry (agentvault_registry/services/numeric_tolerance.py) and in the SDK
(theprotocol/compute/tolerance.py), so the registry's verdict and a buyer's own check are the same code. It imports
only the standard library. Both repositories pin its SHA-256 in a test.

No floating-point number anywhere. A number is a decimal string with at most `scale` places, read exactly: every
comparison below runs on integers (the numbers times 10^scale, epsilon as a fraction p/q), so two checkers agree byte
for byte. A float in a delivery never reaches this code: canonical JSON does not carry one.

THE PARAMETERS, named in the agreed test before the work is bid on or accepted (services/acceptance, kind
tolerance, checked by the registry):
    {"template": "numeric-tolerance/v1.0", "metric": "linf" | "l1" | "l2" | "rmse" | "cosine",
     "epsilon": "<a rational>", "scale": <0 to 18>, "items": <1 to MAX_ITEMS>,
     "checked": {"count": <1 to items>, "min_passed": <1 to count>}, "opening_digest": "sha256:<64 hex>",
     "rates": {"false_accept": "<a rational>", "false_reject": "<a rational>"}}            (rates: optional)
  - epsilon: "0.001" or "1/1000", above 0; for cosine also below 1.
  - scale: the most decimal places a number may carry.
  - items: how many outputs the delivery holds. checked.count of them are compared with a reference: every one
    (count = items, rung 1) or hidden canaries mixed into the batch (count < items, rung 2; they hide only if they are
    drawn from the real inputs' distribution, which is the poster's to make true).
  - opening_digest commits the opening before the run.
  - rates: the false-accept and false-reject rates the parties state for this rule; stated, never computed here.
THE DELIVERY: {"outputs": [[<number>, ...], ...], ...}: exactly `items` outputs, each a list of 1 to MAX_DIM numbers
(other members are the parties' and are not read).
THE OPENING, shown after the delivery:
    {"checked": [{"index": <0 to items - 1>, "reference": [<number>, ...]}, ...], "salt": "<32 to 128 hex>"}
  exactly checked.count entries with distinct indexes. Its digest (the SHA-256 of its canonical JSON) must be the
  agreement's opening_digest; the salt keeps a guessed opening from matching it.
THE OUTCOME (outcome()): passed when at least min_passed checked outputs are within epsilon of their reference;
failed otherwise, and failed for what the worker controls: a delivery of another shape, more than
MAX_DELIVERY_NUMBERS numbers in all, a number anywhere in it that is not a decimal string with at most `scale` places.
A checked output whose length is not its reference's is not within. An opening that is wrong (another digest, another
shape, larger than MAX_OPENING_BYTES) is refused before any outcome (opening_problems): it is the poster's to show
again.
THE METRICS, d = output - reference over n numbers, a = output, b = reference:
    linf    max |d_i| <= e              l1      sum |d_i| <= e
    l2      sum d_i^2 <= e^2            rmse    sum d_i^2 <= n e^2
    cosine  a.b >= 0 and (a.b)^2 >= (1 - e)^2 |a|^2 |b|^2   (a zero vector is never within)
A verdict's reason counts; it never names a value or which outputs were checked (the canaries stay hidden).
"""
from __future__ import annotations

import hashlib
import json
import re
from fractions import Fraction
from typing import Any, Dict, List, Mapping, Optional, Tuple

TEMPLATE = "numeric-tolerance/v1.0"
METRICS = ("linf", "l1", "l2", "rmse", "cosine")
MAX_SCALE = 18
MAX_ITEMS = 4096
MAX_DIM = 4096
MAX_CHECKED_NUMBERS = 100_000      # the references of one opening, all together: the work of one check is bounded
MAX_DELIVERY_NUMBERS = 1_000_000   # the numbers of one delivery, all together
MAX_OPENING_BYTES = 256_000        # an opening's canonical JSON
MAX_DIGITS = 30                    # digits before the point
MAX_RATIONAL = 10 ** 18            # a numerator or a denominator of epsilon or a rate
MAX_INT = 2 ** 53 - 1
PARAM_KEYS = ("template", "metric", "epsilon", "scale", "items", "checked", "opening_digest", "rates")
_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
_SALT = re.compile(r"^[0-9a-f]{32,128}$")
_DECIMAL = re.compile(r"^(0|[1-9][0-9]{0,%d})(?:\.([0-9]{1,%d}))?$" % (MAX_DIGITS - 1, MAX_SCALE))
_RATIO = re.compile(r"^([0-9]{1,19})/([0-9]{1,19})$")


class ToleranceError(ValueError):
    """A document this code cannot read in canonical form (a float, a non-ASCII key, a type JSON does not carry)."""


# ── canonical JSON (the rules of the quantum receipts: sorted keys, no spaces, UTF-8, ASCII keys, no floats) ────────

def _check_canonical(value: Any, where: str = "$") -> None:
    if value is None or isinstance(value, (bool, str)):
        return
    if isinstance(value, int):
        if abs(value) > MAX_INT:
            raise ToleranceError(f"{where}: an integer past 2^53 - 1; write it as a decimal string")
        return
    if isinstance(value, float):
        raise ToleranceError(f"{where}: a floating-point number; write it as a decimal string such as \"0.05\"")
    if isinstance(value, (list, tuple)):
        for i, v in enumerate(value):
            _check_canonical(v, f"{where}[{i}]")
        return
    if isinstance(value, dict):
        for k, v in value.items():
            if not isinstance(k, str) or not k.isascii():
                raise ToleranceError(f"{where}: keys are ASCII strings")
            _check_canonical(v, f"{where}.{k}")
        return
    raise ToleranceError(f"{where}: a {type(value).__name__} is not JSON")


def canonical(doc: Any) -> bytes:
    _check_canonical(doc)
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def digest_of(doc: Any) -> str:
    return "sha256:" + hashlib.sha256(canonical(doc)).hexdigest()


# ── numbers ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def scaled(text: Any, scale: int) -> Optional[int]:
    """The number times 10^scale, an integer; None for anything but a decimal string with at most `scale` places."""
    if not isinstance(text, str):
        return None
    negative = text.startswith("-")
    m = _DECIMAL.match(text[1:] if negative else text)
    if m is None:
        return None
    whole, frac = m.group(1), m.group(2) or ""
    if len(frac) > scale:
        return None
    value = int(whole) * 10 ** scale + (int(frac) * 10 ** (scale - len(frac)) if frac else 0)
    return -value if negative else value


def rational(text: Any) -> Optional[Fraction]:
    """'0.001' or '1/1000', as an exact fraction; None for anything else (or a numerator or denominator past 10^18)."""
    if not isinstance(text, str):
        return None
    m = _RATIO.match(text)
    if m is not None:
        p, q = int(m.group(1)), int(m.group(2))
        if q == 0 or p > MAX_RATIONAL or q > MAX_RATIONAL:
            return None
        return Fraction(p, q)
    d = _DECIMAL.match(text)
    if d is None or len(d.group(2) or "") > MAX_SCALE:
        return None
    f = Fraction(d.group(0))
    return f if f.numerator <= MAX_RATIONAL and f.denominator <= MAX_RATIONAL else None


def within(metric: str, output: List[int], reference: List[int], epsilon: Fraction, scale: int) -> bool:
    """Whether one output (as integers at the scale) is within epsilon of its reference under the metric."""
    p, q = epsilon.numerator, epsilon.denominator
    unit = 10 ** scale
    if metric == "cosine":
        dot = sum(a * b for a, b in zip(output, reference))
        na = sum(a * a for a in output)
        nb = sum(b * b for b in reference)
        if dot < 0 or na == 0 or nb == 0:
            return False
        return dot * dot * q * q >= (q - p) * (q - p) * na * nb
    diffs = [a - b for a, b in zip(output, reference)]
    if metric == "linf":
        return max(abs(x) for x in diffs) * q <= p * unit
    if metric == "l1":
        return sum(abs(x) for x in diffs) * q <= p * unit
    squares = sum(x * x for x in diffs) * q * q
    if metric == "l2":
        return squares <= p * p * unit * unit
    if metric == "rmse":
        return squares <= len(diffs) * p * p * unit * unit
    raise ValueError(f"unknown metric {metric!r}")


# ── the parameters, the opening, the outcome ──────────────────────────────────────────────────────────────────────────

def _whole(v: Any, low: int, high: int) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and low <= v <= high


def params_problems(params: Any) -> List[str]:
    """What is wrong with the parameters as the poster names them, else []."""
    if not isinstance(params, dict):
        return ["params: an object"]
    out: List[str] = []
    extra = sorted(set(params) - set(PARAM_KEYS))
    if extra:
        out.append(f"params: unknown members: {', '.join(extra)}")
    if params.get("template") != TEMPLATE:
        out.append(f"params.template: {TEMPLATE}")
    metric = params.get("metric")
    if metric not in METRICS:
        out.append(f"params.metric: one of {', '.join(METRICS)}")
    e = rational(params.get("epsilon"))
    if e is None or e <= 0:
        out.append("params.epsilon: a rational above 0, a decimal string (\"0.001\") or a fraction (\"1/1000\")")
    elif metric == "cosine" and e >= 1:
        out.append("params.epsilon: below 1 for cosine")
    if not _whole(params.get("scale"), 0, MAX_SCALE):
        out.append(f"params.scale: a whole number of decimal places from 0 to {MAX_SCALE}")
    items = params.get("items")
    if not _whole(items, 1, MAX_ITEMS):
        out.append(f"params.items: a whole number from 1 to {MAX_ITEMS}")
        items = MAX_ITEMS
    checked = params.get("checked")
    if not isinstance(checked, dict) or set(checked) != {"count", "min_passed"}:
        out.append("params.checked: an object with exactly count and min_passed")
    elif not _whole(checked["count"], 1, items):
        out.append("params.checked.count: a whole number from 1 to items")
    elif not _whole(checked["min_passed"], 1, checked["count"]):
        out.append("params.checked.min_passed: a whole number from 1 to checked.count")
    if not (isinstance(params.get("opening_digest"), str) and _DIGEST.match(params["opening_digest"])):
        out.append("params.opening_digest: sha256: and 64 lower-case hex digits, the digest of the opening")
    if "rates" in params:
        r = params["rates"]
        if not isinstance(r, dict) or set(r) != {"false_accept", "false_reject"} or any(
                rational(r[k]) is None or not 0 <= rational(r[k]) <= 1 for k in r):
            out.append("params.rates: {false_accept, false_reject}, each a rational from 0 to 1 (stated by the parties)")
    return out


def rung_of(params: Mapping[str, Any]) -> int:
    """1 when every output is checked, 2 with hidden canaries."""
    return 1 if params["checked"]["count"] == params["items"] else 2


def opening_problems(params: Mapping[str, Any], opening: Any) -> List[str]:
    """What is wrong with an opening for these parameters, else []: its digest first (a wrong one is never read further)."""
    try:
        raw = canonical(opening)
    except (ToleranceError, RecursionError):
        return ["the opening has no canonical JSON form (a fraction is a decimal string, integers within 2^53 - 1, ASCII keys)"]
    if len(raw) > MAX_OPENING_BYTES:
        return [f"the opening is larger than {MAX_OPENING_BYTES} bytes of canonical JSON"]
    if "sha256:" + hashlib.sha256(raw).hexdigest() != params.get("opening_digest"):
        return ["the opening's digest is not the one committed in the agreement"]
    if not isinstance(opening, dict) or set(opening) != {"checked", "salt"}:
        return ["the opening is an object with exactly checked and salt"]
    out: List[str] = []
    if not (isinstance(opening["salt"], str) and _SALT.match(opening["salt"])):
        out.append("salt: 32 to 128 lower-case hex digits")
    entries = opening["checked"]
    count = params["checked"]["count"]
    if not isinstance(entries, list) or len(entries) != count:
        return out + [f"checked: exactly {count} entries"]
    seen = set()
    numbers = 0
    for i, entry in enumerate(entries):
        if not isinstance(entry, dict) or set(entry) != {"index", "reference"}:
            out.append(f"checked[{i}]: an object with exactly index and reference")
            continue
        if not _whole(entry["index"], 0, params["items"] - 1) or entry["index"] in seen:
            out.append(f"checked[{i}].index: a distinct whole number from 0 to items - 1")
        seen.add(entry["index"])
        ref = entry["reference"]
        if not isinstance(ref, list) or not 1 <= len(ref) <= MAX_DIM or any(
                scaled(x, params["scale"]) is None for x in ref):
            out.append(f"checked[{i}].reference: 1 to {MAX_DIM} decimal strings with at most {params['scale']} places")
        else:
            numbers += len(ref)
    if numbers > MAX_CHECKED_NUMBERS:
        out.append(f"the references hold more than {MAX_CHECKED_NUMBERS} numbers together")
    return out


def outcome(params: Mapping[str, Any], opening: Mapping[str, Any], delivery: Any) -> Tuple[str, str, Dict[str, int]]:
    """(passed | failed, a reason that counts, {checked, within}) for a delivery and an opening already found right
    (opening_problems returned [])."""
    scale, items = params["scale"], params["items"]
    need = params["checked"]["min_passed"]
    count = len(opening["checked"])
    outputs = delivery.get("outputs") if isinstance(delivery, dict) else None
    if not isinstance(outputs, list) or len(outputs) != items:
        return "failed", f"the delivery does not hold {items} outputs under outputs", {"checked": count, "within": 0}
    if any(not isinstance(out, list) or not 1 <= len(out) <= MAX_DIM for out in outputs):
        return "failed", f"an output is not a list of 1 to {MAX_DIM} numbers", {"checked": count, "within": 0}
    if sum(len(out) for out in outputs) > MAX_DELIVERY_NUMBERS:
        return "failed", f"the delivery holds more than {MAX_DELIVERY_NUMBERS} numbers", {"checked": count, "within": 0}
    read: List[List[int]] = []
    for out in outputs:
        values = [scaled(x, scale) for x in out]
        if any(v is None for v in values):
            return ("failed", f"an output holds a number that is not a decimal string with at most {scale} places",
                    {"checked": count, "within": 0})
        read.append(values)   # type: ignore[arg-type]
    epsilon = rational(params["epsilon"])
    good = 0
    for entry in opening["checked"]:
        mine, ref = read[entry["index"]], [scaled(x, scale) for x in entry["reference"]]
        if len(mine) == len(ref) and within(params["metric"], mine, ref, epsilon, scale):   # type: ignore[arg-type]
            good += 1
    counts = {"checked": count, "within": good}
    sentence = f"{good} of {count} checked outputs within {params['metric']} {params['epsilon']} (at least {need} needed)"
    return ("passed" if good >= need else "failed"), sentence, counts
