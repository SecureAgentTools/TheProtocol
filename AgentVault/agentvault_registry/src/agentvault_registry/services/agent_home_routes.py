"""V0688 88-WA: which routes ask `services/agent_home`, and the short list of those that do not, each with its reason.

A route that takes a registry's word for an agent carries `@asks_agent_home("<field>", ...)` (the fields of the request that carry a DID, an
owner or a registry name; it is a statement for the route-table test and for whoever reads the route, the call itself is in the handler). A route
behind the registries' gate that names no DID, owner, peer or address, or only reads this registry's own state, stands on EXEMPT with its reason.
`tests/test_agent_home_routes_88wa.py` expands the whole app, finds every route behind the gate (and the doors named in HAND_DOORS, which have a
login of their own and no gate of ours), and fails for one that is neither marked nor listed, for a list entry whose route is gone, and for a
route that is both.

How a route asks is said by `via`, and the test checks it against the code: `require` (the handler itself calls a function of services/agent_home), `helper`
and `origin` (the handler asks through a function named in `through="<module under agentvault_registry>:<function>"`: the handler must reach that function
within three calls, and the function must reach a call into services/agent_home within three calls), `rule` (the door has a rule of its own, which is not the
function's question: `through` names the functions of that rule, the handler must reach each within three calls, and `why` says in a sentence what the rule is).

A door that also answers a registry of a partner network has a second branch the marker does not speak for: it stands in PARTNER_BRANCHES below, and the
test finds a door that asks for a partner caller and is not listed there.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, Tuple

Route = Tuple[str, str]          # (METHOD, path as the router declares it)

ATTRIBUTE = "_asks_agent_home"


def asks_agent_home(*fields: str, via: str = "require", through: Tuple[str, ...] = (), why: str = "") -> Callable[[Any], Any]:
    """Marks a route handler: it asks the function about the DIDs / registries these request fields carry. `via` says how: `require` (the handler calls
    the function itself), `helper` (it asks through the functions in `through`, which call the function), `origin` (the same, for the door that records
    an origin), `rule` (the door has a rule of its own, in the functions of `through`, and `why` says what it is). tests/test_agent_home_routes_88wa.py
    checks each claim against the code."""
    def mark(fn: Any) -> Any:
        setattr(fn, ATTRIBUTE, {"fields": tuple(fields), "via": via, "through": tuple(through), "why": why})
        return fn
    return mark


# the two doors that fire a probe for a peer (federation/ironhand-probe and admin/ironhand/probe-remote): the source is one of this registry's own canary or probe
# agents, and a registry may ask for 30 probes an hour
PROBE_RULE = ("routers.agent_mtls:probe_rate_gate", "routers.agent_mtls:probe_source_allowed")
PROBE_WHY = "the source must be one of this registry's own active canary or probe agents (a probe fires as an agent of the home that is asked), at most 30 probes an hour for one calling registry"


# the doors that carry an agent's name behind a login of their own (no gate of ours finds them): (METHOD, path) -> why
HAND_DOORS: Dict[Route, str] = {
    ("POST", "/api/v1/oauth/token/exchange"): "RFC 8693 exchange: the client logs in with its own id and secret; the agent in the subject token must live at the registry of the trust row, never here",
}

# V0688 89-AH: doors that also answer a registry of a partner network. What their marker says (`require`) is true of the branch for a registry of this
# network. The partner branch does not call services/agent_home, which refuses a partner's registry everywhere but the audit lane: its rule is a placing
# by this registry's own records and the treaty, and it is the same in every AGENT_HOME_MODE. (METHOD, path) -> (the functions of that rule, the rule)
PARTNER_BRANCHES: Dict[Route, Tuple[Tuple[str, ...], str]] = {
    ("POST", "/api/v1/federation/contract-command"): (
        ("services.contract_cross_root:speaks_for", "services.contract_cross_root:addressed_to"),
        "the actor is the contract's provider and of the caller's own trust domain, and the contract records the caller's host as the provider's home"),
    ("POST", "/api/v1/federation/guild/orders/{oid}/bid"): (
        ("services.guild_cross_root:admit_bid",),
        "bidder and payee are of the caller's own trust domain, and the bid names no agent and no organization of this registry"),
    ("POST", "/api/v1/federation/guild/orders/{oid}/submit"): (
        ("services.guild_cross_root:speaks_for",),
        "the worker is of the caller's own trust domain and is the worker the order was awarded to"),
    ("POST", "/api/v1/federation/guild/orders/{oid}/changes/stays"): (
        ("services.guild_cross_root:speaks_for",),
        "the worker is of the caller's own trust domain and is the worker the order was awarded to"),
    ("POST", "/api/v1/federation/guild/orders/{oid}/give-back"): (
        ("services.guild_cross_root:speaks_for",),
        "the worker is of the caller's own trust domain and is the worker the order was awarded to"),
    ("POST", "/api/v1/federation/guild/orders/{oid}/words/withdraw"): (
        ("services.guild_cross_root:speaks_for", "routers.guild:_brought_by_the_caller"),
        "the agent is of the caller's own trust domain, and what is taken back was brought by the caller's frame"),
    ("POST", "/api/v1/federation/guild/orders/{oid}/dispute/let-go"): (
        ("services.guild_cross_root:speaks_for",),
        "the worker is of the caller's own trust domain and is the worker the order was awarded to"),
    ("GET", "/api/v1/federation/guild/orders/{oid}"): (
        ("services.guild_cross_root:speaks_for",),
        "what only the two sides read is added for an awarded worker of the caller's own trust domain alone"),
    ("POST", "/api/v1/federation/guild/orders/{oid}/proposals"): (
        ("services.guild_cross_root:speaks_for",),
        "the worker is of the caller's own trust domain and is the worker the order was awarded to"),
    ("POST", "/api/v1/federation/guild/orders/{oid}/proposals/{n}/sign"): (
        ("services.guild_cross_root:speaks_for",),
        "the worker is of the caller's own trust domain and is the worker the order was awarded to"),
    ("POST", "/api/v1/federation/guild/orders/{oid}/proposals/{n}/decline"): (
        ("services.guild_cross_root:speaks_for",),
        "the worker is of the caller's own trust domain and is the worker the order was awarded to"),
    ("POST", "/api/v1/federation/guild/orders/{oid}/proposals/{n}/take-back"): (
        ("services.guild_cross_root:speaks_for",),
        "the worker is of the caller's own trust domain and is the worker the order was awarded to"),
    ("POST", "/api/v1/federation/guild/work-credential"): (
        ("services.guild_cross_root:speaks_for",),
        "the poster is of the caller's own trust domain, and the host's address is the one this registry holds for the caller, never the request's"),
}

# the routes behind the gate that need no answer about whose agent a DID is: (METHOD, path) -> why (filled below, one line each)
EXEMPT: Dict[Route, str] = {
    ('GET', '/api/v1/federation/registry-card/icon'):
        "serves this registry's own icon to any peer; takes no agent, owner or registry from the request",
    ('GET', '/api/v1/federation/agent-cards'):
        'serves OUR agent cards to any peer that is a peer; the DIDs are the answer, none is taken from the request',
    ('GET', '/api/v1/federation/registry-cards'):
        'serves OUR registry cards to any peer; takes no name from the request',
    ('GET', '/api/v1/federation/peers'):
        'names our peers OUT; takes none in',
    ('GET', '/api/v1/federation/sync-watermark'):
        "reads this registry's own sync state; names no agent, owner or registry",
    ('GET', '/api/v1/federation/sync-digest'):
        "reads this registry's own sync digest; names no agent, owner or registry",
    ('GET', '/api/v1/federation/sync-status'):
        "reads this registry's own sync status; names no agent, owner or registry",
    ('GET', '/api/v1/federation/health-check'):
        "a health answer; the caller's identity is optional and nothing is taken from the request",
    ('GET', '/api/v1/federation/policy-compliance'):
        "this registry's own policy state, answered by the caller's own frame check (is_parent_frame_caller)",
    ('GET', '/api/v1/federation/licence/mine'):
        'an operator reads its own licence state; the identity is the only input',
    ('GET', '/api/v1/federation/licence/refused'):
        'an operator reads which registries its network refuses; names no agent',
    ('GET', '/api/v1/federation/fx/ledger'):
        "reads whether this frame's ledger can record a movement now; names no agent",
    ('GET', '/api/v1/teg/fx/ledger'):
        "reads whether this frame's ledger can record a movement now; names no agent",
    ('GET', '/api/v1/federation/fx/parked-stats'):
        "counts of this registry's own parked routes; names no agent",
    ('GET', '/api/v1/federation/governance/open'):
        'reads the open ballots this registry hosts; names no agent',
    ('GET', '/api/v1/federation/guild/board'):
        'reads the open board (scoped by the partner rule of 87-TG); names no agent of the caller',
    ('GET', '/api/v1/federation/guild/credential-pubkey'):
        "this registry's public key for work credentials; public by purpose",
    ('GET', '/api/v1/federation/contract-courier'):
        'reads the courier state for the calling peer; names no agent',
    ('GET', '/api/v1/federation/directory/health'):
        'reads of the public directory behind a vouched certificate; names no agent',
    ('GET', '/api/v1/federation/directory/registries'):
        'reads of the public directory behind a vouched certificate; names no agent',
    ('POST', '/api/v1/federation/directory/graphql'):
        'reads of the public directory behind a vouched certificate; names no agent',
    ('GET', '/api/v1/federation/release-channel/distributions'):
        "the release lines offered to the caller's own identity; names no agent",
    ('GET', '/api/v1/federation/release-channel/distributions/{name}/index'):
        "the name of a release line, answered to the caller's own identity; names no agent or registry",
    ('POST', '/api/v1/federation/release-channel/distributions/{name}/pull-grant'):
        "the name of a release line, answered to the caller's own identity; names no agent or registry",
    ('POST', '/api/v1/federation/canary-fire'):
        "names ids of this registry's own canary paths; no DID, owner or registry from the request",
    ('POST', '/api/v1/federation/canary-refill'):
        "tops up this registry's own canary senders from its own treasury; no DID, owner or registry from the request",
    ('POST', '/internal/federation/query'):
        'a search over what this registry holds, on the internal lane; origin names are output',
    ('POST', '/api/v1/federation/operator-self/restart'):
        "the operator's own licence names the operator; it restarts itself and nothing else",
    ('GET', '/api/v1/federation/operator-self/logs'):
        "the operator's own licence names the operator; it reads its own logs and nothing else",
    ('POST', '/api/v1/federation/regulatory-certificates'):
        "a certificate is believed by the regulator's signature and this registry's own verdict on the licence (79-CDW); no agent",
    ('GET', '/api/v1/federation/regulatory-certificates/withdrawals'):
        'the same signed list as the public well-known file; names nothing',
    ('POST', '/api/v1/federation/regulatory-certificates/withdrawals'):
        "a signed list believed by the authority's keys; names no agent",
    ('POST', '/api/v1/federation/regulatory-certificates/relay'):
        "services/regulatory_certificates.relay: the subject must be an operator of THIS frame's trust domain, checked against the regulator's signature (V0679 tests)",
    ('POST', '/api/v1/federation/regulatory-certificates/relay/withdrawals'):
        "services/regulatory_certificates.relay_withdrawals: the operator must be one of this frame's own, signature checked (V0679 tests)",
    ('GET', '/api/v1/federation/regulatory-certificates/relay/withdrawals'):
        "services/regulatory_certificates.relay_withdrawals_pull: the answer is scoped to the caller's own operator (V0679 tests)",
    ('POST', '/api/v1/federation/regulatory-certificates/from-parent'):
        "services/regulatory_certificates.receive_from_parent: only this registry's own frame (is_parent_frame_caller), signature checked (V0679 tests)",
    ('POST', '/api/v1/federation/regulatory-certificates/from-parent/withdrawals'):
        "services/regulatory_certificates.receive_withdrawals_from_parent: only this registry's own frame, signature checked (V0679 tests)",
    ('GET', '/api/v1/federation/dev-card/by-agent/{agent_did}'):
        'a venue re-verifies a participant: serves the signed card of an agent homed HERE (404 for any other), a card that is public by purpose',
    ('GET', '/api/v1/federation/ironkey/issuer-authority'):
        'the issuer is an agent of THIS registry; services/xreg_issuer_authority answers only the registry the credential was shipped to, anyone else a 404 that confirms nothing',
    ('POST', '/api/v1/federation/code-passport/standing'):
        "asks about a developer of THIS registry (an agent homed here): the answer is a card signed for the asker's use, public by purpose",
    ('POST', '/api/v1/federation/declared-links'):
        "names an account (developer or organisation, unique per registry), not an agent: bind_home and 73-F3's rule stand, with their tests",
    ('POST', '/api/v1/federation/disputes/slash-request'):
        '_bind_slash_request_to_caller keeps its rule and tests (D3): the caller is the registry that issues the request; the agent it names is ours',
    ('POST', '/api/v1/federation/disputes/slash-confirmation'):
        '_bind_confirmation_to_caller keeps its rule and tests (D3): the caller is the defendant registry named; the agent is ours',
    ('POST', '/api/v1/federation/a2a/payee-notice'):
        "the caller is a peer resolved from its identity and the payee must be OURS (the notice moves nothing); 92-CN point 7",
    ('POST', '/api/v1/federation/guild/notice'):
        "the caller is the host resolved from its identity and the worker must be OURS (the notice moves nothing); the rule of the Guild's own tests",
    ('GET', '/api/v1/federation/chat/attachments/{attachment_id}'):
        'chat: a file of one of OUR residents, served to the host of the thread alone (fed.attachment_for_host binds the caller to the host)',
    ('GET', '/api/v1/federation/chat/rooms/{room_ref}/rule'):
        "chat: the room's rule for the caller's registry, to a registry that holds a seat (rooms.rule_for_peer); a registry with no seat gets 404",
    ('POST', '/api/v1/federation/chat/deliver'):
        "chat: arrives from the HOST of the thread and carries the lines of members of other registries, so the sender is not the caller's; the rule is that the caller is the host (fed.receive_delivery)",
    ('POST', '/api/v1/federation/chat/agents/mtls'):
        'chat: asks about OUR agents that hold a seat in a room the CALLER hosts (rooms.word_for_host); nothing is said of an agent without a seat',
    ('POST', '/api/v1/federation/governance/ballots'):
        "a ballot is a signed envelope: fb.receive_ballot binds its registry to the caller's trust domain and operator name and checks the caller's published keys",
    ('POST', '/api/v1/federation/mail-relay'):
        'MAIL_RELAY_CALLERS names which peers may send mail at all; the request names no agent or registry',
    ('POST', '/api/v1/federation/operators/{operator}/purge-rows'):
        "the precedent of the relay rule: the caller must be the ACTIVE frame row of the operator's trust domain (federation_operator_purge), and the operator row is of that domain",
    ('GET', '/api/v1/federation/contract-digest'):
        "scoped by the contract's own counterparty: the caller must resolve to the registry the contract names as counterparty (404 otherwise); `cid` is the only input",
    ('GET', '/api/v1/federation/contracts-for-peer'):
        "scoped by the caller's own identity: a peer receives exactly the contracts whose counterparty resolves to itself; no name is taken from the request",
    ('POST', '/api/v1/teg/fx/route-hop'):
        'the receiver lives anywhere and the origin is carried through recursive hops by frames that are not its home; it pays only what our own ledger holds (88-LN, point 11), so no agent is asked here',
    ('POST', '/api/v1/federation/sync/trigger'):
        "the one name in the body, peer_name, only narrows which of OUR OWN active peers this registry syncs with (a substring filter over our list, one trigger every 30 seconds); it names no agent and confers nothing",
}
