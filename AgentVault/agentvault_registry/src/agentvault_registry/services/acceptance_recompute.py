"""V0677 77-A2 (order gwo_9d33e05fe44058aabc754854; DESIGN_2026-11-25_AGREED_TESTS.md, part A2): rung 1 of the agreed tests, the two
kinds the registry recomputes itself (services/acceptance.CHECKER_OF_KIND = registry) and records with record_registry_verdict (no
signature: the registry is the checker and writes its own log).

  schema      params {schema}: a JSON Schema (draft 2020-12, in the closed subset below) the deliverable must validate against
  hash_match  params {delivery_digest}: sha256:<hex> of the canonical JSON of the deliverable the poster expects, the digest
              services/acceptance.delivery_digest computes over what was delivered

AT AGREEMENT (params_problems, asked by acceptance.check_agreement): a hash_match names one well-formed digest and nothing else. A schema
is an object of at most MAX_SCHEMA_BYTES in canonical JSON (so no floating-point number: a bound is an integer), nested at most
MAX_SCHEMA_DEPTH deep, well formed (the library's own meta-schema check), and written only with the keywords of the closed subset: no $ref
or $defs (no recursion), no pattern, patternProperties or format (a poster's regular expression run on a worker's text can take any time;
an unasserted format promises a check nobody makes), no unevaluated* and no content*, no keyword the registry does not know (in 2020-12 an
unknown keyword is ignored, so a typo such as `requird` would pass everything), and enum and const take scalars only.
WHEN: when a delivery is stored (the Guild's submit, local and federated; a contract milestone's submit, v2 and v1), in the delivery's own
transaction; and in the gate, and in the reject's dispute note, when the delivery standing has no verdict yet. Idempotent: one verdict
per delivery (the order's row is locked, and a recorded verdict is returned as it stands). In a savepoint: a check that fails to record
never touches the delivery or the step around it (that step then finds no verdict, and asks again next time).
THE OUTCOME is a pure function of the agreement and the deliverable, so anyone can recompute it: both documents are read in their canonical
(sorted) form, never in the order a database returned them, and the bound counts steps, never time. passed; failed, also for what the
worker controls (the review's finding 1: a delivery larger than MAX_CHECKED_BYTES, a check of it larger than CHECK_BUDGET steps, a delivery
with no canonical form), because could_not_check falls back to the poster's own check and a worker must never be able to choose that;
could_not_check only for the agreement's or the registry's side (a schema outside the subset recorded under an older rule, no validator).
A delivery with no canonical JSON form (a floating-point number, an integer past 2^53 - 1, a key that is not ASCII) has no digest, so no
verdict can bind to it: under on it is refused when it is stored and at the gate (acceptance_delivery_not_canonical: the worker delivers
it again in canonical JSON), for any kind of test; shadow takes it and logs what on would refuse.
THE EVIDENCE is the digest of what was checked: the deliverable itself, as the check read it (canonical JSON), so it equals the verdict's
delivery_digest; the schema, or the committed digest, is the agreement's and is under the agreement's digest.
PRIVACY: a verdict is public (the rail's events are), a deliverable is the parties'. A failed check names the place in the agreed schema
(#/properties/...), never a value or a key of the delivery; a not-measured reason names the kind of value, never where it sits.
NEVER (the design's list, where this part touches it): nothing here rules on a dispute, refunds or moves a unit (it writes the verdict and
not-measured events and the order's copy state, through services/acceptance); the checker of these kinds is the registry, never a party
(a verdict handed in for them is refused: acceptance.file_verdict, `registry_checks`); a verdict counts only for the delivery it was made
on; and while GUILD_ACCEPTANCE_MODE is off nothing here reads or writes anything.
"""
from __future__ import annotations

import asyncio
import contextvars
import functools
import logging
import re
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from . import acceptance as acc
from . import quantum_receipts as qr

logger = logging.getLogger(__name__)

REGISTRY_KINDS = ("schema", "hash_match", "tolerance")   # V0683 83-PH: tolerance waits for its opening
DRAFT_2020_12 = "https://json-schema.org/draft/2020-12/schema"
MAX_SCHEMA_BYTES = 16_000        # the schema's canonical JSON; the whole agreement stays under acceptance.MAX_AGREEMENT_BYTES
MAX_SCHEMA_DEPTH = 32            # subschemas inside subschemas
MAX_ENUM = 256                   # members of one enum
MAX_CHECKED_BYTES = 512_000      # a delivery the registry checks against a schema, in canonical JSON
CHECK_BUDGET = 1_000_000         # steps of one schema check (see _validator_class: what one step is)
ERROR_STEPS = 4                  # an error a keyword makes costs this, beside its message
MESSAGE_BYTES_PER_STEP = 16      # ... and a step for every so many bytes of its message
UNIQUE_BYTES_PER_STEP = 64       # uniqueItems writes each item's canonical JSON: a step for every so many bytes
NOT_CANONICAL = "acceptance_delivery_not_canonical"
_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")

# the closed subset of draft 2020-12 (core, applicator, validation and meta-data vocabularies, less what is listed above as refused)
_ONE = ("not", "if", "then", "else", "items", "contains", "additionalProperties", "propertyNames")          # a subschema
_LIST = ("allOf", "anyOf", "oneOf", "prefixItems")                                                           # a list of subschemas
_MAP = ("properties", "dependentSchemas")                                                                    # names to subschemas
_ASSERTIONS = ("type", "enum", "const", "multipleOf", "maximum", "exclusiveMaximum", "minimum", "exclusiveMinimum", "maxLength",
               "minLength", "maxItems", "minItems", "uniqueItems", "maxContains", "minContains", "maxProperties", "minProperties",
               "required", "dependentRequired")
_ANNOTATIONS = ("$schema", "$comment", "title", "description", "default", "examples", "deprecated", "readOnly", "writeOnly")
KEYWORDS = frozenset(_ONE + _LIST + _MAP + _ASSERTIONS + _ANNOTATIONS)
_WHY_REFUSED = {
    "$ref": "a reference (no $ref or $defs: a schema here is one tree, so its check is bounded)",
    "$dynamicRef": "a reference (no $ref or $defs: a schema here is one tree, so its check is bounded)",
    "$defs": "a reference (no $ref or $defs: a schema here is one tree, so its check is bounded)",
    "definitions": "a reference (no $ref or $defs: a schema here is one tree, so its check is bounded)",
    "pattern": "a regular expression (a poster's expression run on a worker's text can take any time)",
    "patternProperties": "a regular expression (a poster's expression run on a worker's text can take any time)",
    "format": "a format (draft 2020-12 only annotates it: the registry would promise a check it does not make)",
    "unevaluatedProperties": "unevaluated* (its check re-runs the schema around it)",
    "unevaluatedItems": "unevaluated* (its check re-runs the schema around it)",
}

try:  # metrics are best-effort, as acceptance's are
    from prometheus_client import Counter as _Counter
    _CHECKS = _Counter("guild_acceptance_registry_checks_total", "V0677 77-A2: verdicts the registry recomputed, by kind and outcome",
                       ["kind", "outcome"])
except Exception:  # pragma: no cover
    _CHECKS = None


def _json_pointer(parts) -> str:
    return "#" + "".join("/" + str(p).replace("~", "~0").replace("/", "~1") for p in parts)


# ── at agreement: the params of the two kinds ─────────────────────────────────────────────────────────────────────────────

def params_problems(kind: str, params: Any) -> List[str]:
    """What is wrong with a registry kind's params as the poster names them, else []."""
    if not isinstance(params, dict):
        return ["params: an object"]
    if kind == "hash_match":
        if set(params) != {"delivery_digest"}:
            return ["params: {delivery_digest: sha256:<hex>}, the digest of the canonical JSON of the deliverable expected, and nothing else"]
        if not (isinstance(params["delivery_digest"], str) and _DIGEST.match(params["delivery_digest"])):
            return ["params.delivery_digest: sha256: and 64 lowercase hex digits"]
        return []
    if kind == "schema":
        if set(params) != {"schema"}:
            return ["params: {schema: <a JSON Schema object>} and nothing else"]
        return schema_problems(params["schema"])
    if kind == "tolerance":   # V0683 83-PH: services/numeric_tolerance's parameters
        from . import acceptance_tolerance as tol
        return tol.params_problems(params)
    return [f"params: {kind} is not a kind the registry checks"]


def schema_problems(schema: Any) -> List[str]:
    """What keeps a schema from being one this registry checks, else []: its size, its keywords (the closed subset), its form."""
    if not isinstance(schema, dict):
        return ["params.schema: a JSON Schema object"]
    try:
        size = len(qr.canonical(schema))
    except (qr.ReceiptError, RecursionError) as e:
        return [f"params.schema: the agreement is kept in canonical JSON: {str(e)[:200]}"]
    if size > MAX_SCHEMA_BYTES:
        return [f"params.schema: {size} bytes; at most {MAX_SCHEMA_BYTES} in canonical JSON"]
    out: List[str] = []
    _walk(schema, "#", 0, out)
    if out:
        return out[:6]
    try:
        from jsonschema import Draft202012Validator
        from jsonschema.exceptions import SchemaError
    except ImportError:  # pragma: no cover (the release image carries jsonschema: test_acceptance_recompute_v0677 holds it)
        return ["kind: schema needs a JSON Schema validator, and this registry has none installed"]
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as e:
        return [f"params.schema is not a well-formed JSON Schema at {_json_pointer(e.absolute_path)}: {str(e.message)[:200]}"]
    return []


def _walk(schema: Any, where: str, depth: int, out: List[str]) -> None:
    if isinstance(schema, bool):
        return
    if not isinstance(schema, dict):
        out.append(f"params.schema {where}: a subschema is an object, true or false")
        return
    if depth > MAX_SCHEMA_DEPTH:
        out.append(f"params.schema {where}: nested more than {MAX_SCHEMA_DEPTH} deep")
        return
    for k, v in schema.items():
        at = where + _json_pointer([k])[1:]
        if k not in KEYWORDS:
            out.append(f"params.schema {at}: " + (f"{_WHY_REFUSED[k]} is outside the subset the registry checks" if k in _WHY_REFUSED
                                                  else "a keyword the registry does not check (the subset is closed; a typo would pass everything)"))
        elif k == "$schema" and depth > 0:
            # the library checks a subschema naming its own $schema with that draft's stock validator (validator_for, in evolve):
            # unmetered, past the bound
            out.append(f"params.schema {at}: $schema only at the root")
        elif k == "$schema" and v != DRAFT_2020_12:
            out.append(f"params.schema {at}: {DRAFT_2020_12}, or no $schema")
        elif k in _ONE:
            _walk(v, at, depth + 1, out)
        elif k in _LIST and isinstance(v, list):
            for i, sub in enumerate(v):
                _walk(sub, f"{at}/{i}", depth + 1, out)
        elif k in _MAP and isinstance(v, dict):
            for name, sub in v.items():
                _walk(sub, at + _json_pointer([name])[1:], depth + 1, out)
        elif k == "enum" and isinstance(v, list):
            if len(v) > MAX_ENUM:
                out.append(f"params.schema {at}: at most {MAX_ENUM} members")
            if any(isinstance(x, (dict, list)) for x in v):
                out.append(f"params.schema {at}: members are strings, integers, booleans or null")
        elif k == "const" and isinstance(v, (dict, list)):
            out.append(f"params.schema {at}: a string, an integer, a boolean or null")
    # a placement that asserts nothing passes everything, as a typo would (the review's finding 6)
    if ("then" in schema or "else" in schema) and "if" not in schema:
        out.append(f"params.schema {where}: then and else only beside an if")
    if "if" in schema and "then" not in schema and "else" not in schema:
        out.append(f"params.schema {where}: an if only beside a then or an else")
    if ("minContains" in schema or "maxContains" in schema) and "contains" not in schema:
        out.append(f"params.schema {where}: minContains and maxContains only beside a contains")


# ── the check: a pure function of the agreement and the deliverable ─────────────────────────────────────────────────────

class _OverBudget(Exception):
    pass


class _OutsideSubset(Exception):
    pass


_STEPS: contextvars.ContextVar = contextvars.ContextVar("acceptance_schema_steps")


def _spend(n: int) -> None:
    left = _STEPS.get()
    left[0] -= n
    if left[0] < 0:
        raise _OverBudget()


def _fanout(keyword: str) -> Callable[[Any, Any], int]:
    """How many subschemas a keyword may descend into, or members it compares, on this instance (each one a step)."""
    if keyword in ("allOf", "anyOf", "oneOf", "prefixItems", "enum", "required"):
        return lambda value, instance: len(value) if isinstance(value, list) else 0
    if keyword in ("items", "contains", "uniqueItems"):
        return lambda value, instance: len(instance) if isinstance(instance, list) else 0
    if keyword == "properties":   # the library loops over the SCHEMA's map on every object, its names present or not
        return lambda value, instance: len(value) if isinstance(instance, dict) and isinstance(value, dict) else 0
    if keyword in ("additionalProperties", "propertyNames"):
        return lambda value, instance: len(instance) if isinstance(instance, dict) else 0
    if keyword in ("dependentSchemas", "dependentRequired"):
        return lambda value, instance: len(value) if isinstance(value, dict) else 0
    if keyword == "if":
        return lambda value, instance: 2                         # its then or its else is evaluated inside it
    if keyword == "not":
        return lambda value, instance: 1
    return lambda value, instance: 0


def _quiet(instance: Any) -> str:
    """What a quiet message says of the instance: its JSON type, never its value (a message is built for every error, and the library
    writes the whole instance into it)."""
    return "<" + {dict: "an object", list: "an array", str: "a string", bool: "a boolean", int: "an integer",
                  type(None): "null"}.get(type(instance), "a value") + ">"


@functools.lru_cache(maxsize=1)
def _quiet_keywords() -> Dict[str, Any]:
    """Copies of the library's own keyword functions (jsonschema/_keywords.py, its source read here) whose messages never carry the
    instance: the library writes the repr of the instance into each error, and anyOf collects every branch's, so a 480 KB object failing
    800 branches would cost 800 copies of itself. Only the text of the messages changes; test_acceptance_recompute_v0677 holds every
    keyword's answer equal to the library's."""
    import inspect
    from jsonschema import _keywords
    src = inspect.getsource(_keywords)
    if "{instance!r}" not in src:  # pragma: no cover (a library that formats otherwise: refuse rather than meter blind)
        raise ImportError("jsonschema's keyword messages are not written as this module reads them")
    ns: Dict[str, Any] = {"__name__": __name__ + "._quiet_keywords", "_quiet": _quiet}
    exec(compile(src.replace("{instance!r}", "{_quiet(instance)}"), _keywords.__file__ + " (quiet)", "exec"), ns)
    return ns


@functools.lru_cache(maxsize=1)
def _validator_class():
    """Draft 2020-12 on the quiet copies, every step counted against the check's budget:
      - each keyword evaluated: one step and its fan-out (_fanout: the subschemas it may apply, or the members it compares), so each
        subschema applied is counted once, by the keyword that applies it;
      - each error a keyword makes: ERROR_STEPS and a step per MESSAGE_BYTES_PER_STEP of its message (one passed up from a subschema
        is not counted again: it carries the path of the keyword that made it);
      - uniqueItems: compared by canonical JSON in one pass (the library's fallback for objects compares every pair), a step per
        UNIQUE_BYTES_PER_STEP of each item.
    Every keyword outside the subset refuses to run (an agreement cannot carry one; schema_verdict reads the schema again first)."""
    from jsonschema import Draft202012Validator, validators
    from jsonschema.exceptions import ValidationError

    quiet = _quiet_keywords()

    def unique_items(validator, unique, instance, schema):
        if unique and validator.is_type(instance, "array"):
            seen = set()
            for item in instance:          # the delivery is canonical (no floats), so equal JSON values have equal canonical bytes
                key = qr.canonical(item)
                _spend(len(key) // UNIQUE_BYTES_PER_STEP)
                if key in seen:
                    yield ValidationError(f"{_quiet(instance)} has non-unique elements")
                    return
                seen.add(key)

    def outside(validator, value, instance, schema):
        raise _OutsideSubset()

    def metered(fn, fan):
        def keyword(validator, value, instance, schema):
            _spend(1 + fan(value, instance))
            for error in fn(validator, value, instance, schema) or ():
                if not error.relative_schema_path:      # made here (one passed up carries the path of the keyword that made it)
                    _spend(ERROR_STEPS + len(error.message) // MESSAGE_BYTES_PER_STEP)
                yield error
        return keyword

    table = {}
    for name, fn in Draft202012Validator.VALIDATORS.items():
        if name not in KEYWORDS:
            table[name] = outside
        else:
            table[name] = metered(unique_items if name == "uniqueItems" else quiet[fn.__name__], _fanout(name))
    return validators.extend(Draft202012Validator, validators=table)


def _run(cls, schema: Mapping[str, Any], instance: Any, budget: int) -> Tuple[Any, int]:
    """(the first error or None, the steps spent) of one check; _OverBudget past `budget`."""
    token = _STEPS.set([int(budget)])
    try:
        error = next(iter(cls(schema).iter_errors(instance)), None)
        return error, int(budget) - _STEPS.get()[0]
    finally:
        _STEPS.reset(token)


def schema_verdict(schema: Mapping[str, Any], instance: Any) -> Tuple[str, Optional[str]]:
    """(outcome, reason) of a deliverable against an agreed schema. Deterministic: both are read in canonical (sorted) form, and the bound
    counts steps, never time. What the worker controls fails; could_not_check is for the agreement's or the registry's side."""
    problems = schema_problems(schema)   # read again before each check: an agreement recorded under an older rule
    if problems:
        return "could_not_check", f"the agreed schema is outside what the registry checks now: {problems[0][:300]}"
    try:
        canon = qr.canonical(instance)
    except (qr.ReceiptError, RecursionError) as e:
        return "failed", _no_canonical_form(e)
    if len(canon) > MAX_CHECKED_BYTES:
        return "failed", f"the delivery is larger than the {MAX_CHECKED_BYTES} bytes the registry checks a schema on"
    try:
        cls = _validator_class()
    except ImportError:  # pragma: no cover
        return "could_not_check", "no JSON Schema validator is installed on this registry"
    import json
    try:
        error, _spent = _run(cls, json.loads(qr.canonical(schema)), json.loads(canon), CHECK_BUDGET)
    except _OverBudget:
        return "failed", f"the check of this delivery takes more than the {CHECK_BUDGET} steps the registry runs"
    except _OutsideSubset:
        return "could_not_check", "the schema uses a keyword outside the subset the registry checks"
    except Exception:  # noqa: BLE001: never the exception's text in a public verdict
        logger.warning("[ACCEPTANCE] a schema check could not run", exc_info=True)
        return "could_not_check", "the registry could not run the check"
    if error is None:
        return "passed", None
    # the schema's place only: the agreement is public, the deliverable is not (no value, no key of the delivery)
    return "failed", f"the delivery does not satisfy the agreed schema at {_json_pointer(error.absolute_schema_path)}"


def verdict_of(agreement: Mapping[str, Any], deliverable: Any, delivery: str) -> Tuple[str, Optional[str]]:
    """(outcome, reason) of a registry kind on a deliverable whose canonical digest is `delivery`."""
    kind, params = agreement.get("kind"), agreement.get("params") or {}
    if kind == "hash_match":
        if delivery is not None and delivery == params.get("delivery_digest"):
            return "passed", None
        if delivery is None:   # no canonical form: it can never equal a digest of canonical JSON
            return "failed", "the delivery has no canonical JSON form, so it is not the one committed in the agreement"
        return "failed", "the delivery's digest is not the one committed in the agreement"
    if kind == "schema":
        return schema_verdict(params.get("schema") or {}, deliverable)
    return "could_not_check", f"{kind} is not a test the registry recomputes"


# ── the delivery standing ─────────────────────────────────────────────────────────────────────────────────────────────────

def deliverable_of(rail: str, row: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """What was delivered, read as services/acceptance.delivery_digest reads it (None before a delivery)."""
    d = row.get("deliverable") if rail == "guild_work_order" else (row.get("_milestone") or {}).get("deliverable")
    return acc._payload(d) if d is not None else None


def _no_canonical_form(e: BaseException) -> str:
    """The kind of value that keeps a delivery out of canonical JSON, never where it sits (a key of the delivery is not public)."""
    if isinstance(e, RecursionError):
        what = "it is nested too deeply"
    elif "floating-point" in str(e):
        what = "it holds a floating-point number (canonical JSON writes a fraction as a decimal string)"
    elif "2^53" in str(e):
        what = "it holds an integer past 2^53 - 1"
    elif "ASCII" in str(e):
        what = "it holds a key that is not ASCII"
    else:
        what = "it holds a value canonical JSON does not carry"
    return f"the delivery has no canonical JSON form ({what})"


def digest_or_problem(rail: str, row: Mapping[str, Any]) -> Tuple[Optional[str], Optional[str]]:
    """(the delivery's digest, None), (None, why it has none) for a delivery with no canonical form, or (None, None) before a delivery.
    The digest is services/acceptance.delivery_digest's, which raises on such a delivery."""
    d = deliverable_of(rail, row)
    if not d:
        return None, None
    try:
        return qr.digest_of(d), None
    except (qr.ReceiptError, RecursionError) as e:
        return None, _no_canonical_form(e)


# ── recorded: at the delivery, and in the gate ───────────────────────────────────────────────────────────────────────────

def not_canonical(m: str, where: str, why: str) -> None:
    """A delivery with no canonical JSON form, under a test: no verdict of any kind can bind to it, so on refuses it (409; the worker
    delivers it again) and shadow logs what on would refuse. The sentence names the kind of value, never where it sits."""
    sentence = (f"{why}, so no agreed test can be checked on it and it is not taken: deliver it again in canonical JSON (a fraction "
                "as a decimal string, integers within 2^53 - 1, ASCII keys)")
    if m == "shadow":
        logger.warning("[ACCEPTANCE-SHADOW] %s would be refused under GUILD_ACCEPTANCE_MODE=on: %s: %s", where, NOT_CANONICAL, sentence)
        return
    from fastapi import HTTPException, status
    logger.info("[ACCEPTANCE] %s refused: %s", where, NOT_CANONICAL)
    raise HTTPException(status.HTTP_409_CONFLICT, detail=f"{NOT_CANONICAL}: {sentence}")


async def verdict_now(db, rail: str, ref: str, seq: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """The registry's verdict on the delivery standing: the one recorded, else computed and recorded now (record_registry_verdict), in a
    savepoint of the caller's transaction. None while off, with no agreement the registry checks, before a delivery, for a delivery with
    no canonical form (the gate and the delivery refuse that one), or when the record failed (logged; the step around it is untouched)."""
    if acc.mode() == "off":
        return None
    try:
        async with db.begin_nested():
            row = await acc.work_row(db, rail, ref, seq, lock=True)
            agreement, verdicts = await acc.recorded(db, rail, ref, seq)
            if agreement is None or (agreement.get("agreement") or {}).get("checker", {}).get("kind") != "registry":
                return None
            current, why_not = digest_or_problem(rail, row)
            if why_not or current is None:
                return None
            standing = acc.verdict_for(verdicts, current)
            if standing is not None:
                return standing
            agreed = agreement["agreement"]
            if agreed.get("kind") == "tolerance":   # V0683 83-PH: its outcome needs the poster's opening
                from . import acceptance_tolerance as tol
                found = tol.without_opening(agreed, verdicts)
                if found is None:
                    return None
                outcome, reason = found
            else:
                outcome, reason = await asyncio.to_thread(verdict_of, agreed, deliverable_of(rail, row), current)
            await acc.record_registry_verdict(db, rail=rail, ref=ref, seq=seq, outcome=outcome, evidence_digest=current, reason=reason)
            _a, verdicts = await acc.recorded(db, rail, ref, seq)
            mine = acc.verdict_for(verdicts, current)
        if _CHECKS is not None:
            try:
                _CHECKS.labels(kind=agreed.get("kind"), outcome=outcome).inc()
            except Exception:  # noqa: BLE001
                pass
        return mine
    except Exception:  # noqa: BLE001: a check never breaks the delivery or the step that asked
        logger.warning("[ACCEPTANCE] the registry's check on %s %s could not be recorded", rail, ref, exc_info=True)
        return None


async def on_delivery(db, rail: str, ref: str, seq: Optional[int] = None) -> None:
    """A delivery was just stored in this transaction (the Guild's submit, local or federated; a contract milestone's submit, v2 or v1).
    Under a test of any kind, a delivery with no canonical JSON form is refused under on (not_canonical raises, the caller's transaction
    rolls back: nothing is stored) and logged under shadow; a test the registry recomputes gets its verdict now, committed with the
    delivery. Otherwise it never refuses and never raises (a read that fails is logged); under off nothing is read."""
    m = acc.mode()
    if m == "off":
        return None
    why = None
    try:
        async with db.begin_nested():
            agreement, _verdicts = await acc.recorded(db, rail, ref, seq)
            if agreement is not None:
                _current, why = digest_or_problem(rail, await acc.work_row(db, rail, ref, seq))
    except Exception:  # noqa: BLE001: a read that fails never breaks the delivery
        logger.warning("[ACCEPTANCE] the agreed test of %s %s could not be read at its delivery", rail, ref, exc_info=True)
        return None
    if why:
        not_canonical(m, f"{rail} {ref}" + (f" milestone {seq}" if seq is not None else ""), why)
        return None
    await verdict_now(db, rail, ref, seq)
    return None
