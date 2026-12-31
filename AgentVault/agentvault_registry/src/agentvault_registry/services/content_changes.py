"""V0667 D5 (order gwo_d238dcda72add8e05b6d657b): the fast lane. An organization changes its own CONTENT after its line's ballot and our check, without a release
(sessionlogs2026/DESIGN_2026-11-15_DISTRIBUTIONS.md section 2, item 1; the lines are services/code_distributions, decided as D1 decides them).

  the kinds      kit            a new version of one of the organization's own migration templates (its library, V0664): the whole kit's files
                 proxy_spec     a new version of the same, with proxy.yaml replaced and the rest of the latest version kept
                 policy_value   one key of the organization's settings catalog (services/org_policy.ORG_SETTING_CATALOG)
                 console_text   one text of the organization's console (organizations.settings.console_texts[key]). 91-OL: three keys, shown
                                at three places (services/org_look.TEXT_KEYS): welcome, about, work_with_us
                 branding       its tagline, accent colour and logo (organizations.settings.branding). 91-OL: the logo is a picture, read ONCE when the
                                change is proposed (from its logo_url through the outbound guard, or sent as logo_file) and kept with the change
                                (content_change_logos), so the members vote on the picture that is shown later; the apply makes it the organization's
                                hosted logo (services/org_logo) and the undo puts back the one it replaced
                 compliance_pack  V0667 D7: a regulator's rules as policy within the allowed set (services/compliance_packs), organizations.settings.compliance_packs[name]
                 Never code, never another organization's space, never anything global: a template that is not the line's organization's, a settings key the
                 catalog does not name, a target a kind does not take: refused.
  the checker    OURS, in process: the schema of the kind, the destinations rule and the credential rule of a kit (the library's own check_kit), no secret shape
                 in any text (the shapes the audit trail screens), and the size. It runs at the proposal, so a refused change is never stored and never voted
                 on, and again at the apply, on the content as it then stands. Its verdict is kept on the record.
  the ballot     the line's: its deciders (code_distributions.deciders), its quorum and pass rule snapshotted at the open, one vote per developer through an
                 agent, closed at the end of the window or early once every current decider has voted
  the apply      on a pass, to the organization's OWN space on the governing registry, with the before and after on the record. A kit takes a new unpublished
                 version of its template (publishing stays the library's own step); a setting takes its key. Paused line: nothing closes and nothing applies.
  the undo       one step, by the line's deciders or a platform admin, restoring exactly what the apply replaced; refused (409) when the content has been
                 changed by anything else since, so it never overwrites a later change
  the authority  written on the governing registry only (services/code_authority): every write of the store and every step refuses elsewhere, as the code rail does

Reads are the organization's: its members (not only deciders) and platform admins read its changes; nobody else.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import secrets
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple
from urllib.parse import urlparse

from .code_changes import CodeChangeRefusal, ballot_days

KINDS = ("kit", "proxy_spec", "policy_value", "console_text", "branding", "compliance_pack")
STATES = ("balloting", "failed", "apply_failed", "applied", "undone", "withdrawn")
KIT_KINDS = ("kit", "proxy_spec")
MAX_BYTES = {"kit": 256 * 1024, "proxy_spec": 256 * 1024}        # every other kind: 64 KiB
DEFAULT_MAX_BYTES = 64 * 1024
TEXT_MAX = 600
TAGLINE_MAX = 200
LOGO_URL_MAX = 500
KEY_RE = re.compile(r"^[a-z][a-z0-9_.-]{1,59}$")
HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
BRANDING_FIELDS = ("tagline", "accent_color", "logo_url")
LOGO_FILE = "logo_file"                    # 91-OL: a proposal may carry the picture itself (base64); it is read at the proposal and never stored in the content
LOGO_DIGEST = "logo_sha256"                # 91-OL: what the stored content says of its picture; the registry writes it, a proposer never does
LOOK_KINDS = ("branding", "console_text")    # 91-OL: an organization's look; an administrator's undo of one names its reason and lasts (decision 6)

# 91-OL3: the parts of a look change, which the registry takes back one by one: a branding change has those it set, a text change has its text
LOOK_PARTS = ("logo", "tagline", "accent_color", "text")
PART_WORDS = {"logo": "the logo", "tagline": "the tagline", "accent_color": "the colour", "text": "the text"}
_PART_KEYS = {"logo": ("logo_url", LOGO_DIGEST), "tagline": ("tagline",), "accent_color": ("accent_color",)}     # a branding part's keys in the settings


def look_parts(kind: Any, content: Any) -> List[str]:
    """The parts a look change set, in LOOK_PARTS' order; none for any other kind."""
    if kind == "console_text":
        return ["text"]
    if kind != "branding" or not isinstance(content, dict):
        return []
    return [p for p in ("logo", "tagline", "accent_color") if (LOGO_DIGEST if p == "logo" else p) in content]


def part_keys(kind: Any, content: Any) -> Dict[str, str]:
    """91-OL3, rule 4: what is refused for the organization once the registry took a part back: a tagline's or a text's words in the folded copy
    without white space (the same words wherever they stand), a picture by its digest. A colour is taken back and never refused afterwards."""
    from . import org_look
    c = content if isinstance(content, dict) else {}
    out: Dict[str, str] = {}
    if kind == "console_text" and org_look.folded_words(c.get("text")):
        out["text"] = "words:" + org_look.folded_words(c.get("text"))
    if kind == "branding":
        if org_look.folded_words(c.get("tagline")):
            out["tagline"] = "words:" + org_look.folded_words(c.get("tagline"))
        if isinstance(c.get(LOGO_DIGEST), str) and c.get(LOGO_DIGEST):
            out["logo"] = "picture:" + c[LOGO_DIGEST]
    return out


def _taken_back_sentence(part: Optional[str], take: Dict[str, Any]) -> str:
    """The registry's sentence for what it took back: one part ("the tagline"), or the whole change ("this")."""
    reason = str(take.get("reason") or "").strip()
    what = PART_WORDS.get(part or "", "this")
    return f"The registry took {what} back on {str(take.get('at') or '')[:10]}. Reason: {reason}" + ("" if reason.endswith((".", "!", "?")) else ".")


BRANDING_TARGET = "branding"
CONSOLE_TEXTS = "console_texts"            # organizations.settings.console_texts: {key: text}
BRANDING = "branding"                      # organizations.settings.branding: {tagline, accent_color, logo_url}
COMPLIANCE_PACKS = "compliance_packs"      # V0667 D7: organizations.settings.compliance_packs: {name: rules}


APPLY_CLAIM_STALE = dt.timedelta(seconds=120)    # a claim nobody finished (its reader died between the claim and the record) is taken over after this


class ContentRefused(CodeChangeRefusal):
    """Our checker's refusal: 422, the code checker_refused, one sentence naming the rule and the field (never a value) and the reasons it carries."""

    def __init__(self, sentence: str, reasons: Optional[List[str]] = None) -> None:
        super().__init__(422, "checker_refused", sentence)
        self.reasons = list(reasons or [sentence])


def _bytes(content: Any) -> int:
    return len(json.dumps(content, ensure_ascii=False, sort_keys=True).encode("utf-8"))


def _strings(node: Any, at: str = "") -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    if isinstance(node, str):
        out.append((at or "content", node))
    elif isinstance(node, dict):
        for k, v in node.items():
            out.extend(_strings(v, f"{at}.{k}" if at else str(k)))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            out.extend(_strings(v, f"{at}[{i}]"))
    return out


def secret_shape_at(content: Any) -> Optional[str]:
    """The path of the first string in `content` that holds a credential SHAPE (a private key, a JWT, a prefixed key or token, an otpauth link), or None.
    The shapes are the audit trail's own (mcp/audit_sanitizer): one list of what a secret looks like."""
    from ..mcp.audit_sanitizer import _SECRET_SHAPES
    for path, text in _strings(content):
        if any(rx.search(text) for rx in _SECRET_SHAPES):
            return path
    return None


def _fields(content: Dict[str, Any], allowed: Sequence[str]) -> None:
    extra = sorted(k for k in content if k not in allowed)
    if extra:
        raise ContentRefused(f"unknown field {extra[0]!r}: this kind takes {', '.join(allowed)} (field)")


def _https_url(url: str) -> bool:
    if len(url) > LOGO_URL_MAX:
        return False
    p = urlparse(url)
    return p.scheme == "https" and bool(p.hostname) and not p.username and not p.password


def check_content(kind: str, target: Any, content: Any, *, org_id: str, template: Optional[Dict[str, Any]] = None,
                  latest_files: Optional[Dict[str, str]] = None, logo: Optional[bytes] = None, other_orgs: Sequence[str] = (),
                  org_name: Optional[str] = None) -> Dict[str, Any]:
    """OUR checker. Returns the verdict {"ok": True, "kind", "target", "rules", "bytes", "after"[, "files"]} for a change that passes, ContentRefused for one that does
    not. `template` (a library row) and `latest_files` (its latest version's files) are what the caller read for a kit or a proxy spec. `logo` is the picture a
    branding change names by its digest (91-OL): judged as an upload is, and it must be the picture the digest names; the verdict then holds "logo" (its
    digest, size and type) and "logo_bytes" (the picture, for the apply; never stored on the record). 91-OL, decision 5: a tagline, a colour and a text
    are read by the look's rules (services/org_look), the same the pages show by; `other_orgs` are the names of the other organizations this registry
    lists, which a tagline or a text may not name; `org_name` is the organization's own, which it may write."""
    if kind not in KINDS:
        raise ContentRefused(f"the kind is one of {', '.join(KINDS)} (kind)")
    if not isinstance(target, str) or not target.strip() or len(target) > 200:
        raise ContentRefused("name the target, 1 to 200 characters (target)")
    if not isinstance(content, dict):
        raise ContentRefused("the content is an object (content)")
    size = _bytes(content)
    cap = MAX_BYTES.get(kind, DEFAULT_MAX_BYTES)
    if size > cap:
        raise ContentRefused(f"the change is over {cap // 1024} KiB (size)")
    where = secret_shape_at(content)
    if where:
        raise ContentRefused(f"a secret is written out at {where}: a credential never travels in a content change (secret)")
    verdict: Dict[str, Any] = {"ok": True, "kind": kind, "target": target, "bytes": size}
    if kind in KIT_KINDS:
        from . import workflow_templates as wt
        if template is None:
            raise ContentRefused("no such template: name one of the organization's own library (template)")
        if template.get("source_org_id") != org_id:
            raise ContentRefused("the template is not one of the organization's own library: a change touches the organization's own space only (own)")
        if kind == "kit":
            _fields(content, ("files",))
            files = content.get("files")
        else:
            _fields(content, ("proxy_yaml",))
            proxy = content.get("proxy_yaml")
            if not isinstance(proxy, str) or not proxy.strip():
                raise ContentRefused("proxy_yaml is the text of the new proxy.yaml (proxy_yaml)")
            if not latest_files:
                raise ContentRefused("the template has no version to change (template)")
            files = {**latest_files, "proxy.yaml": proxy}
        try:
            wt.check_kit(files)
        except wt.KitRefused as e:
            raise ContentRefused(f"the kit is refused: {e.sentence} (schema)", [e.sentence])
        verdict.update(rules=["schema", "destinations", "secrets", "size"], files=files, after=None)
        return verdict
    if kind == "policy_value":
        from . import org_policy
        _fields(content, ("value",))
        if "value" not in content:
            raise ContentRefused("name the value (value)")
        entries = {str(e["key"]): e for e in org_policy.ORG_SETTING_CATALOG}
        if target not in entries:
            raise ContentRefused(f"{target!r} is not an organization setting the fast lane changes: only the keys of the organization's settings catalog (target)")
        if entries[target].get("owner_only"):
            # 90-SM: a setting that only the owner may change is not changed by a vote of the administrators
            raise ContentRefused(f"{target!r} is set by the organization's owner, a person, in the organization's settings: a vote does not change it (target)")
        head, _, tail = target.partition(".")
        patch = {head: {tail: content["value"]}} if tail else {head: content["value"]}
        ok, why = org_policy.validate_org_settings_patch(patch)
        if not ok:
            raise ContentRefused(f"{target}: {why} (schema)", [why])
        verdict.update(rules=["schema", "secrets", "size"], after=content["value"])
        return verdict
    if kind == "console_text":
        _fields(content, ("text",))
        if not KEY_RE.match(target):
            raise ContentRefused("a console text's key is lowercase letters, digits, '.', '_' and '-', 2 to 60 characters, starting with a letter (key)")
        text = content.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > TEXT_MAX:
            raise ContentRefused(f"the text is 1 to {TEXT_MAX} characters (text)")
        from . import org_look
        why = org_look.text_problem(target, text, own_names=org_look.own_names(), other_orgs=other_orgs, org_name=org_name)
        if why:
            raise ContentRefused(why)
        verdict.update(rules=["schema", "look", "secrets", "size"], after=text)
        return verdict
    if kind == "compliance_pack":
        from . import compliance_packs
        try:
            rules = compliance_packs.check_pack(target, content)
        except compliance_packs.PackRefused as e:
            raise ContentRefused(f"{e.sentence}", [e.sentence])
        verdict.update(rules=["allowed_set", "secrets", "size"], after=rules)
        return verdict
    # branding
    if target != BRANDING_TARGET:
        raise ContentRefused(f"the target of a branding change is {BRANDING_TARGET!r} (target)")
    _fields(content, BRANDING_FIELDS + (LOGO_DIGEST,))
    if not content:
        raise ContentRefused("a branding change names a tagline, an accent_color or a logo_url (branding)")
    from . import org_look
    if "tagline" in content:
        why = org_look.tagline_problem(content.get("tagline"), own_names=org_look.own_names(), other_orgs=other_orgs, org_name=org_name)
        if why:
            raise ContentRefused(why)
    if "accent_color" in content:
        why = org_look.color_problem(content.get("accent_color"))
        if why:
            raise ContentRefused(why)
    logo_url = content.get("logo_url")
    if "logo_url" in content and not (isinstance(logo_url, str) and _https_url(logo_url)):
        raise ContentRefused(f"the logo_url is an https address with no login in it, at most {LOGO_URL_MAX} characters (logo_url)")
    if LOGO_DIGEST in content:
        from . import org_logo
        if logo is None:
            raise ContentRefused("the logo's picture is missing: it is read when the change is proposed (logo)")
        try:
            content_type, digest = org_logo.judge(logo)
        except org_logo.LogoRefused as e:
            raise ContentRefused(f"{e.sentence} (logo)", [e.sentence])
        if digest != content.get(LOGO_DIGEST):
            raise ContentRefused("the logo's picture is not the one this change was proposed with (logo)")
        verdict.update(logo={"sha256": digest, "size": len(logo), "content_type": content_type}, logo_bytes=logo)
    verdict.update(rules=["schema", "look", "secrets", "size"], after=dict(content))
    return verdict


def _logo_proposed(content: Dict[str, Any]) -> bool:
    return isinstance(content, dict) and LOGO_DIGEST in content


def _iso(v: Any) -> Any:
    return v.isoformat() if isinstance(v, dt.datetime) else v


def _org_line(org_id: str) -> Dict[str, Any]:
    """91-OL2: the "line" of a look change that names none: its organization decides it, by the rule a new line starts with (its owners and admins,
    QUORUM_DEFAULT, "simple", no deciding team). Never stored; it has no id, no slug and is never paused."""
    from . import code_distributions as cd
    return {"id": None, "slug": None, "title": None, "organization_id": org_id, "decider_team_id": None, "quorum_percent": cd.QUORUM_DEFAULT,
            "pass_rule": "simple", "state": "active", "base_release": None}


def _line_free(row: Dict[str, Any]) -> bool:
    """91-OL2: a look change of an organization without a line: it asks neither for the registry that governs code nor for CODE_DISTRIBUTIONS_ENABLED."""
    return not row.get("code_distribution_id") and row.get("kind") in LOOK_KINDS


def _line_active(dist: Dict[str, Any], step: str) -> None:
    if dist.get("state") != "active":
        raise CodeChangeRefusal(409, "line_paused", f"the platform paused this line ({dist.get('paused_reason')}): it takes no {step} until it is resumed")


class ContentChangeFlow:
    """The steps of a content change. Actors as in CodeChangeFlow: an agent's {did, developer_id}, a platform admin {developer_id, admin: True}."""

    def __init__(self, store: Any) -> None:
        self.s = store

    async def _governing(self) -> None:
        """Only the registry that governs code writes a line's change (V0667). 91-OL2: a look change without a line is its organization's own, on its
        own registry, and asks for none: the store decides it by the scope the flow set where it read the change (_row, propose)."""
        gate = getattr(self.s, "check_governing", None)
        if gate is not None:
            res = gate()
            if hasattr(res, "__await__"):
                await res

    def _scope(self, line_free: bool) -> None:
        """91-OL2: the store asks the governing registry at every write by default; only here, once the flow has read the change, it is told otherwise."""
        if hasattr(self.s, "line_free"):
            self.s.line_free = line_free

    async def _row(self, cid: str) -> Dict[str, Any]:
        """The change, and the gates its line asks for: a line's change answers 404 while CODE_DISTRIBUTIONS_ENABLED is off (as the lines do); a look
        change without a line asks for neither the switch nor the governing registry (91-OL2)."""
        from . import code_distributions as cd
        row = await self.s.get(cid)
        if row is None:
            raise CodeChangeRefusal(404, "not_found", "no content change with that id")
        free = _line_free(row)
        if not free:
            cd.require_enabled()
        self._scope(free)
        return row

    async def _line(self, row: Dict[str, Any]) -> Dict[str, Any]:
        if not row.get("code_distribution_id"):
            return _org_line(row["organization_id"])
        dist = await self.s.distribution(row["code_distribution_id"])
        if dist is None:
            raise CodeChangeRefusal(404, "not_found", "the change's code distribution is gone")
        return dist

    async def _readable(self, actor: Dict[str, Any], row: Dict[str, Any]) -> None:
        """The organization's members (not only deciders) and platform admins read a change; for anyone else it does not exist."""
        if actor.get("admin"):
            return
        if actor.get("developer_id") in await self.s.org_members(row["organization_id"]):
            return
        raise CodeChangeRefusal(404, "not_found", "no content change with that id")

    async def _checked(self, kind: str, target: Any, content: Any, org_id: str, logo: Optional[bytes] = None) -> Dict[str, Any]:
        template = latest = None
        if kind in KIT_KINDS and isinstance(target, str):
            template = await self.s.template(target)
            if template is not None and kind == "proxy_spec":
                latest = await self.s.latest_files(target)
        name, others = None, []
        if kind in ("branding", "console_text"):
            name, others = await self.s.look_names(org_id)      # 91-OL: its own name it may write; another organization this registry lists it may not
        return check_content(kind, target, content, org_id=org_id, template=template, latest_files=latest, logo=logo, other_orgs=others,
                             org_name=name)

    async def _not_taken_back(self, org_id: str, kind: Any, content: Any) -> None:
        """91-OL3, rules 4 and 5: a part the registry took back from this organization does not come back, asked at the proposal and again when the
        vote has passed. The refusal names the part, the day and the reason (taken_back), so the console says it in its reader's language."""
        keys = part_keys(kind, content)
        if not keys:
            return
        taken = await self.s.taken_parts(org_id)
        for part, key in keys.items():
            take = taken.get(key)
            if take:
                refusal = ContentRefused(_taken_back_sentence(take.get("part"), take))
                refusal.taken_back = {"at": str(take.get("at") or "")[:10], "reason": str(take.get("reason") or "").strip(), "part": take.get("part")}
                raise refusal

    async def _read_logo(self, content: Any) -> Tuple[Any, Optional[bytes]]:
        """91-OL, decision 1: a branding change's picture is read here, once, before the checker: from logo_file (base64, nothing is fetched) or from
        logo_url through the outbound guard. Returns the content as it is stored (logo_file gone, the picture's digest in its place) and the picture.
        A picture that cannot be read refuses the proposal with one sentence; nothing is written."""
        if not isinstance(content, dict) or not (LOGO_FILE in content or "logo_url" in content):
            if isinstance(content, dict) and LOGO_DIGEST in content:
                raise ContentRefused(f"unknown field {LOGO_DIGEST!r}: the registry writes it when it has read the picture (field)")
            return content, None
        from . import org_logo
        if LOGO_DIGEST in content:
            raise ContentRefused(f"unknown field {LOGO_DIGEST!r}: the registry writes it when it has read the picture (field)")
        if LOGO_FILE in content and "logo_url" in content:
            raise ContentRefused("name the logo once: a logo_url or a logo_file, not both (logo)")
        if LOGO_FILE in content:
            raw = _decoded(content.get(LOGO_FILE), org_logo.MAX_BYTES)
        else:
            url = content.get("logo_url")
            if not (isinstance(url, str) and _https_url(url)):
                raise ContentRefused(f"the logo_url is an https address with no login in it, at most {LOGO_URL_MAX} characters (logo_url)")
            try:
                raw = await self.s.fetch_logo(url)
            except org_logo.LogoRefused as e:
                raise ContentRefused(e.sentence, [e.sentence])
        try:
            _, digest = org_logo.judge(raw)
        except org_logo.LogoRefused as e:
            raise ContentRefused(f"{e.sentence} (logo)", [e.sentence])
        stored = {k: v for k, v in content.items() if k != LOGO_FILE}
        stored[LOGO_DIGEST] = digest
        return stored, raw

    # ── propose ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
    async def propose(self, actor: Dict[str, Any], body: Dict[str, Any]) -> Dict[str, Any]:
        from . import code_distributions as cd
        org_only = str(body.get("organization_id") or "").strip()
        if org_only and body.get("code_distribution"):
            raise CodeChangeRefusal(422, "line_or_organization", "name the line (code_distribution) or the organization (organization_id), not both")
        if org_only and body.get("kind") in LOOK_KINDS:
            # 91-OL2: a look change without a line is the organization's own: no governing registry, no switch, its owners and admins decide
            self._scope(True)
            dist = _org_line(org_only)
            role = (await self.s.org_members(org_only)).get(actor.get("developer_id"))
            if role not in cd.ORG_PROPOSING_ROLES:
                raise CodeChangeRefusal(403, "not_org_member", "a member of the organization proposes its look (not a guest)")
        else:
            # every other kind, and a look change into a line, as before: the governing registry (services/code_authority), the switch, the line
            self._scope(False)
            await self._governing()
            cd.require_enabled()
            dist = await self.s.distribution_by_slug(str(body.get("code_distribution") or ""))
            if not dist:
                raise CodeChangeRefusal(404, "not_found", "no code distribution with that name")
            _line_active(dist, "proposal")
            role = (await self.s.org_members(dist["organization_id"])).get(actor.get("developer_id"))
            if role not in cd.ORG_PROPOSING_ROLES:
                raise CodeChangeRefusal(403, "not_org_member", "a member of the line's organization proposes into it (not a guest)")
        title = str(body.get("title") or "").strip()
        if not title or len(title) > 160:
            raise CodeChangeRefusal(422, "title", "a title of 1 to 160 characters")
        problem = str(body.get("problem") or "").strip()
        if not problem or len(problem) > 6000:
            raise CodeChangeRefusal(422, "problem", "the problem, in 1 to 6000 characters")
        room = str(body.get("room_id") or "").strip() or None
        if room is not None:
            why = await self.s.room_refusal(room, actor.get("did"), dist["organization_id"])         # V0667 D5b: the room rule of a code change's card
            if why:
                raise CodeChangeRefusal(422, "room", why)
        kind, target, content = body.get("kind"), body.get("target"), body.get("content")
        logo = None
        if kind == "branding":
            content, logo = await self._read_logo(content)          # 91-OL: the picture is read now, once; a refusal writes nothing
        verdict = await self._checked(str(kind), target, content, dist["organization_id"], logo)    # a refusal here writes nothing and opens no ballot
        await self._not_taken_back(dist["organization_id"], kind, content)     # 91-OL3: what the registry took back does not come back
        verdict.pop("files", None)
        logo_meta = verdict.get("logo")
        verdict.pop("logo_bytes", None)
        now = self.s.now()
        cid = "ct_" + secrets.token_hex(12)
        await self.s.insert({
            "id": cid, "code_distribution_id": dist["id"], "organization_id": dist["organization_id"], "kind": kind, "target": target, "title": title,
            "problem": problem, "content": content, "checker": {**verdict, "at": _iso(now)}, "state": "balloting",
            "proposer_did": actor.get("did"), "proposer_developer_id": actor.get("developer_id"), "announce_conversation_id": room,
            "ballot_rule": cd.rule_of(dist), "ballot_ends": now + dt.timedelta(days=ballot_days()), "ballot_result": None,
            "before": None, "after": None, "applied_at": None, "apply_error": None, "undone": None, "created_at": now, "updated_at": now},
            **({"logo": {**logo_meta, "data": logo}} if logo is not None and logo_meta else {}))
        return await self.view(actor, cid)

    # ── the ballot ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
    async def _synced(self, row: Dict[str, Any]) -> Dict[str, Any]:
        """The ballot closes at its end, or early once EVERY current decider has voted; a pass applies. A paused line closes and applies nothing. A registry that
        does not govern only READS: the record is shown as it stands."""
        from . import code_distributions as cd
        if row["state"] != "balloting":
            return row
        dist = await self._line(row)
        if dist.get("state") != "active":
            return row
        now = self.s.now()
        ends = row.get("ballot_ends")
        if isinstance(ends, dt.datetime) and ends.tzinfo is None:
            ends = ends.replace(tzinfo=dt.timezone.utc)
        votes = await self.s.votes(row["id"])
        rule = row.get("ballot_rule") or cd.rule_of(dist)
        who, why = await cd.deciders(self.s, dist, rule)
        at_end = isinstance(ends, dt.datetime) and now >= ends
        if not (at_end or cd.everyone_voted(votes, who)):
            return row
        res = cd.tally(rule, votes, who, why)
        res.update(closed_at=_iso(now), early=not at_end)
        try:
            if res["status"] != "PASSED":
                await self.s.update(row["id"], state="failed", ballot_result=res, updated_at=now)
            else:
                # V0667 follow-up: a passed ballot is applied by ONE reader. Every write announces the change's room card and the card's refresh reads the change through this
                # same sync, so the request that cast the closing vote and that refresh both met a passed ballot that was still `balloting` and both applied: the second one read the
                # first one's value as its `before` and wrote it last, so the undo restored nothing. The claim is one compare-and-set; the loser shows the record as it stands.
                if not await self.s.claim_apply(row["id"], res, now, APPLY_CLAIM_STALE):
                    return await self._row(row["id"])
                await self._apply(row["id"])
        except CodeChangeRefusal as r:
            if r.code != "code_change_not_governed_here":
                raise
            return row
        return await self._row(row["id"])

    async def _apply(self, cid: str) -> None:
        """Write the passed change to the organization's own space, with its before and after; the checker runs again on the content as it now stands."""
        row = await self._row(cid)
        now = self.s.now()
        try:
            logo = await self.s.change_logo(cid, "proposed") if _logo_proposed(row["content"]) else None
            verdict = await self._checked(row["kind"], row["target"], row["content"], row["organization_id"], (logo or {}).get("data"))
            await self._not_taken_back(row["organization_id"], row["kind"], row["content"])    # 91-OL3, rule 5: asked again when the vote has passed
            if logo is None:
                before, after = await self.s.apply(row["organization_id"], row["kind"], row["target"], row["content"], verdict, row["title"])
            else:
                before, after = await self.s.apply(row["organization_id"], row["kind"], row["target"], row["content"], verdict, row["title"], change_id=cid)
        except ContentRefused as e:
            # 91-OL3, rule 6: the take-back that refused it is kept with it, so the console says the sentence in its reader's language and form of day
            refused = {"taken_back": {"refused": e.taken_back}} if isinstance(getattr(e, "taken_back", None), dict) else {}
            await self.s.update(cid, state="apply_failed", apply_error=e.sentence[:500], applied_at=None, updated_at=now, **refused)
            return
        except CodeChangeRefusal as e:
            if e.code == "code_change_not_governed_here":
                raise
            await self.s.update(cid, state="apply_failed", apply_error=e.sentence[:500], applied_at=None, updated_at=now)
            return
        await self.s.update(cid, state="applied", before=before, after=after, applied_at=now, apply_error=None, updated_at=now)

    async def vote(self, actor: Dict[str, Any], cid: str, body: Dict[str, Any]) -> Dict[str, Any]:
        from . import code_distributions as cd
        row = await self._row(cid)
        await self._governing()
        row = await self._synced(row)
        dist = await self._line(row)
        _line_active(dist, "vote")
        if row["state"] != "balloting":
            raise CodeChangeRefusal(409, "wrong_state", f"the ballot is not open (this change is {row['state']})")
        vote = body.get("vote")
        if not isinstance(vote, bool):
            raise CodeChangeRefusal(422, "vote", "the vote is true (for) or false (against)")
        dev = actor.get("developer_id")
        who, why = await cd.deciders(self.s, dist, row.get("ballot_rule"))
        if dev not in who:
            raise CodeChangeRefusal(403, "not_a_decider", why or ("only the line's deciders vote (its organization's owners and admins and its deciding team's leads)"
                                                                  if row.get("code_distribution_id") else "only the organization's owners and admins vote on its look"))
        if any(v["developer_id"] == dev for v in await self.s.votes(cid)):
            raise CodeChangeRefusal(409, "already_voted", "this developer has voted on this change (a vote is not changed)")
        await self.s.add_vote({"content_change_id": cid, "developer_id": dev, "vote": vote, "agent_did": actor.get("did"), "cast_at": self.s.now()})
        return await self.view(actor, cid)

    async def withdraw(self, actor: Dict[str, Any], cid: str, body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        row = await self._row(cid)
        await self._governing()
        if not actor.get("admin") and actor.get("developer_id") != row["proposer_developer_id"]:
            raise CodeChangeRefusal(403, "not_the_proposer", "the proposer (or a platform admin) withdraws a change")
        if row["state"] != "balloting":
            raise CodeChangeRefusal(409, "wrong_state", f"only a change in its ballot is withdrawn (this one is {row['state']})")
        await self.s.update(cid, state="withdrawn", undone={"by": actor.get("developer_id"), "at": _iso(self.s.now()), "reason": str((body or {}).get("reason") or "")[:500]},
                            updated_at=self.s.now())
        return await self.view(actor, cid)

    async def undo(self, actor: Dict[str, Any], cid: str, body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """One step: restore exactly what the apply replaced. By the line's deciders or a platform admin; refused when the content was changed since."""
        from . import code_distributions as cd
        row = await self._row(cid)
        await self._governing()
        dist = await self._line(row)
        who, why = await cd.deciders(self.s, dist, row.get("ballot_rule"))
        if not actor.get("admin") and actor.get("developer_id") not in who:
            raise CodeChangeRefusal(403, "not_a_decider", why or "the line's deciders (or a platform admin) undo an applied change")
        if row["state"] != "applied":
            raise CodeChangeRefusal(409, "wrong_state", f"only an applied change is undone (this one is {row['state']})")
        # 91-OL, decision 6: an administrator who is not one of the line's deciders takes a look change back with a reason the organization reads.
        # 91-OL3: part by part (`parts`, none named = every part not yet taken back); a part that still shows what this change put there goes back to
        # what stood before it, a newer value stays, and nothing on top blocks it; the parts are refused for the organization from then on.
        lasting = bool(actor.get("admin")) and actor.get("developer_id") not in who and row["kind"] in LOOK_KINDS
        reason = str((body or {}).get("reason") or "")
        if lasting and not reason.strip():
            raise CodeChangeRefusal(422, "reason_needed", "an administrator takes a look change back with a reason the organization reads (reason)")
        named = (body or {}).get("parts")
        if named not in (None, []) and not lasting:
            raise CodeChangeRefusal(422, "parts", "the registry takes back a part of a look; the line's deciders undo the whole change (parts)")
        refused = set((await self.s.taken_parts(row["organization_id"])).keys())     # 91-OL3, rule 3: what the registry took back is not put back
        now = self.s.now()
        if not lasting:
            await self.s.undo(row["organization_id"], row["kind"], row["target"], row.get("before"), row.get("after"), change_id=cid, refused=refused)
            await self.s.update(cid, state="undone", undone={"by": actor.get("developer_id"), "at": _iso(now), "reason": reason[:500]}, updated_at=now)
            return await self.view(actor, cid)
        every = look_parts(row["kind"], row.get("content"))
        held = row.get("taken_back") if isinstance(row.get("taken_back"), dict) else {}
        gone = [p for p in held.get("parts") or [] if p in every]
        if named in (None, []):
            named = [p for p in every if p not in gone]
        if not isinstance(named, list) or any(p not in every for p in named):
            raise CodeChangeRefusal(422, "parts", f"a part of this change is one of {', '.join(every)} (parts)")
        again = [p for p in named if p in gone]
        if again:
            raise CodeChangeRefusal(422, "parts", f"{PART_WORDS[again[0]]} is already taken back (parts)")
        named = [p for p in every if p in named]
        keys = {p: k for p, k in part_keys(row["kind"], row.get("content")).items() if p in named}
        after = await self.s.take_back(row["organization_id"], row["kind"], row["target"], row.get("before"), row.get("after"), named, change_id=cid,
                                       refused=refused | set(keys.values()))
        take = {"by": actor.get("developer_id"), "at": _iso(now), "reason": reason.strip()[:500], "parts": named, "keys": keys}
        held = {"parts": [p for p in every if p in gone or p in named], "takes": list(held.get("takes") or []) + [take]}
        if len(held["parts"]) == len(every):        # every part is gone: the change is undone, and `undone` names the parts
            await self.s.update(cid, state="undone", taken_back=held, after=after, updated_at=now,
                                undone={"by": take["by"], "at": take["at"], "reason": take["reason"], "admin": True, "parts": held["parts"]})
        else:                                       # it stays applied and says which part is gone
            await self.s.update(cid, taken_back=held, after=after, updated_at=now)
        return await self.view(actor, cid)

    # ── reads ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
    async def view(self, actor: Dict[str, Any], cid: str) -> Dict[str, Any]:
        from . import code_distributions as cd
        row = await self._row(cid)
        await self._readable(actor, row)
        row = await self._synced(row)
        dist = await self._line(row)
        votes = await self.s.votes(cid)
        who, why = await cd.deciders(self.s, dist, row.get("ballot_rule"))
        out = {k: _iso(v) for k, v in row.items()}
        mine = next((v for v in votes if v["developer_id"] == actor.get("developer_id")), None)
        org_id = row["organization_id"]     # 91-OL2: whose change it is, by name, for every change (the administrators' queue)
        out["organization"] = {"id": org_id, "name": (await self.s.organization_names([org_id])).get(org_id)}
        out["code_distribution"] = None if dist["id"] is None else {     # 91-OL2: a look change without a line names none
            "id": dist["id"], "slug": dist["slug"], "title": dist["title"], "state": dist["state"], "release_name": f"{dist['base_release']}_{dist['slug']}"}
        out["ballot"] = {"rule": row.get("ballot_rule"), "ends": _iso(row.get("ballot_ends")), "result": row.get("ballot_result"), "deciders": len(who),
                         "cast": len(votes), "my_vote": None if mine is None else ("FOR" if mine["vote"] else "AGAINST"),
                         "can_vote": row["state"] == "balloting" and actor.get("developer_id") in who and mine is None}
        out["can_undo"] = row["state"] == "applied" and (bool(actor.get("admin")) or actor.get("developer_id") in who)
        # 91-OL: the picture the members vote on, readable by whoever reads the change (GET /content-changes/{cid}/logo)
        out["logo"] = f"/api/v1/content-changes/{cid}/logo" if _logo_proposed(row.get("content")) else None
        # 91-OL, decision 9: where a look change is shown, and since when (until when, once it was undone)
        out["shown"] = None
        if row["kind"] in LOOK_KINDS and row["state"] in ("applied", "undone") and row.get("applied_at"):
            from . import org_look
            u = row.get("undone") if isinstance(row.get("undone"), dict) else {}
            out["shown"] = {"places": org_look.places(row["kind"], row["target"]), "since": _iso(row["applied_at"]), "until": u.get("at")}
        # 91-OL3: the parts this change set, and what the registry took back of them (the refused keys stay inside)
        out["parts"] = look_parts(row["kind"], row.get("content"))
        tb = row.get("taken_back") if isinstance(row.get("taken_back"), dict) else None
        out["refused_by"] = tb["refused"] if tb and isinstance(tb.get("refused"), dict) else None    # the take-back that refused it after its vote
        out["taken_back"] = None if not tb or not tb.get("takes") else {"parts": list(tb.get("parts") or []), "takes": [
            {k: t.get(k) for k in ("by", "at", "reason", "parts")} for t in (tb.get("takes") or []) if isinstance(t, dict)]}
        return out

    async def logo(self, actor: Dict[str, Any], cid: str) -> Dict[str, Any]:
        """The picture a change was proposed with, to whoever reads the change (its organization's members and platform admins)."""
        row = await self._row(cid)
        await self._readable(actor, row)
        pic = await self.s.change_logo(cid, "proposed") if _logo_proposed(row.get("content")) else None
        if pic is None:
            raise CodeChangeRefusal(404, "not_found", "this change has no picture")
        return pic

    async def list(self, actor: Dict[str, Any], *, slug: Optional[str] = None, state: Optional[str] = None, kind: Optional[str] = None,
                   organization_id: Optional[str] = None, limit: int = 50) -> Dict[str, Any]:
        """A member's changes: those of the organizations they are an active member of. A platform admin's inbox: every organization's (the filters narrow).
        91-OL2: while CODE_DISTRIBUTIONS_ENABLED is off only the look changes without a line are listed, and a line asked for answers 404 as the lines do."""
        from . import code_distributions as cd
        if state is not None and state not in STATES:
            raise CodeChangeRefusal(422, "state", f"the state is one of {', '.join(STATES)}")
        if kind is not None and kind not in KINDS:
            raise CodeChangeRefusal(422, "kind", f"the kind is one of {', '.join(KINDS)}")
        orgs: Optional[Set[str]] = None
        if not actor.get("admin"):
            orgs = set(await self.s.orgs_of(actor.get("developer_id")))
            if organization_id is not None and organization_id not in orgs:
                return {"content_changes": []}
        dist_id = None
        if slug is not None:
            cd.require_enabled()
            dist = await self.s.distribution_by_slug(slug)
            if not dist:
                raise CodeChangeRefusal(404, "not_found", "no code distribution with that name")
            if orgs is not None and dist["organization_id"] not in orgs:
                return {"content_changes": []}
            dist_id = dist["id"]
        rows = await self.s.list(orgs, organization_id, dist_id, state, kind, limit, line_free_only=not cd.enabled())
        return {"content_changes": [await self.view(actor, r["id"]) for r in rows]}


SWEEP_AT_MOST = 20     # 91-OL2: the ended ballots one round of the sweep reads
SWEEPER = {"admin": True, "developer_id": None}


async def close_ended(session_factory: Any, *, lines: bool, limit: int = SWEEP_AT_MOST) -> int:
    """91-OL2: a vote whose time is over is counted even when nobody reads the change. The changes still balloting whose end has passed,
    oldest end first, at most `limit` a round, each read in its own session through the reader's own path (view as an administrator), which
    closes and applies as a reader does. `lines`: a line's change is read too (where the lines are on and this registry governs code); a
    paused line's are left out, as a reader closes nothing there. One that cannot be read is logged and the rest go on. Returns how many closed."""
    import logging
    log = logging.getLogger(__name__)
    async with session_factory() as db:
        ids = await DbStore(db).ended_ballots(lines=lines, limit=limit)
    closed = 0
    for cid in ids:
        try:
            async with session_factory() as db:
                out = await ContentChangeFlow(store_for(db)).view(SWEEPER, cid)
            closed += int(out.get("state") != "balloting")
        except Exception:  # noqa: BLE001 (one change that cannot be read never stops the round)
            log.warning("[content-changes] sweep: change %s was not closed", cid, exc_info=True)
    return closed


# ── the store on the registry database ───────────────────────────────────────────────────────────────────────────────────────────────────────────
class DbStore:
    """ContentChangeFlow's store on the registry database. Every write asks the governing registry first (check_governing); the organization helpers are the
    code-change store's own (one answer to who is a member, who decides, who is in good standing)."""

    def __init__(self, db: Any, agent: Any = None) -> None:
        from .code_changes import DbStore as CodeDbStore
        self.db, self.agent = db, agent
        self._base = CodeDbStore(db, agent)
        self.line_free = False          # 91-OL2: set by the flow when the change it read is a look change without a line

    # delegated to the code-change store: one answer to who is a member, who decides, who is in good standing, and which registry governs
    async def check_governing(self) -> None:
        if self.line_free:
            return
        await self._base.check_governing()

    async def ended_ballots(self, *, lines: bool, limit: int) -> List[str]:
        """91-OL2: the changes still balloting whose end has passed (close_ended), oldest end first; with `lines` a line's change on an
        active line too, else only those without a line."""
        from sqlalchemy import or_, select
        from .. import models
        C, D = models.ContentChange, models.CodeDistribution
        q = select(C.id).outerjoin(D, D.id == C.code_distribution_id).where(C.state == "balloting", C.ballot_ends <= self.now())
        q = q.where(or_(C.code_distribution_id.is_(None), D.state == "active") if lines else C.code_distribution_id.is_(None))
        return [str(i) for i in (await self.db.execute(q.order_by(C.ballot_ends, C.id).limit(max(1, int(limit))))).scalars().all()]

    def now(self) -> dt.datetime:
        return self._base.now()

    async def distribution(self, did: str) -> Optional[Dict[str, Any]]:
        return await self._base.distribution(did)

    async def distribution_by_slug(self, slug: str) -> Optional[Dict[str, Any]]:
        return await self._base.distribution_by_slug(slug)

    async def org_members(self, org_id: str) -> Dict[int, str]:
        return await self._base.org_members(org_id)

    async def team(self, team_id: str) -> Optional[Dict[str, Any]]:
        return await self._base.team(team_id)

    async def team_leads(self, team_id: str) -> Set[int]:
        return await self._base.team_leads(team_id)

    async def developers_in_good_standing(self, ids: Sequence[int]) -> Set[int]:
        return await self._base.developers_in_good_standing(ids)

    async def organization_names(self, ids: Sequence[str]) -> Dict[str, str]:
        return await self._base.organization_names(ids)

    async def room_refusal(self, room_id: str, proposer_did: Optional[str], organization_id: str) -> Optional[str]:
        return await self._base.room_refusal(room_id, proposer_did, organization_id)

    async def _announce(self, cid: str) -> None:
        """V0667 D5b: after a write that committed, the change's room card is refreshed (a change with no room: nothing)."""
        from sqlalchemy import select
        from .. import models
        from . import content_change_card
        try:
            room = (await self.db.execute(select(models.ContentChange.announce_conversation_id).where(models.ContentChange.id == cid))).scalar()
            await self.db.commit()                  # end the read: the caller's session stays as it was
        except Exception:  # noqa: BLE001 — the card is a display of the change, which is recorded
            return
        if room:
            content_change_card.refresh_soon(cid)

    async def orgs_of(self, developer_id: Optional[int]) -> List[str]:
        if developer_id is None:
            return []
        from sqlalchemy import select
        from .. import models
        M = models.OrganizationMember
        return list((await self.db.execute(select(M.organization_id).where(M.developer_id == developer_id, M.is_active.is_(True)))).scalars().all())

    # the records
    @staticmethod
    def _dict(o: Any) -> Dict[str, Any]:
        return {c.name: getattr(o, c.name) for c in o.__table__.columns}

    async def get(self, cid: str) -> Optional[Dict[str, Any]]:
        from .. import models
        obj = await self.db.get(models.ContentChange, cid)
        if obj is not None:
            await self.db.refresh(obj)
        return self._dict(obj) if obj is not None else None

    async def insert(self, row: Dict[str, Any], *, logo: Optional[Dict[str, Any]] = None) -> None:
        """The record, and a look change's picture with it in the same transaction (91-OL): a change never stands without the picture it names."""
        await self.check_governing()
        from .. import models
        self.db.add(models.ContentChange(**row))
        if logo is not None:
            await self.db.flush()
            self.db.add(models.ContentChangeLogo(change_id=row["id"], part="proposed", content_type=logo["content_type"], data=logo["data"],
                                                 sha256=logo["sha256"], size=logo["size"]))
        await self.db.commit()
        if row.get("announce_conversation_id"):
            await self._announce(str(row["id"]))

    async def claim_apply(self, cid: str, ballot_result: Dict[str, Any], now: dt.datetime, stale: dt.timedelta) -> bool:
        """Win the right to apply a passed ballot: ONE compare-and-set on the row (still `balloting`, and no claim, or one older than `stale`). The claim writes the ballot's result and
        stamps `applied_at` (the record's own time replaces it when the apply finishes, and a failed apply clears it). True for the one caller that won."""
        await self.check_governing()
        from sqlalchemy import or_, update
        from .. import models
        C = models.ContentChange
        res = await self.db.execute(update(C).where(C.id == cid, C.state == "balloting", or_(C.applied_at.is_(None), C.applied_at < now - stale))
                                    .values(ballot_result=ballot_result, applied_at=now, updated_at=now).returning(C.id))
        won = res.first() is not None
        await self.db.commit()
        if won:
            await self._announce(cid)
        return won

    async def update(self, cid: str, **fields: Any) -> None:
        await self.check_governing()
        from sqlalchemy import update
        from .. import models
        await self.db.execute(update(models.ContentChange).where(models.ContentChange.id == cid).values(**fields))
        await self.db.commit()
        await self._announce(cid)

    async def votes(self, cid: str) -> List[Dict[str, Any]]:
        from sqlalchemy import select
        from .. import models
        V = models.ContentChangeVote
        rows = (await self.db.execute(select(V).where(V.content_change_id == cid).order_by(V.cast_at))).scalars().all()
        return [{"developer_id": r.developer_id, "vote": bool(r.vote), "agent_did": r.agent_did, "cast_at": r.cast_at} for r in rows]

    async def add_vote(self, row: Dict[str, Any]) -> None:
        await self.check_governing()
        from .. import models
        self.db.add(models.ContentChangeVote(**row))
        await self.db.commit()
        await self._announce(row["content_change_id"])

    async def list(self, orgs: Optional[Set[str]], organization_id: Optional[str], dist_id: Optional[str], state: Optional[str], kind: Optional[str],
                   limit: int, *, line_free_only: bool = False) -> List[Dict[str, Any]]:
        from sqlalchemy import select
        from .. import models
        C = models.ContentChange
        q = select(C)
        if line_free_only:          # 91-OL2: the lines are off: only the look changes that name none
            q = q.where(C.code_distribution_id.is_(None))
        if orgs is not None:
            q = q.where(C.organization_id.in_(sorted(orgs)))
        if organization_id is not None:
            q = q.where(C.organization_id == organization_id)
        if dist_id is not None:
            q = q.where(C.code_distribution_id == dist_id)
        if state is not None:
            q = q.where(C.state == state)
        if kind is not None:
            q = q.where(C.kind == kind)
        rows = (await self.db.execute(q.order_by(C.created_at.desc(), C.id.desc()).limit(max(1, min(int(limit), 200))))).scalars().all()
        return [self._dict(r) for r in rows]

    # 91-OL: what an administrator took back from this organization (decision 6), by the content's digest; the newest one when there are two
    async def taken_parts(self, org_id: str) -> Dict[str, Dict[str, Any]]:
        """91-OL3: every key the registry took back from this organization (rule 4), with the take that did it ({at, reason, part}); the newest
        take when a key was taken twice. Another organization's take-backs bind nobody here."""
        from sqlalchemy import select
        from .. import models
        C = models.ContentChange
        rows = (await self.db.execute(select(C.taken_back).where(C.organization_id == str(org_id), C.kind.in_(LOOK_KINDS),
                                                                 C.taken_back.isnot(None)))).scalars().all()
        takes = sorted((t for tb in rows if isinstance(tb, dict) for t in (tb.get("takes") or []) if isinstance(t, dict)), key=lambda t: str(t.get("at") or ""))
        out: Dict[str, Dict[str, Any]] = {}
        for t in takes:
            for part, key in (t.get("keys") or {}).items():
                out[str(key)] = {"at": t.get("at"), "reason": t.get("reason"), "part": part}
        return out

    # 91-OL: the organization's own name (its look may write it) and the names of the other organizations this registry lists (it may not take one)
    async def look_names(self, org_id: str) -> Tuple[Optional[str], List[str]]:
        from sqlalchemy import text
        from .org_policy import sql_listed_public
        own = (await self.db.execute(text("SELECT name FROM organizations WHERE id = :o"), {"o": str(org_id)})).scalar()
        rows = (await self.db.execute(text("SELECT o.name FROM organizations o WHERE o.is_active = TRUE AND o.id <> :o AND "
                                           + sql_listed_public("o")), {"o": str(org_id)})).all()
        return (str(own) if own else None), [str(r[0]) for r in rows if r[0]]

    async def fetch_logo(self, url: str) -> bytes:
        """The proposal has read the line and the members: the session gives its connection back before the host answers (up to
        org_logo.FETCH_TOTAL_SEC), and the next read takes one again, as the chat's waiting read does (routers/websocket._release_ws_session)."""
        from . import org_logo
        try:
            await self.db.close()       # ends the read transaction and returns the connection; the session takes a new one when it reads again
        except Exception:  # noqa: BLE001  a dead connection has nothing left to give back
            pass
        return await org_logo.fetch_proposed(url)

    async def change_logo(self, cid: str, part: str) -> Optional[Dict[str, Any]]:
        from sqlalchemy import select
        from .. import models
        L = models.ContentChangeLogo
        row = (await self.db.execute(select(L).where(L.change_id == cid, L.part == part))).scalar_one_or_none()
        if row is None:
            return None
        return {"content_type": row.content_type, "data": bytes(row.data), "sha256": row.sha256, "size": int(row.size)}

    async def _keep_logo(self, cid: str, part: str, pic: Dict[str, Any]) -> None:
        await self.check_governing()
        from sqlalchemy import delete
        from .. import models
        L = models.ContentChangeLogo
        await self.db.execute(delete(L).where(L.change_id == cid, L.part == part))
        self.db.add(L(change_id=cid, part=part, content_type=pic["content_type"], data=pic["data"], sha256=pic["sha256"], size=pic["size"]))

    # the organization's own space
    async def template(self, tid: str) -> Optional[Dict[str, Any]]:
        from . import workflow_templates as wt
        return await wt.DbStore(self.db).template(tid)

    async def latest_files(self, tid: str) -> Optional[Dict[str, str]]:
        from . import workflow_templates as wt
        versions = await wt.DbStore(self.db).template_versions(tid)
        return versions[-1]["files"] if versions else None

    async def _settings(self, org_id: str) -> Dict[str, Any]:
        from .. import models
        org = await self.db.get(models.Organization, org_id)
        if org is None:
            raise CodeChangeRefusal(404, "not_found", "the organization is gone")
        await self.db.refresh(org)
        return json.loads(json.dumps(org.settings or {}))

    async def _set_settings(self, org_id: str, settings: Dict[str, Any]) -> None:
        from sqlalchemy import update
        from .. import models
        await self.db.execute(update(models.Organization).where(models.Organization.id == org_id).values(settings=settings))
        await self.db.commit()

    @staticmethod
    def _path(kind: str, target: str) -> List[str]:
        if kind == "policy_value":
            return target.split(".")
        if kind == "console_text":
            return [CONSOLE_TEXTS, target]
        if kind == "compliance_pack":
            return [COMPLIANCE_PACKS, target]
        return [BRANDING]

    @staticmethod
    def _get(doc: Dict[str, Any], path: List[str]) -> Any:
        cur: Any = doc
        for p in path:
            if not isinstance(cur, dict) or p not in cur:
                return None
            cur = cur[p]
        return cur

    @staticmethod
    def _put(doc: Dict[str, Any], path: List[str], value: Any) -> None:
        """Set the value at `path` (a missing parent is made); None takes the key away, and a parent the removal leaves empty goes with it, so an undo leaves the
        settings as they were before the apply made the parent."""
        chain = [doc]
        for p in path[:-1]:
            nxt = chain[-1].get(p)
            if not isinstance(nxt, dict):
                if value is None:
                    return
                nxt = chain[-1][p] = {}
            chain.append(nxt)
        if value is not None:
            chain[-1][path[-1]] = value
            return
        chain[-1].pop(path[-1], None)
        for depth in range(len(chain) - 1, 0, -1):
            if chain[depth]:
                break
            chain[depth - 1].pop(path[depth - 1], None)

    async def apply(self, org_id: str, kind: str, target: str, content: Dict[str, Any], verdict: Dict[str, Any], title: str, *,
                    change_id: Optional[str] = None) -> Tuple[Dict[str, Any], Any]:
        """Write the content to the organization's own space; returns (before, after) as the record keeps them. A look change with a picture (91-OL)
        makes it the organization's hosted logo through the upload's own function, keeps the logo it replaces as the change's 'before', and moves
        the agents' cards, in the one transaction that writes the settings."""
        await self.check_governing()
        if kind in KIT_KINDS:
            from . import workflow_templates as wt
            store = wt.DbStore(self.db)
            tpl = await store.template(target)
            if tpl is None or tpl.get("source_org_id") != org_id:
                raise CodeChangeRefusal(409, "not_own_template", "the template is not one of the organization's own library")
            versions = await store.template_versions(target)
            n = max((v["version"] for v in versions), default=0) + 1
            files = verdict["files"]
            manifest = wt.check_kit(files)
            row = {"id": "wtpv_" + secrets.token_hex(10), "template_id": target, "version": n, "manifest": manifest, "files": files,
                   "content_hash": wt.content_hash(manifest, files), "changelog": f"fast lane: {title}"[:500], "published_at": None, "created_at": self.now()}
            await store.insert_version(row)
            await store.update_template(target, updated_at=self.now())
            return ({"latest_version": n - 1}, {"version": n, "version_id": row["id"], "content_hash": row["content_hash"]})
        settings = await self._settings(org_id)
        was = json.loads(json.dumps(settings))
        path = self._path(kind, target)
        before = self._get(settings, path)
        new = ({**(before if isinstance(before, dict) else {}), **content} if kind == "branding" else content["text"] if kind == "console_text"
               else verdict["after"] if kind == "compliance_pack" else content["value"])
        self._put(settings, path, new)
        await self._touch_if_residency_tightened(org_id, kind, was, settings)
        pic = verdict.get("logo_bytes") if kind == "branding" else None
        if pic is not None:
            from . import org_logo
            meta = verdict["logo"]
            shown = await org_logo.current(self.db, org_id)
            if shown is not None:
                await self._keep_logo(str(change_id), "before", shown)
            await org_logo.write(self.db, org_id, pic, meta["content_type"], meta["sha256"])
            await self._set_settings(org_id, settings)
            return ({"value": before, "logo": shown["sha256"] if shown else None}, {"value": new, "logo": meta["sha256"]})
        await self._set_settings(org_id, settings)
        return ({"value": before}, {"value": new})

    async def _touch_if_residency_tightened(self, org_id: str, kind: str, was: Dict[str, Any], now: Dict[str, Any]) -> None:
        """V0674 74-RT (73-P5b's finding; CLAUDE.md §ENFPROP: touch the card at every flip): the card feed is incremental, so a peer outside the
        regions keeps the full copies it pulled until each card changes. When a pack write makes the organization's residency start to apply or
        narrow (pack_rules.residency_tightened: enforced rules only), its native cards move on this write's own transaction (_set_settings commits),
        and the peer's next pull carries the tombstones. Widening and shadow touch nothing."""
        if kind != "compliance_pack":
            return
        from . import pack_rules
        from .org_mark import touch_org_cards_no_commit
        if pack_rules.residency_tightened(was, now):
            await touch_org_cards_no_commit(self.db, org_id)

    @staticmethod
    def _unrefused(kind: str, value: Any, refused: Set[str], earlier_logo: Optional[str]) -> Tuple[Any, bool]:
        """91-OL3, rule 3: what stood before, without what the registry took back since (its place stays empty). Returns the value to put back and
        whether the earlier picture may come back."""
        from . import org_look
        if kind == "console_text":
            return (None if isinstance(value, str) and "words:" + org_look.folded_words(value) in refused else value), True
        if kind != "branding" or not isinstance(value, dict):
            return value, True
        value = dict(value)
        if isinstance(value.get("tagline"), str) and "words:" + org_look.folded_words(value["tagline"]) in refused:
            value.pop("tagline", None)
        picture = not (earlier_logo and "picture:" + earlier_logo in refused)
        if not picture:
            for k in _PART_KEYS["logo"]:
                value.pop(k, None)
        return (value or None), picture

    async def take_back(self, org_id: str, kind: str, target: str, before: Optional[Dict[str, Any]], after: Optional[Dict[str, Any]], parts: List[str], *,
                        change_id: Optional[str] = None, refused: Set[str] = frozenset()) -> Dict[str, Any]:
        """91-OL3, rule 2: the registry's take-back of some parts of a look change. A part that still shows what this change put there goes back to what
        stood before it (rule 3: never to what the registry took back; the place is empty then); a part that shows something newer stays, and nothing on
        top blocks the act, a logo uploaded by hand neither. Returns the change's `after` as it now stands, so the organization's own undo stays strict."""
        await self.check_governing()
        settings = await self._settings(org_id)
        path = self._path(kind, target)
        after = json.loads(json.dumps(after or {}))
        mine, prev = after.get("value"), (before or {}).get("value")
        if kind == "console_text":
            if "text" in parts and mine is not None and self._get(settings, path) == mine:
                back, _ = self._unrefused(kind, prev, refused, None)
                self._put(settings, path, back)
                after["value"] = back
        elif kind == "branding":
            mine = dict(mine) if isinstance(mine, dict) else {}
            prev_ok, picture_ok = self._unrefused(kind, prev, refused, (before or {}).get("logo"))
            prev_ok = prev_ok if isinstance(prev_ok, dict) else {}
            cur = self._get(settings, path)
            cur = dict(cur) if isinstance(cur, dict) else {}
            for part in parts:
                for k in _PART_KEYS.get(part, ()):
                    if k in mine and cur.get(k) == mine.get(k):
                        if k in prev_ok:
                            cur[k] = mine[k] = prev_ok[k]
                        else:
                            cur.pop(k, None)
                            mine.pop(k, None)
            if "logo" in parts and after.get("logo"):
                from . import org_logo
                shown = await org_logo.current(self.db, org_id)
                if shown is not None and shown["sha256"] == after["logo"]:
                    earlier = (before or {}).get("logo")
                    pic = await self.change_logo(str(change_id), "before") if (earlier and picture_ok and change_id) else None
                    if pic is not None and pic["sha256"] == earlier:
                        await org_logo.write(self.db, org_id, pic["data"], pic["content_type"], pic["sha256"])
                        after["logo"] = earlier
                    else:
                        await org_logo.remove(self.db, org_id)
                        after["logo"] = None
            self._put(settings, path, cur or None)
            after["value"] = mine or None
        await self._set_settings(org_id, settings)
        return after

    async def undo(self, org_id: str, kind: str, target: str, before: Optional[Dict[str, Any]], after: Optional[Dict[str, Any]], *,
                   change_id: Optional[str] = None, refused: Set[str] = frozenset()) -> None:
        await self.check_governing()
        if kind in KIT_KINDS:
            from sqlalchemy import text
            vid = (after or {}).get("version_id")
            rows = (await self.db.execute(text("SELECT version, published_at FROM workflow_template_versions WHERE id = :v AND template_id = :t"),
                                          {"v": vid, "t": target})).mappings().all()
            latest = (await self.db.execute(text("SELECT max(version) FROM workflow_template_versions WHERE template_id = :t"), {"t": target})).scalar()
            if not rows:
                raise CodeChangeRefusal(409, "changed_since", "the version this change made is gone: there is nothing to undo")
            if rows[0]["published_at"] is not None:
                raise CodeChangeRefusal(409, "changed_since", "the version this change made has been published since: it is not taken back")
            if latest != rows[0]["version"]:
                raise CodeChangeRefusal(409, "changed_since", "a newer version of the template exists: this change's version is not the latest, so it is not taken back")
            await self.db.execute(text("DELETE FROM workflow_template_versions WHERE id = :v"), {"v": vid})
            await self.db.commit()
            return
        settings = await self._settings(org_id)
        was = json.loads(json.dumps(settings))
        path = self._path(kind, target)
        if self._get(settings, path) != (after or {}).get("value"):
            raise CodeChangeRefusal(409, "changed_since", "the content has been changed by something else since this change: it is not overwritten")
        made = (after or {}).get("logo") if kind == "branding" else None
        if made:
            # 91-OL, decision 2: the logo comes back only while the one shown is this change's; a newer upload or a later look is never overwritten
            from . import org_logo
            shown = await org_logo.current(self.db, org_id)
            if shown is None or shown["sha256"] != made:
                raise CodeChangeRefusal(409, "changed_since", "the logo shown now is not this change's: it is not taken back")
            earlier = (before or {}).get("logo")
            if earlier and "picture:" + earlier not in refused:
                pic = await self.change_logo(str(change_id), "before") if change_id else None
                if pic is None or pic["sha256"] != earlier:
                    raise CodeChangeRefusal(409, "changed_since", "the logo this change replaced is not kept: it is not taken back")
                await org_logo.write(self.db, org_id, pic["data"], pic["content_type"], pic["sha256"])
            else:                   # none stood before, or the registry took that one back (91-OL3, rule 3): no logo
                await org_logo.remove(self.db, org_id)
        back, _ = self._unrefused(kind, (before or {}).get("value"), refused, (before or {}).get("logo"))
        self._put(settings, path, back)
        await self._touch_if_residency_tightened(org_id, kind, was, settings)       # V0674 74-RT: an undo can narrow too
        await self._set_settings(org_id, settings)


def _decoded(value: Any, cap: int) -> bytes:
    """A logo_file: the picture's bytes in base64 (an optional data: prefix is taken off). Refused with one sentence when it is not base64 or is too
    long before it is decoded."""
    import base64
    import binascii
    if not isinstance(value, str) or not value.strip():
        raise ContentRefused("the logo_file is the picture in base64 (logo_file)")
    if len(value) > 2 * (cap * 4 // 3 + 8):
        raise ContentRefused(f"the logo_file is over {cap // 1024} KB (logo_file)")
    text = value.strip()
    if text.startswith("data:") and "," in text:
        text = text.split(",", 1)[1]
    text = "".join(text.split())        # base64 on a command line breaks its lines: white space is no part of it
    if len(text) > cap * 4 // 3 + 8:
        raise ContentRefused(f"the logo_file is over {cap // 1024} KB (logo_file)")
    try:
        return base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        raise ContentRefused("the logo_file is the picture in base64 (logo_file)")


def store_for(db: Any, agent: Any = None) -> DbStore:
    return DbStore(db, agent)
