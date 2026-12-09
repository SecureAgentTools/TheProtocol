"""V0677 77-A10 (order gwo_ff6b2a3a229c1d58f275021f; DESIGN_2026-11-25_AGREED_TESTS.md, part A10): work types, a template carries its test.

A WORK TYPE is a template version that names how its work is accepted: its form (terms_schema), its suggested bounty and deadline, and its
TEST, the agreement theprotocol.acceptance/1 as the template names it (services/acceptance.py). The test is inside the version's content hash
(routers/contract_templates.content_hash), for the work as a whole (`acceptance`: a Guild order posted from the version, or the single
milestone of a contract instantiated from it) or per milestone (`milestones[i].acceptance`, named in full). A version without a test hashes
exactly as before, so every version published before this part keeps its hash.

POSTING FROM A WORK TYPE (routers/work_types.py, POST /api/v1/guild/orders/from-template) is one press, from a starter or from a library
template whose terms anyone may read (public, not sold) or that the poster owns: a Guild order is public, so the board never carries terms
the library withholds (sold, an organization's, unlisted). The order takes the work type's title, the form's answers (checked against its form and written under the spec, so the test's binding covers them), the suggested bounty and
deadline (the poster's own where named) and the test: the poster names only what the test leaves open (its attestor, parameters it does not
set, its verdict time when it sets none) and changes nothing it sets. The test is recorded on the new order BEFORE the escrow, in the post's
own transaction (routers/guild._post_order), so the order has its test from its first moment, before anyone can bid, and a refused test
posts nothing and moves nothing. The order keeps the version it came from: the `posted` event's `template` member (the version, its content
hash, the form's answers) and the column guild_work_orders.template_version_id (a copy for reads).

THE FOUR STARTERS ship in code (STARTERS), the same on every registry and versioned here: code checked by CI, a document reviewed by an
independent agent, a data file checked against a schema, a proof run checked by an independent agent. A starter whose kind is not open yet
(services/acceptance.KINDS_OPEN: part A2 opens schema and hash_match, part A3 opens ci) is listed and refuses to post, naming that part.

AN ORGANIZATION'S ORDER names its test at posting, through the organization's door (routers/org_commission.py, the agent door, and
routers/organizations.py, the developer door), in the same press. The member acting through the door names it (the commissioning agent that
holds guild.post_for_org, or the organization's admin): the authority that commits the treasury's money to the order decides how the work
is accepted. It is recorded as the treasury's agreement (the treasury is the payer the test binds), its attestor must be no relation of the
treasury (services/acceptance.agree) nor of the member who names it (member_may_name), and nobody names or changes it later: the treasury is
keyless, so the agreement route answers not_the_payer to every caller.

WHAT IT MUST NEVER DO (the design's list): rule on a dispute or refund on a verdict (nothing here touches either); move a unit by a path that
does not exist today (a post is the Guild's own escrow; a royalty-priced template is refused for the Guild, which pays no royalty); let a
party, or anyone related to one, be the checker; take a verdict made for other work (services/acceptance's binding and digests); let a test
be named or changed after the first bid (it is named in the post's own transaction, and never changed); change anything while
GUILD_ACCEPTANCE_MODE is off (the routes answer 403 and are left out of the schema, and so are the new request members; a template version,
a door's post or a contract that carries a test is refused with the switch's sentence; nothing without a test changes).
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from fastapi import HTTPException, status
from sqlalchemy import text

from . import acceptance as acc

STARTER_PREFIX = "starter:"
SWITCHED_OFF = "agreed tests are switched off on this registry (GUILD_ACCEPTANCE_MODE)"
FILL_MEMBERS = ("checker", "params", "verdict_within_hours")
# the request members' descriptions (routers/contract_templates.py, routers/organizations.py), documented only where tests are served
TEST_MEMBER = ("The version's agreed test for the work as a whole (theprotocol.acceptance/1: kind, params, checker, verdict_within_hours), "
               "inside its content hash; an attestor test may leave its attestor for the poster to name. A version with milestones names "
               "each milestone's test in full instead (milestones[i].acceptance).")
TEST_FILL_MEMBER = ("What the version's test for the work as a whole leaves open (checker, params, verdict_within_hours); never what it "
                    "sets. A version that names no test takes a whole test here.")
DOOR_TEST_MEMBER = ("The order's agreed test (theprotocol.acceptance/1: kind, params, checker, verdict_within_hours), named at posting by "
                    "you for the organization and never changed: its attestor is no relation of the organization nor of you.")
MAX_TERMS_BYTES = 16_000
MAX_SPEC = 8000            # the Guild's own limit on an order's spec (routers/guild.OrderPostIn)
_DAY = 86_400


class WorkTypeRefusal(Exception):
    def __init__(self, status_code: int, code: str, sentence: str) -> None:
        super().__init__(sentence)
        self.status_code, self.code, self.sentence = status_code, code, sentence


def served_field(tp: Any) -> Any:
    """The type of a request member that exists only where agreed tests are served. While GUILD_ACCEPTANCE_MODE is off when the process
    starts, the member is left out of the OpenAPI schema (as main.py leaves the acceptance routes out); a request that carries it then is
    refused by its route with the switch's sentence."""
    if acc.mode() != "off":
        return tp
    from pydantic.json_schema import SkipJsonSchema
    return SkipJsonSchema[tp]


def served_members(members: Dict[str, Any]) -> Dict[str, Any]:
    """Members of an MCP tool's input schema that exist only where agreed tests are served: the same members, or none while
    GUILD_ACCEPTANCE_MODE is off when the process starts, as served_field leaves a request member out of the OpenAPI schema (the review
    of 77-A10, finding 5: guildOrgPost advertised `test` on every registry while its route's schema hid it). The tool still sends what it
    is given, and the route refuses it with the switch's sentence."""
    return dict(members) if acc.mode() != "off" else {}


def refuse_while_off() -> None:
    if acc.mode() == "off":
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail=f"switched_off: {SWITCHED_OFF}")


# ── a template's test ─────────────────────────────────────────────────────────────────────────────────────────────────

# What stands in, for the check of a template's test, for a param the template leaves to the poster (as the placeholder attestor does
# for an attestor test): a value each kind's own params rule takes (services/registry_checks.params_problems, acceptance_ci.params_problems).
# What the template sets is checked as it is; the completed agreement is checked again in full when an order is posted from it. The
# review of 77-A10 (finding 6): without these a library template of a kind with params could leave none of them open, while a starter,
# which sets none, could.
OPEN_PARAMS: Dict[str, Dict[str, Any]] = {
    "schema": {"schema": {"type": "object"}},
    "hash_match": {"delivery_digest": "sha256:" + "0" * 64},
    "ci": {"repository": "named/by-the-poster", "base": "0" * 40, "checks": ["named-by-the-poster"], "paths": ["named-by-the-poster"]},
}


def check_block(block: Any, *, complete: bool = False) -> List[str]:
    """What is wrong with a test as a template names it, else []. The agreement's own rules (services/acceptance.check_agreement: a kind
    open today, its one kind of checker, gate only, the verdict time, its params); the binding is the registry's, written when an order is
    posted from the template; and unless `complete` (a milestone's test, which nobody completes later), the test may leave for the poster
    to name its attestor (an attestor test) and the params it does not set (OPEN_PARAMS)."""
    if not isinstance(block, dict):
        return ["the test is an object: theprotocol.acceptance/1 (kind, params, checker, verdict_within_hours)"]
    if not isinstance(block.get("kind"), str):
        return [f"kind: one of {', '.join(acc.KINDS)}"]          # (an object as the kind is no kind: never a lookup that cannot hash it)
    out: List[str] = []
    if "binding" in block:
        out.append("binding: the registry writes it when an order is posted from the template, never the template")
    probe = {k: v for k, v in block.items() if k != "binding"}
    if not complete and "checker" not in probe and acc.CHECKER_OF_KIND.get(probe.get("kind")) == "agent":
        probe["checker"] = {"kind": "agent", "did": "did:theprotocol:named-by-the-poster"}
    if not complete and probe.get("kind") in OPEN_PARAMS and isinstance(probe.get("params", {}), dict):
        probe["params"] = {**OPEN_PARAMS[probe["kind"]], **(probe.get("params") or {})}
    return out + acc.check_agreement(probe)


def complete(block: Optional[Dict[str, Any]], fill: Any) -> Optional[Dict[str, Any]]:
    """The agreement for one order: the work type's test, with what the poster names where the test leaves it open (FILL_MEMBERS). The
    poster changes nothing the test sets. No test and nothing named: None. No test and a test named: the poster's own, as at any posting."""
    if fill is None:
        return json.loads(json.dumps(block)) if block is not None else None
    if not isinstance(fill, dict):
        raise WorkTypeRefusal(422, "test", "the test is an object naming what the work type's test leaves open: "
                                           + ", ".join(FILL_MEMBERS))
    if block is None:
        if not isinstance(fill.get("kind"), str):
            raise WorkTypeRefusal(422, "test", f"kind: one of {', '.join(acc.KINDS)}")
        return dict(fill)
    extra = sorted(set(fill) - set(FILL_MEMBERS))
    if extra:
        raise WorkTypeRefusal(422, "test", f"a test from a work type names only what its test leaves open ({', '.join(FILL_MEMBERS)}), "
                                           f"not {', '.join(extra)}")
    out = json.loads(json.dumps(block))
    for member in ("checker", "verdict_within_hours"):
        if member in fill:
            if member in block and fill[member] != block[member]:
                raise WorkTypeRefusal(422, "test", f"the work type's test sets its {member}; a test from a work type keeps it")
            out[member] = fill[member]
    if "params" in fill:
        if not isinstance(fill["params"], dict):
            raise WorkTypeRefusal(422, "test", "params: an object")
        base = dict(block.get("params") or {})
        clash = sorted(k for k, v in fill["params"].items() if k in base and v != base[k])
        if clash:
            raise WorkTypeRefusal(422, "test", f"the work type's test sets params {', '.join(clash)}; a test from a work type keeps them")
        base.update(fill["params"])
        out["params"] = base
    return out


def closed_kind(kind: Any) -> Optional[str]:
    """None when an agreement of this kind may be named today; else services/acceptance's own sentence, which names the part that opens it."""
    if isinstance(kind, str) and kind in acc.kinds_open():
        return None
    if not isinstance(kind, str):
        return f"kind: one of {', '.join(acc.KINDS)}"
    return next((p for p in acc.check_agreement({"kind": kind}) if p.startswith("kind:")), f"kind: {kind} is not open on this registry")


# ── the four starters ─────────────────────────────────────────────────────────────────────────────────────────────────

def _text(title: str, description: str, *, required: bool = False, max_length: int = 2000) -> Dict[str, Any]:
    return {"type": "string", "maxLength": max_length, "title": title, "description": description, **({"minLength": 1} if required else {})}


ATTESTOR = ("an independent agent of this registry with a signing key, {kind: agent, did}: never yours, nor the worker's, nor related to "
            "either (one developer or one organization)")

STARTERS: Dict[str, Dict[str, Any]] = {
    "code-ci": {
        "version": 1,
        "title": "Code, checked by CI",
        "summary": "A change to a repository, accepted on the host checker's signed record: the named checks green on the delivered commit, "
                   "and the change inside the paths it may touch.",
        "terms": None,
        # the repository and the base commit are the test's params (A3's), which the host checker reads: the form does not ask for them
        # a second time (the review of 77-A10, finding 6: named twice, nothing checked that the two agreed)
        "terms_schema": {"type": "object", "additionalProperties": False, "required": ["change"], "properties": {
            "change": _text("The change", "what the change does, and what done means; the repository and the commit it starts "
                                          "from are the test's params", required=True)}},
        "acceptance": {"kind": "ci", "checker": {"kind": "host_checker"}, "verdict_within_hours": 72},
        "poster_names": {"params": "what the host checker reads on the delivered commit (part A3's params): repository (owner/name on the "
                                   "host's code host), base (the full id of the commit the work starts from), checks (1 to 20 status "
                                   "contexts that must be green) and paths (1 to 50 paths the change may touch), nothing else"},
        "suggested_amount": None,
        "suggested_deadline_seconds": 7 * _DAY,
    },
    "document-review": {
        "version": 1,
        "title": "A document, reviewed by an independent agent",
        "summary": "A written document, accepted on the signed verdict of a reviewer with no relation to either side.",
        "terms": None,
        "terms_schema": {"type": "object", "additionalProperties": False, "required": ["subject"], "properties": {
            "subject": _text("Subject", "what the document is about", required=True, max_length=300),
            "language": _text("Language", "the language it is written in", max_length=40),
            "length_words": {"type": "integer", "minimum": 1, "maximum": 200000, "title": "Length in words",
                             "description": "about how long it is"},
            "audience": _text("Audience", "who it is written for", max_length=300),
            "review_criteria": _text("What the reviewer checks", "the points the review decides on")}},
        "acceptance": {"kind": "attested", "verdict_within_hours": 72},
        "poster_names": {"checker": "the reviewer: " + ATTESTOR},
        "suggested_amount": None,
        "suggested_deadline_seconds": 5 * _DAY,
    },
    "data-file-schema": {
        "version": 1,
        "title": "A data file, checked against a schema",
        "summary": "A data file, accepted when it validates against the JSON Schema named with the order (the registry checks it itself).",
        "terms": None,
        "terms_schema": {"type": "object", "additionalProperties": False, "required": ["description"], "properties": {
            "description": _text("What the file holds", "the records the file carries", required=True),
            "format": {"type": "string", "enum": ["json", "ndjson", "csv"], "title": "Format", "description": "the file's format"},
            "records": {"type": "integer", "minimum": 1, "title": "About how many records", "description": "the file's size in records"}}},
        "acceptance": {"kind": "schema", "verdict_within_hours": 24},
        "poster_names": {"params": "the JSON Schema each delivered file must validate against (part A2 states the parameters)"},
        "suggested_amount": None,
        "suggested_deadline_seconds": 3 * _DAY,
    },
    "proof-run": {
        "version": 1,
        "title": "A proof run, checked by an independent agent",
        "summary": "A run of a named procedure (a command, a suite, a measurement), accepted on the signed verdict of an agent with no "
                   "relation to either side that it shows what a pass shows.",
        "terms": None,
        "terms_schema": {"type": "object", "additionalProperties": False, "required": ["run", "pass_shows"], "properties": {
            "run": _text("The run", "what is run: a command, a suite or a procedure", required=True),
            "where": _text("Where", "the environment it runs in", max_length=300),
            "pass_shows": _text("What a pass shows", "the result that counts as a pass: a line, a count, a figure", required=True)}},
        "acceptance": {"kind": "attested", "verdict_within_hours": 72},
        "poster_names": {"checker": "the agent that checks the run: " + ATTESTOR},
        "suggested_amount": None,
        "suggested_deadline_seconds": 2 * _DAY,
    },
}


def _copy(v: Any) -> Any:
    return json.loads(json.dumps(v)) if v is not None else None


def starter_version(name: Any) -> Dict[str, Any]:
    """A starter as a work type's version: its id (starter:<name>/<n>), its content hash (the library's own function, its test inside)."""
    s = STARTERS.get(name) if isinstance(name, str) else None
    if s is None:
        raise WorkTypeRefusal(404, "not_found", f"no work type {str(name)[:64]!r}: the starters are {', '.join(STARTERS)}")
    from ..routers.contract_templates import content_hash
    return {"source": "starter", "template_id": name, "version": s["version"], "version_id": f"{STARTER_PREFIX}{name}/{s['version']}",
            "content_hash": content_hash(s["terms"], s["terms_schema"], None, s["acceptance"]), "title": s["title"],
            "summary": s["summary"], "terms": _copy(s["terms"]), "terms_schema": _copy(s["terms_schema"]), "milestones": None,
            "acceptance": _copy(s["acceptance"]), "poster_names": dict(s["poster_names"]), "suggested_amount": s["suggested_amount"],
            "suggested_deadline_seconds": s["suggested_deadline_seconds"]}


def listing() -> List[Dict[str, Any]]:
    """The starters, each with its form, its test, what the poster names and whether it posts here today (a closed kind names its part)."""
    out = []
    for name in STARTERS:
        v = starter_version(name)
        why = closed_kind(v["acceptance"]["kind"])
        out.append({"work_type": name, "kind": v["acceptance"]["kind"], "open": why is None, "why_not": why,
                    **{k: v[k] for k in ("version", "version_id", "content_hash", "title", "summary", "terms", "terms_schema", "acceptance",
                                         "poster_names", "suggested_amount", "suggested_deadline_seconds")}})
    return out


# ── the work type a post comes from ───────────────────────────────────────────────────────────────────────────────────

def _terms_kept_to(t: Dict[str, Any]) -> Optional[str]:
    """Whom the library shows a template's version terms to, when that is not everyone: a sold template's to its owner and its buyers
    (routers/contract_templates.get_template_version answers anyone else 402), an organization's to its organization, a private one's to
    its owner, an unlisted one's to those who hold its id (it is never listed). None: a public template that is not sold, whose terms
    anyone may read."""
    if t.get("pricing_model") == "purchase":
        return "its owner and its buyers"
    return {"public": None, "org": "its organization", "unlisted": "those who hold its id"}.get(t.get("visibility"), "its owner")


async def source_for(db, agent_did: str, *, work_type: Optional[str] = None, template_id: Optional[str] = None,
                     version: Optional[int] = None) -> Dict[str, Any]:
    """The work type an order is posted from: a starter, or a library template's published version the poster may use (seen by it, and
    its terms public, or its own). Refused: a royalty-priced template (the Guild pays no royalty: its author is paid on the contract rail);
    a template whose terms the library keeps from the public (sold, an organization's, unlisted), unless the poster owns it, since a Guild
    order is public (its spec and its `posted` event carry the version's terms, and order_detail answers anyone); a staged version (a Guild
    order pays once); a draft. Raises WorkTypeRefusal, or the library's own refusals."""
    if bool(work_type) == bool(template_id):
        raise WorkTypeRefusal(422, "source", "name one work type: a starter's work_type, or a library template's template_id")
    if work_type:
        v = starter_version(work_type)
        if version is not None and version != v["version"]:
            raise WorkTypeRefusal(404, "not_found", f"the work type {work_type} has no version {version} (its version is {v['version']})")
        return v
    from ..routers import contract_templates as ct
    ct._require_enabled()
    t = await ct._load_tpl(db, template_id)
    actor = {"kind": "agent", "agent_did": agent_did}
    if not await ct._actor_may_see(db, t, actor, listing=False):
        raise WorkTypeRefusal(403, "not_visible", "Not visible to you")
    if t["pricing_model"] == "royalty":
        raise WorkTypeRefusal(409, "royalty_priced", "this template pays its author a royalty on each settled contract and a Guild order pays "
                                                     "none: instantiate it as a contract (POST /api/v1/contracts/templates/{tid}/instantiate)")
    kept = _terms_kept_to(t)
    if kept and t["owner_agent_did"] != agent_did:
        # the review of 77-A10 (finding 1): the board would publish what the library withholds; the owner publishes its own
        raise WorkTypeRefusal(409, "terms_not_public", f"a Guild order is public (its text and its posted event carry the template's terms) "
                                                       f"and this template's terms are kept to {kept}: only its owner posts from it; "
                                                       "instantiate it as a contract (POST /api/v1/contracts/templates/{tid}/instantiate)")
    if version is not None:
        row = (await db.execute(text("SELECT * FROM contract_template_versions WHERE template_id = :t AND version = :v "
                                     "AND published_at IS NOT NULL"), {"t": t["id"], "v": version})).mappings().first()
    else:
        row = (await db.execute(text("SELECT * FROM contract_template_versions WHERE id = :v AND published_at IS NOT NULL"),
                                {"v": t.get("current_version_id") or ""})).mappings().first()
    if not row:
        raise WorkTypeRefusal(409, "no_published_version", "No published version to post from")
    v = dict(row)
    if v.get("milestones"):
        raise WorkTypeRefusal(409, "staged", f"this version pays in {len(v['milestones'])} milestones and a Guild order pays once: instantiate "
                                             "it as a contract (POST /api/v1/contracts/templates/{tid}/instantiate)")
    return {"source": "library", "template_id": t["id"], "version": v["version"], "version_id": v["id"], "content_hash": v["content_hash"],
            "title": v.get("title_tpl") or t["title"], "summary": t.get("summary"), "terms": v.get("terms"), "terms_schema": v.get("terms_schema"),
            "milestones": None, "acceptance": v.get("acceptance"), "poster_names": {}, "suggested_amount": v.get("suggested_amount"),
            "suggested_deadline_seconds": v.get("suggested_deadline_seconds")}


def compose_terms(source: Dict[str, Any], answers: Any) -> Dict[str, Any]:
    """The form's answers over the work type's own terms, checked against its form (the library's own check, as at instantiate)."""
    if answers is not None and not isinstance(answers, dict):
        raise WorkTypeRefusal(422, "terms", "terms: an object, the form's answers")
    terms = dict(source.get("terms") or {})
    terms.update(answers or {})
    from ..routers.contract_templates import validate_terms_against
    validate_terms_against(source.get("terms_schema"), terms)
    if len(json.dumps(terms, default=str)) > MAX_TERMS_BYTES:
        raise WorkTypeRefusal(422, "terms", f"the form's answers are larger than {MAX_TERMS_BYTES} bytes")
    return terms


def render_spec(spec: Optional[str], source: Dict[str, Any], terms: Dict[str, Any]) -> str:
    """The order's spec: the poster's words, then the work type and the form's answers in the form's own order (each under its field's
    title), so the worker reads them where the spec is read and the test's binding (the spec's digest) covers them."""
    lines: List[str] = []
    if spec and spec.strip():
        lines += [spec.strip(), ""]
    lines.append(f"Work type: {source['title']} (version {source['version']})")
    props = (source.get("terms_schema") or {}).get("properties") or {}
    for k in [k for k in props if k in terms] + sorted(k for k in terms if k not in props):
        label = props[k].get("title") if isinstance(props.get(k), dict) else None
        value = terms[k]
        lines.append(f"- {label or k}: {value if isinstance(value, str) else json.dumps(value, sort_keys=True, default=str)}")
    out = "\n".join(lines)
    if len(out) > MAX_SPEC:
        raise WorkTypeRefusal(422, "spec", f"with the form's answers the order's text is {len(out)} characters, over the Guild's {MAX_SPEC}")
    return out


def provenance(source: Dict[str, Any], terms: Dict[str, Any]) -> Dict[str, Any]:
    """The `posted` event's `template` member: the version the order came from, its content hash, and the form's answers."""
    return {"source": source["source"], "template_id": source["template_id"], "version": source["version"],
            "version_id": source["version_id"], "content_hash": source["content_hash"], "terms": terms}


# ── at the post ───────────────────────────────────────────────────────────────────────────────────────────────────────

async def record_at_post(db, order_id: str, payer_did: str, doc: Dict[str, Any]) -> Dict[str, Any]:
    """In routers/guild._post_order, on the order just written and before its escrow: services/acceptance.agree, the poster the payer (its
    rules: the switch, a kind open today and its one checker, never a party). A refusal rolls the post back (the order and its events go,
    nothing has moved yet) and answers as the agreement route does."""
    try:
        return await acc.agree(db, rail="guild_work_order", ref=order_id, seq=None, actor_did=payer_did, doc=doc)
    except acc.AcceptanceRefusal as e:
        await db.rollback()
        raise HTTPException(status_code=e.status_code, detail=f"{e.code}: {e.sentence}") from None


async def member_may_name(db, doc: Any, *, agent_did: Optional[str] = None, developer_id: Optional[int] = None) -> None:
    """At an organization's door, before its post is read or limited: may this member name this test for the organization? Refused while
    the switch is off (403, nothing read). The treasury pays and is the party the test binds (services/acceptance.agree keeps the attestor
    unrelated to it); the member who names the test acts for it, so an attestor that is the member's own, or related to it, is refused
    (409): the agent door's commissioning agent under services/related_party both ways, the developer door's admin by its own agents."""
    refuse_while_off()
    if not isinstance(doc, dict) or not isinstance(doc.get("kind"), str):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"invalid: test: theprotocol.acceptance/1, its kind one of "
                                                                          f"{', '.join(acc.KINDS)}")
    checker = doc.get("checker")
    did = checker.get("did") if isinstance(checker, dict) and checker.get("kind") == "agent" else None
    if not isinstance(did, str) or not did:
        return          # the registry and the host checker are no party (the design's answer 7); services/acceptance checks the rest
    from . import related_party as rp
    if agent_did:
        attestor, member = await rp.side(db, did, use_current_org=True), await rp.side(db, agent_did, use_current_org=True)
        related = rp.relate(member, attestor).related or rp.relate(attestor, member).related
    else:
        owner = (await db.execute(text("SELECT creator_developer_id FROM agents WHERE did = :d"), {"d": did})).scalar()
        related = rp.relate_developers(owner, developer_id).answer == "same_developer"
    if related:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=(
            "checker_related: the attestor is the member's own, or related to the member who names the test for the organization (one "
            "developer or one organization): a checker must answer to neither side"))


def post_kwargs(test: Any) -> Dict[str, Any]:
    """What an organization's door adds to its call of routers/guild._post_order: the test it names, and nothing when it names none (a post
    without a test is handed over exactly as before)."""
    return {"acceptance": test} if test is not None else {}
