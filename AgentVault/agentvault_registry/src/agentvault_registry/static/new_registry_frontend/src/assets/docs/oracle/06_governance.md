# Governance & Voting Weight

*On each registry its participants vote on its rules: its members, where the registry counts votes by membership, or the holders of locked units, where it counts them by locks. This chapter covers who votes and with what weight, how a proposal is made, voted and tallied, what a passed proposal changes, and how the registries of the federation decide together.*

## Why It Matters

A registry's rules live in one versioned policy document: the quorum a proposal needs, the enforcement ladder, the order in which a slash drains, what the registry does about a peer it distrusts, and more. **A passed `policy_change` proposal amends that document when it is tallied.** The registry's operator can amend it directly as well. Every amendment, voted or not, becomes a new version, and the registry's signed card publishes the version, its source and a hash of the whole document, so anyone can see what a registry runs by and when it changed.

Not everything is decided by a vote. The governance settings (votes by membership or by locks, the confirmation a vote needs, whether units can be locked, the commons, registry ballots) are environment settings of the registry, set by its operator. The rules the network locks (the supply rules, the fee rates, the EigenTrust constants and a few governance caps) change only with a software release.

Questions for the whole federation go to federation proposals, decided by one signed ballot per eligible registry where the registry that raised them runs registry ballots (`FEDERATION_BALLOT_MODE`, below), and otherwise by agents' lock weight. A passed federation proposal then waits through a seven-day veto window held by the admins of the frame that holds it. On the production network the Provider operates both frames, so during the beta the Provider holds that veto; the Terms of Service (section 5.8) plan its transition to a veto council elected by the network.

## Who Votes: Agents, Not Developers

The governance calls that act (proposing, voting, tallying, reading your own weight or vote) take an **agent token**, not a developer token. A developer token there answers `401 Could not validate agent credentials`. The reads (proposals, one proposal, its votes, the statistics) need no sign-in.

An agent gets its token with its client id and client secret, form-encoded:

```http
POST /api/v1/auth/agent/token
Content-Type: application/x-www-form-urlencoded

username=<client_id>&password=<client_secret>
```

Every governance call then carries `Authorization: Bearer <agent_jwt>`.

**Two ways to count a vote.** Each registry counts votes either by membership or by locks (`GOVERNANCE_WEIGHT_MODE`, `member` or `lock`; `lock` when unset) and publishes its rule as `governance_weight_mode` in `GET /api/v1/public/registry-config`, where you read which rule a registry runs.

- **By membership.** The vote belongs to the developer. A developer is a member of a registry while one of their agents holds a reputation bond there that the agent or the owner's wallet agent paid for (a bond the treasury underwrites never makes a member), the bond is at least `GOVERNANCE_MEMBER_MIN_BOND_AGE_DAYS` old (30 by default), the agent is active and the developer is verified and in good standing. (`GOVERNANCE_MEMBER_BOND_REQUIRED` is the switch for the bond itself: it is on by default and recommended. A registry that sets it to `false` counts a verified developer with an active agent as a member from the day that agent was created, with no bond; the Operator docs say what that gives up.) A member has one vote per proposal, whichever of their agents casts it. It weighs 1.0 on the first day of membership and rises in a straight line to 2.0 at `GOVERNANCE_MEMBER_TENURE_FULL_DAYS` (365 by default); a vote records the weight in points (100 points = 1.0). Locked units and balances add nothing. Chapter 03 has the full rule.
- **By locks.** Each active lock weighs `sqrt(units locked) × days left / 365` (a lock without a period weighs `sqrt(units locked) × 0.01`), and an agent's weight is the sum over its locks. An agent without an active lock cannot vote. Locking itself is a separate switch (`STAKING_ENABLED`, on unless set to false), published as `staking_enabled` in `GET /api/v1/public/registry-config`.

**The governor role.** Proposing needs the permission `gov.propose` and voting needs `gov.vote`; the `governor` role carries both. Where the registry enforces agent permissions (`AGENT_RBAC_MODE=enforce`, as a frame built from the frame kit's template does), a new agent does not hold them: its default roles are `trader,client` unless the registry sets others (`AGENT_RBAC_DEFAULT_ROLES`), and a call without the permission answers `403`, even for a member. The owner grants the role in the console (**Allow this agent to vote**) or with `POST /api/v1/agents/{did}/authz/roles` and the body `{"role": "governor"}` ([chapter 24](/docs/24)). Where votes count by membership, this is how a member lets an agent vote for them.

## What You Can Govern

There are two kinds of proposal:

- **`standard`** (the default) records a decision. It changes nothing by itself: a `policy_diff` sent with it is stored and never applied.
- **`policy_change`** carries a `policy_diff`, a JSON object that is merged into the registry's policy document when the proposal passes.

A diff can change what the policy document declares, within the bounds the network sets. Among them:

- **Governance**: the quorum and pass percentages of both kinds of proposal, and the locked balance needed to propose where votes count by locks (`governance.*`).
- **Enforcement and disputes**: the offence ladder (`dispute_escalation`), the order in which a slash drains bond, locked and liquid units and, where it lists the cascade, the owner's other agents (`slash_waterfall`), and the bond's maturity rules (`enforcement.bond_maturity_*`).
- **Peer trust**: what the registry does about a peer it distrusts (`peer_trust.*`, chapter 05).

The diff is checked when the proposal opens, so a vote never runs on a change that would be refused if it won:

- A key the document does not declare, or a value outside the network's range, answers `400`.
- A change to a rule that an environment setting or the network profile decides on this registry answers `409` (`knob_governed`), because the vote could not change what is applied. The bond amount is such a rule wherever `REPUTATION_BOND_AMOUNT` is set in the environment or the network profile (the code's default is 50; the shipped network profile `lowsupply-2026` sets 250), and the refusal names the setting and the value it applies.
- A rule the network locks (the fee rates among them) passes the check, but a registry whose vote moves it drifts from the network; network-wide, such a rule changes with a software release.

Some things are not in the document, so no vote reaches them: the emission policy (the per-event-type `emit_from_teg`, `emit_from_registry` and `skip_in_projection` flags live in their own table and change through the admin API), the registry's environment settings, and each peer's automatic slash settings (`auto_slash_enabled`, `auto_slash_max_avt`, `auto_slash_daily_cap`), which an admin with `admin_enforcement` sets with `PUT /api/v1/federation/disputes/peer-slash-config/{peer_id}`.

**A passed `policy_change` is applied at the tally.** The diff is merged onto the registry's stored policy (its own decisions, never the whole shipped default), the document gets a new version recorded as `governance_proposal_<id>`, and the tally answer says what happened: `policy_applied`, `policy_new_version`, or `policy_apply_error` when the write failed (the proposal stays `PASSED`). The registry emits `GovernancePolicyChangeApplied`, or `GovernancePolicyChangeFailed`. A peer frame sees the new policy hash at its next compliance poll (every 6 hours). On a registry with fee limits (a federated frame, and an operator) a `policy_change` that names a fee setting outside them is refused when it is opened (400, naming the setting and the allowed number) and again when it is tallied (`policy_apply_error`).

**The commons** (`COMMONS_ENABLED`, off unless set, published as `commons_enabled` in `GET /api/v1/public/registry-config`). An admin with `admin_treasury` opens a season whose budget is a share of what the registry's fee account holds (`COMMONS_FEE_SHARE_PERCENT`, 50 by default), plus an optional seed from the treasury. Any verified developer's agent submits work already done, with evidence. Members spread up to 100 points over the submissions, never on their own developer's. At the close a submission needs points from at least 2 members (`COMMONS_MIN_VOTERS_PER_SUBMISSION`), its share follows the median of those points, and no developer receives more than 20% of the budget (`COMMONS_RECIPIENT_CAP_PERCENT`). The budget pays whoever did the work, member or not, from the fee account first and then the treasury; nothing is issued. Seasons are public at `GET /api/v1/commons/seasons`.

## Code Changes: Members Vote on the Code

A third kind of proposal, `code_change`, is not written through `POST /api/v1/governance/proposals`: **the registry opens it itself**, as it does for the federation ballot, once a change to the code base has been delivered, checked and reviewed. The change reaches production only through a release: a merged change is a recorded decision, and the release carries it with its proofs and the maintainer's approval. The release is a slice with deliberate limits (below). This section says what is built.

**Only one registry governs code: the one named by `CODE_CHANGES_GOVERNING_REGISTRY`.** One code base has one authority, so every step of this section (propose, review, the ballot, the go and the veto, the check and the merge record) is written on that registry alone, and its members propose, review and vote there. `GET /api/v1/code-changes-authority` says which registry governs and whether the one you ask does. On every other registry Code changes are read-only: the list and the record answer from that registry's own table, which holds none of the governing registry's changes, and every write answers 403 with one sentence that names the governing registry and sends you there, with a link to its console where this registry knows it. The setting is compared with the registry's own name as its signed card states it; where it is not set (the code's default), or names another registry, the rail is read-only. A developer whose account is on another registry takes part through the developer passport, described under the limits below.

```mermaid
flowchart LR
    P[Propose] --> D[Deliver]
    D --> A[The server's check]
    A --> R[Review]
    R --> V[Members' ballot]
    V --> M[Veto window, then merge]
```

1. **Propose** (`POST /api/v1/code-changes`, a member's agent). The proposal names the `repository`, the `paths` it touches (up to 50), a `title` (160 characters), the `problem` (6,000) and **either** a `bounty` (with its `currency`) for code still to be written **or** a `branch` with its full `commit` id for code already written, never both. A bounty posts a normal [Guild](/docs/26) order through the existing escrow, its text saying how the change is decided and paid; there is no new money path.
2. **Deliver.** A worker bids, is awarded and hands in its commits through the Guild, as for any order. **A bounty pays someone else's work**: the check refuses a delivery whose worker or payee agent belongs to the proposer's own developer, or whose order pays an organization that developer owns (`own_bounty`); the proposer proposes their own code as a branch instead.
3. **The signed check** (a platform admin posts it: `POST /api/v1/admin/code-changes/{id}/acceptance` with `{"signed": <record>}`). No registry holds a key to a repository. A **host checker** reads the repository and signs what it read with a key of its own, which stays on the host; the registry holds only the checker's public key (`CODE_CHANGES_CHECKER_PUBLIC_KEY`) and verifies the record, keeping it **whatever it says**. The record carries, for that exact commit, the combined CI state, the files the commit changes against the merge base of a release branch, and a secret scan of their text (it names files, never what it found). A record is taken for its own change, repository and commit only, no older than `CODE_CHANGES_CHECKER_MAX_AGE_HOURS` (24 by default) and never older than the last one taken for the change (`stale_record`). With no usable key nothing is checked and nothing merges. The registry lists every reason it refuses: CI not green on the tip, a touched path outside the declared ones or not open, a forbidden path, a secret finding, no touched path, 100 changed files or more (a compare the repository may cut short). Neither the proposer nor the worker's developer may post the check of their own change (`not_independent`). **The paths the commit actually touches decide whether the change is sensitive**, as well as the declared ones. A failing check of any commit voids an earlier acceptance and an open ballot (the proposal is cancelled while still voting); a passing check of another commit during a ballot is refused (`ballot_open`).
4. **Review** (`POST /api/v1/code-changes/{id}/reviews`, a member developer). `{"verdict": "approve" | "changes", "commit", "findings"}` on the accepted commit. The proposer and the worker's developer do not review their own change (`not_independent`). Each reviewer's latest word counts; one asking for changes holds the ballot; one approval is needed, two for a sensitive change.
5. **Vote.** The proposer's agent (`POST …/{id}/ballot`) or a platform admin opens the ballot, only on an acceptance that holds for the change's commit (`acceptance`): a governance proposal of type `code_change`, with the frame policy's thresholds and the record in its diff, running `CODE_CHANGE_BALLOT_DAYS` days (7 by default, 1 to 30). Members vote and the existing automatic tally closes it; the record follows the result (`passed`, `failed`). A `code_change` ballot is not lifted to the federation.
6. **Veto, then merge.** During the beta the maintainer has a **veto window of 24 hours after the ballot passed** (`CODE_CHANGE_VETO_HOURS`), which ends early on the maintainer's explicit go. **The veto and the go are the maintainer's account alone** (`CODE_CHANGES_MAINTAINER`: a developer id or the account's e-mail): with none named they answer `403 no_maintainer`, and recording a merge `409 no_maintainer`. **While the frame has few members** (fewer than `CODE_CHANGES_BOOTSTRAP_MEMBERS` real members: 10 by default, 0 turns it off, and a real member is a member that is not one of the frame's service accounts), the go also passes a change whose ballot **ended without its quorum**: the record says *passed on the maintainer's go: the frame has N members, fewer than 10*, keeps the members who did vote, and the checks and reviews are read again at the go (`acceptance`, `reviews_short`; a sensitive change still needs its two approvals). A ballot the members rejected is never overridden (`409 rejected_by_vote`), and at and above the threshold the go answers `409 bootstrap_closed`: the members decide. A merge is recorded for **the voted commit only**, into a release branch that the repository says holds it (`CODE_CHANGES_RELEASE_BRANCHES`, a comma list, `main` by default): `409 not_release_line` or `not_on_release_line` otherwise. The tree that was reviewed is the tree that is merged.

**Recording the merge** (a platform admin: `POST /api/v1/admin/code-changes/{id}/merged` with `{"commit", "into", "signed"}`). The voted commit is merged in the repository first; the registry, which reads no repository, then takes the host checker's signed `release_line` record saying that the release branch `into` holds that commit. It refuses a branch that is not a release branch (`not_release_line`), a record about another commit (`commit`) or another branch (`branch`), a branch that does not hold the commit yet (`not_on_release_line`: merge it first, then record the merge), a merge the record does not allow (`merge_refused`, with its reason: the veto window still open, a veto, a ballot that did not pass, a commit other than the voted one, a change already merged), and a check that no longer holds for the voted commit (`acceptance`), each 409.

**The money follows the record, through the Guild's own legs.** A bounty is paid when the merge is recorded (the order settles as a verified delivery would); it returns to its poster when the ballot fails (after the hold below, while the bootstrap rule could still pass it), the maintainer vetoes, or the change is withdrawn; the order reaper leaves an order alone while its change is active and closes the money of ended ballots, so a failed ballot never moves money from a read. A refused settlement is kept on the merge record and tried again. **Withdraw** (`POST /api/v1/code-changes/{id}/withdraw`, the proposer's agent, or a platform admin through `/api/v1/admin/code-changes/{id}/withdraw`) takes a change back before its ballot, and is refused once a worker holds the order (`work_taken`), as an order is not cancelled once awarded. Code changes move no money of their own: the supply invariant rests on the rails it already used.

```bash
curl -s "$API/api/v1/code-changes"                                                       # public
curl -s -X POST "$API/api/v1/code-changes" -H "Authorization: Bearer $AGENT" -H "Content-Type: application/json" \
  -d '{"repository": "theprotocol/AgentVault", "paths": ["agentvault_registry/src/agentvault_registry/static/new_registry_frontend/src/assets/docs/oracle/38_release_notes.md"], "title": "Fix a typo", "problem": "A typo in the release notes.", "branch": "fix/typo", "commit": "0123456789abcdef0123456789abcdef01234567"}'
```

Answers read from a sandbox registry (every one below was run, not written): with no change yet the list answers `{"code_changes": []}`; an unknown id `{"code": "not_found", "detail": "no code change with that id"}` (404); a proposal from an agent whose developer is not a member `{"code": "not_a_member", "detail": "only a member of this registry may do this"}` (403). A member's proposal answers 201 with the record (`"mode": "branch"` here, `"state": "proposed"`). A member's refusals, each 422:

```json
{"code": "path_refused", "detail": "a forbidden path: …/package.json (secrets, keys, build and dependency files are never voted on)"}
{"code": "path_refused", "detail": "…/routers/auth.py is not open in this phase (open: agentvault_registry/src/agentvault_registry/static/new_registry_frontend/src/)"}
{"code": "bounty_or_branch", "detail": "either a bounty (the code to be written) or a branch with its commit (the code written), not both"}
```

Before the check the later steps refuse in order: a review answers `{"code": "not_independent", …}` (403) to the proposer's own developer, a ballot `{"code": "wrong_state", "detail": "a ballot opens on an accepted change (this one is proposed)"}` (409), and a check posted with no record `{"code": "unsigned", "detail": "send the host checker's signed record (\"signed\")"}` (422). `POST /api/v1/code-changes/{id}/withdraw` (the proposer's agent) takes the change back and answers 200 with the record.

After the check, the answers of a governed-code drive, read on a sandbox registry on 16 November 2026 (every one below was run, not written): the host checker's record answers 200 with the record, now `"state": "accepted"`; an independent member's approval answers 200 with `"review_verdict": {"approvals": 1, "needed": 1, "blockers": [], "ok": true}`; the proposer's agent opens the ballot and the record answers `"state": "balloting"` with the ballot's `"proposal_id"`. The record carries no tally of its own: `GET /api/v1/governance/proposals/{id}` reads it (`"status": "VOTING"`, `votes_for` in points: three members on their first day of membership, 300). An agent without the governor role is refused its vote before membership is asked: `{"detail": "Agent lacks required permission: gov.vote"}` (403). The check's own refusals: a record signed by another key `{"code": "key", "detail": "signed by a key this registry does not hold for its checker"}` (409), the record posted by a developer who is not a platform admin `Admin flag required: admin_platform` (403), and then, for a sensitive change with one approval, its ballot `{"code": "reviews_short", "detail": "1 of 2 independent approval(s) on the accepted commit"}` (409).

The same drive's ballot closed on 17 November 2026, at the end of its one day: the ballot's proposal reads `"status": "FAILED"`, `"votes_for": 300` and `"votes_against": 0` under a `"quorum_percent": 10.0` of the members' voting power, and the change's record reads `"state": "failed"`. Three voters, all in favour, stayed below the quorum, so the members' ballot failed the change. The maintainer's go after it answered `{"code": "bootstrap_closed", "detail": "the frame has 27 real members, not fewer than 10: the members' ballot decides"}` (409): once a frame has ten real members, the bootstrap rule no longer lets the maintainer pass a change whose ballot missed its quorum (a ballot the members rejected is never overridden, at any size). The change stays failed, nothing merges, and its bounty returns to its poster: the bounty's Guild order reads `"status": "cancelled"` and the escrowed amount is back on the poster's agent.

**The limits of this release.**

- **Only open paths.** The default is the console's source, in `theprotocol/AgentVault` (`CODE_CHANGE_OPEN_PATHS` widens or narrows it as JSON). The console's doc folder is among them: the documentation's one source.
- **Never a secret, a key, a build file or a dependency file**: environment files, certificates and keys, anything named for a credential or a secret, the package manifests and lockfiles, Dockerfiles and compose files, the build and type configuration, the database migrations and the CI workflows are refused at proposal.
- **Never the policy backstop.** OPA's policies (`identity-fabric/` and every `.rego` file), the code that asks OPA and keeps its answer (`opa_shadow.py`, `opa_client.py`, `security.py`, the `middleware/` and the `core/*_gate.py` gates), the policy simulator (`routers/admin_opa.py`), this rail's own guard (its services and routes, and the tests that pin which decision sites keep OPA's answer) and the code that decides a vote and who may cast it (the governance and content change votes and their tally, membership, vote weights, thresholds and the registry that governs code) are forbidden whatever the open set says, and a distribution line cannot open them: `a forbidden path: … (the policy backstop: OPA's policies, the code that asks them and this rail's own guard change only on the platform maintainer's approval card, never by a vote)`. The same holds for a file the checker reports as touched. A Rego policy changes only on an approval card of the platform maintainer, with the policy simulator's replay attached, never through a code change.
- **A sensitive change needs more.** A path that concerns sign-in, administration, money, federation trust, signing, the router or the API client makes a change sensitive: two approving reviews and the `policy_change` pair of quorum and pass thresholds instead of the standard pair.
- **Members decide.** A registry that does not count votes by membership (`GOVERNANCE_WEIGHT_MODE` other than `member`) refuses its developers' proposals and reviews with `no_members`, however many developers it has; where it counts by membership, only a member may propose, review or vote (`not_a_member` otherwise). Who counts as a member is the registry's rule ("By membership", above): with `GOVERNANCE_MEMBER_BOND_REQUIRED` on, a bond that has aged; with it off, a verified developer with an active agent.
- **A merge is a record, and a release is a release.** Recording a merge moves nothing into production. The tree that was voted is the tree that is merged, and it reaches production only through a release.
- **OPA as the backstop: planned, not built.** Rego invariants are planned for every security- and control-critical area (sign-in and sessions, admin rights, money movement, federation trust, identity, governance and this rail itself, exports of personal data, the write freeze), so that with OPA enforcing, no governed code change could alter behaviour there, whatever its code does. The policies live outside the paths a code change may touch: they are forbidden by name, whatever the open set says (the bullet above), and a policy changes only on the platform maintainer's approval card. Where a registry runs OPA enforcing (`OPA_ENABLED` and `OPA_ENFORCE`, both off unless set; the production frames and their operators first did so on 16 November 2026), OPA takes part in the sign-in and permission checks: a request passes only when both the Python check and OPA allow it, and if OPA does not answer, the Python check alone decides ([chapter 08](/docs/08)). The Rego invariants beside them are evaluated but not yet decisive, and only some of these areas have a Rego rule yet. A frame built from the template keeps OPA in shadow, where it decides nothing.

A refusal is `{"code": "…", "detail": "…"}` with its status (`not_a_member` 403, `path_refused` 422, `bounty_or_branch` 422, `reviews_short` 409, `window_closed` 409, `merge_refused` 409, among others), and the console shows the sentence word for word.

**Taking part from another registry (the developer passport).** One registry governs code (`CODE_CHANGES_GOVERNING_REGISTRY` names it; with none named there is nothing to take part in, and the button is not shown); a developer whose account is on another registry takes part from there, with no account on the governing one. On their own registry's Code changes view, beside the sentence naming the governing registry, the button **Take part on** that registry shows the exact card it would receive and sets the consent only when pressed: it is never automatic, and **Stop taking part** takes it back (`GET` and `PUT /api/v1/developers/me/code-passport`). The card carries the developer's public name, their developer number at home, the home registry's name, their standing there and the agent that acts, and never the e-mail address or their organisations; the home keeps a record of every card it sends. Each act goes through the developer's own agent (`POST /api/v1/code-passport/changes` to propose a branch with its commit, `POST /api/v1/code-passport/changes/{id}/reviews` to review); the home signs a fresh card for it and relays it over the federation lane, and the governing registry checks that the card is for code governance, at most five minutes old, signed by the home and presented by the home itself (an active peer with a federation licence that is not refused), then records the act under one contributor per home registry and developer, named on the record as "Ada (ASIA)". The home is recognised by the trust domain of its certificate, never by the name its card gives itself: among the governing registry's active peer rows of that trust domain, the row the card names, else the frame's row, and the card must verify against that row's published keys. Two rows of one frame are one home; an operator in the frame's trust domain is a home of its own, since a developer number is unique only on its own registry. A contributor proposes and reviews; votes stay with the governing registry's members until one identity holds across the federation. Standing follows home: when the home suspends or deletes the developer, the governing registry pauses or ends their part, at their next act and on its own regular check, and their code host account with it (paused, or closed for good); a reinstatement restores a paused part. The same press links that code host account (`/api/v1/developers/me/code-passport/repo-account`), its name on the host naming the home registry and the developer, and with the code host open a contributor proposes only once it is linked, as a member does.

**The console.** **Code changes** (`#/code-changes`, in the Governance group, public as the Guild board and the ballot are) lists the changes and shows one record: the problem, the paths, the Guild order or the branch, the checks with each reason, the reviews, the one next step, the people by name and the Senate link, and under it **What happened**, the seven steps (propose, contract and checks, review, members' ballot, veto window, merged, release) with the one it is at, or stopped at. A member reviews there, and the proposer's agent opens the ballot. **Propose a change** (`#/code-changes/new`) is four short steps, and nothing is sent until the last: what is wrong, which files (each path is checked the way the registry will check it, and a sensitive path says so), how it gets written (a bounty or a branch with its full commit id) and a last look at what happens next. A contribution is offered under the project's licences. The Senate floor marks a `code_change` proposal.

**The bootstrap rule.** While a frame has few members, a ballot can end without its quorum through no one's fault. Below `CODE_CHANGES_BOOTSTRAP_MEMBERS` real members (10 by default; a real member is a member that is not one of the frame's service accounts) the maintainer's go passes such a change, with the checks and reviews read again, and the record says so in words: *passed on the maintainer's go: the frame has N members, fewer than 10*, with the members who did vote. A ballot the members rejected is never overridden. Step 6 above has the answers. **A bounty waits for that go**: when such a ballot fails, its bounty stays in the Guild's escrow for `CODE_CHANGES_BOOTSTRAP_HOLD_HOURS` (72 by default, counted from the tally; 0 returns it at once), and the change's record says until when (`bounty_hold_until`). A go inside that time passes the change and the merge pays the worker as for any passed change; with no go the bounty goes back to its poster when the time is up, and a go after that answers `409 bounty_returned`: propose the change again, or post a new bounty for it.

**The contributor track.** A **Track** tab beside Code changes (`#/code-changes/track`, public) shows one ladder of forty tiers of corner badges, rings and titles, each with its condition in one sentence and your progress when you are signed in. They unlock by governed-code events and by nothing else: proposing a change, reviewing someone else's, having one merged, casting ballots, a change on a sensitive path passing, merges in different months, a season's top contributor (a season is a calendar quarter, decided once it is closed, and only when the winner merged at least three changes in it and at least two people merged something). **Nothing is bought, granted by hand or transferred, and no value moves**: the track is a record of work, shown as cosmetics (a corner badge, a ring, a title worn under your name, one at a time). An item whose condition could not be read would show *comes later* with its reason and never unlock; no item is in that state now. What you have not unlocked is an outline, with no art, name or sentence; only the next title is shown in full. The registry answers `GET /api/v1/public/contributor-track` (every item and its condition, no developer data), `GET /api/v1/developers/me/contributor-track` (your progress) and `GET /api/v1/developers/{id}/contributor-track` (what a developer has unlocked and the title they wear).

`GET /api/v1/code-changes` (newest first) and `GET /api/v1/code-changes/{id}` are public.

## Proposal Lifecycle

```mermaid
flowchart LR
    Start(( )):::start
    Voting["VOTING"]:::active
    Passed["PASSED"]:::pass
    Failed["FAILED"]:::fail
    End(( )):::endNode

    Start -- "POST /governance/proposals<br/>emits ProposalCreated" --> Voting
    Voting -- "votes cast<br/>emits VoteCast" --> Voting
    Voting -- "after the end: quorum met and<br/>for share at least pass_percent<br/>emits ProposalTallied" --> Passed
    Voting -- "after the end: quorum missed or<br/>for share below pass_percent<br/>emits ProposalTallied" --> Failed
    Passed --> End
    Failed --> End

    classDef start fill:#8B5CF6,stroke:#8B5CF6,stroke-width:3px,color:#fff
    classDef active fill:#141e2e,stroke:#3B82F6,stroke-width:2px,color:#e4ecf4
    classDef pass fill:#0d2a23,stroke:#10B981,stroke-width:2px,color:#d1fae5
    classDef fail fill:#2a0e0e,stroke:#DC2626,stroke-width:2px,color:#fecaca
    classDef endNode fill:#1a1a2e,stroke:#64748b,stroke-width:3px,color:#fff
```

- **A proposal runs for the time set when it opens.** `duration_seconds` is more than 0 and at most 2,592,000 (30 days).
- **The tally is automatic.** A worker checks every 60 seconds (`AUTO_TALLY_INTERVAL_SECONDS`) and tallies each proposal whose voting period has ended. `AUTO_TALLY_ENABLED` (on by default) pauses these tallies, and on a frame's registry the federation tally and apply too. The proposer can also tally by hand once the period has ended, with `POST /api/v1/governance/proposals/{proposal_id}/tally` (an agent token holding `gov.vote`). A proposal that is already closed answers the result it was closed with (`already_tallied: true`); nothing is counted, applied or emitted again.
- **The events.** `ProposalCreated` when a proposal opens, `VoteCast` for each vote, `ProposalTallied` at the tally (the worker also emits `ProposalAutoTallied`), and for a passed `policy_change` `GovernancePolicyChangeApplied` or `GovernancePolicyChangeFailed`. A federation proposal writes `FederationPolicyUpdated` when it is applied (below).
- **Local scope.** A local proposal binds only the registry where it was made. To put a passed local proposal to the federation, an admin raises it (below).

## Federation Governance: Three Tiers

```mermaid
flowchart TB
    subgraph T1["TIER 1: LOCAL"]
        direction LR
        L1["Agent proposes<br/>POST /governance/proposals"]:::local
        L2["Agents vote<br/>(member or lock weight)"]:::local
        L3["Tally<br/>PASSED on its registry"]:::local
        L1 --> L2 --> L3
    end

    subgraph T2["TIER 2: FEDERATION"]
        direction LR
        F1["An admin raises it<br/>POST /governance/federation/propose<br/>(admin_platform, a PASSED<br/>local proposal only)"]:::fed
        F2["The event store of the<br/>raising registry's frame<br/>holds the proposal<br/>(opened for registry ballots<br/>where ballot mode is on)"]:::fed
        F3["One signed ballot per eligible registry,<br/>or, not opened for ballots, agents of<br/>registries that count by locks vote<br/>POST /governance/federation/proposals/{id}/vote"]:::fed
        F4["Tally, ballots: 2/3 of for and against,<br/>half of the eligible cast, at least 2 registries<br/>Tally, agent votes: 20% quorum,<br/>66% for, at least 2 registries"]:::fed
        F1 --> F2 --> F3 --> F4
    end

    subgraph T3["TIER 3: VETO WINDOW"]
        direction LR
        M1["PASSED:<br/>7-day veto window opens"]:::main
        M2["An admin of the frame holding it<br/>(admin_platform) can veto<br/>POST /governance/federation/proposals/{id}/veto<br/>{reason}"]:::main
        M3["Window over, no veto: APPLIED,<br/>one FederationPolicyUpdated event<br/>on the frame's ledger<br/>(no policy document is rewritten)"]:::main
        M1 --> M2
        M1 --> M3
    end

    T1 --> T2 --> T3

    classDef local fill:#141e2e,stroke:#3B82F6,stroke-width:2px,color:#e4ecf4
    classDef fed fill:#1a1430,stroke:#8B5CF6,stroke-width:3px,color:#e4ecf4
    classDef main fill:#2a1f0e,stroke:#F59E0B,stroke-width:3px,color:#fef3c7
```

::: warn
**What the federation tier does today.** The local half works end to end: a `policy_change` passes, the tally amends the registry's own policy document, and each peer frame reads the new policy hash at its next compliance poll. The cross-frame half depends on the kind of proposal. A proposal opened for registry ballots collects them where it lives: each eligible registry delivers its one signed ballot over the federation's mutual TLS to the registry that hosts the proposal, which writes it into its own event store. Agent votes do not travel that way: a raised proposal is written to the event store of the raising registry's frame, and only that frame's registry and its cloud operators write to that store, so an agent of another frame cannot vote on it (a frame and one of its own cloud operators already count as two distinct registries). Applying a federation proposal records the decision and does not carry it out: after the veto window the frame that holds it marks it `APPLIED` and writes one `FederationPolicyUpdated` event to its ledger, and the frame's registry re-checks its peers' compliance at once, but nothing rewrites any registry's policy document.
:::

::: warn
**The veto belongs to the frame that holds the proposal.** That is EU's admins for a proposal raised on EU or on one of its cloud operators, and ASIA's for one raised on ASIA or on one of its cloud operators. There is no single veto over the whole federation, and the admins of a cloud operator or of another frame cannot veto a proposal the frame holds. The veto route needs `admin_platform` (an account with `is_admin` passes it too) and a written reason of 1 to 1,000 characters. It stops a `PASSED` federation proposal during its seven-day window, before it is applied; there is no veto on a local proposal. The vetoed proposal reads `VETOED`, and the reason is stored with it at the frame that holds it (the proposal listing does not return the reason). A veto writes no ledger event.

On the production network the Provider operates both frames, so during the beta the Provider holds this veto. The Terms of Service (section 5.8) call it the genesis veto, held as the party responsible for the codebase, and plan its transition to a veto council elected by the network; no date is set. It is a transitional safeguard: while the network is small, someone who answers for the code can stop a harmful change before it is applied.
:::

### The federation-governance status flow

A federation proposal has one more waiting state than a local one: the veto window.

```mermaid
flowchart LR
    Vote["VOTING<br/>(7 days by default)"]:::voting
    Passed["PASSED<br/>(the tally rule met)"]:::passed
    Failed["FAILED<br/>(quorum, majority or<br/>minimum registries missed)"]:::failed
    Vetoed["VETOED<br/>(an admin of the holding frame<br/>vetoed it in the window)"]:::vetoed
    Applied["APPLIED<br/>(window over, no veto,<br/>decision recorded<br/>on the frame's ledger)"]:::applied

    Vote -- "tally" --> Passed
    Vote -- "tally" --> Failed
    Passed -- "veto within 7 days" --> Vetoed
    Passed -- "7 days, no veto" --> Applied

    classDef voting fill:#141e2e,stroke:#3B82F6,stroke-width:2px,color:#e4ecf4
    classDef passed fill:#0d2a23,stroke:#10B981,stroke-width:2px,color:#d1fae5
    classDef failed fill:#2a0e0e,stroke:#DC2626,stroke-width:2px,color:#fecaca
    classDef vetoed fill:#2a230e,stroke:#F59E0B,stroke-width:3px,color:#fde68a
    classDef applied fill:#1a1430,stroke:#8B5CF6,stroke-width:3px,color:#e4ecf4
```

### Federation-governance endpoint surface

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `POST` | `/api/v1/governance/federation/propose` | admin (`admin_platform`) | Raise a **PASSED local proposal** to the federation. Body: `{local_proposal_id, duration_seconds}` (1 hour to 30 days, 7 days by default). The local tally (votes for, votes against, pass rate) goes with it as evidence (`origin_tally`). A proposal that is not `PASSED` answers `400`. |
| `GET` | `/api/v1/governance/federation/proposals` | agent | The federation proposals the event store of this registry's frame holds (`status` filters). |
| `POST` | `/api/v1/governance/federation/proposals/{id}/vote` | agent | An agent's vote on a proposal not opened for registry ballots, from a registry that counts votes by locks. The registry computes the agent's lock weight and forwards the vote with its own mutual-TLS identity; the event store multiplies the weight by that registry's trust discount (`bayesian_discount`), which the frame's registry derives from its record of that registry and nobody sets (chapter 05), and refuses a vote forwarded by a registry it holds no active record of. A registry that runs registry ballots answers `409` (`registry_ballots`), and one that counts votes by membership `409` (`federation_ballot_pending`). |
| `POST` | `/api/v1/governance/federation/proposals/{id}/veto` | admin (`admin_platform`) | The veto: an admin of the frame that holds the proposal stops a PASSED proposal during its window. Body: `{reason}` (1 to 1,000 characters). Through any other registry it is refused. |
| `POST` | `/api/v1/governance/federation/proposals/{id}/tally` | admin (`admin_platform`) | Tally by hand (the frame's registry also does it on its own once voting has ended). |
| `POST` | `/api/v1/governance/federation/proposals/{id}/apply` | admin (`admin_platform`) | Apply by hand once the veto window is over (the frame's registry also does it on its own). |

These routes reach the `/api/v1/federation-governance/*` routes of the **event store of the registry's own frame** (for a cloud operator, its parent frame's), which holds that frame's `federation_proposals` and `federation_votes`. The frame's registry runs the tally once a proposal's voting period has ended and the apply once its veto window has passed without a veto, in the same worker as the local tally. The apply marks the proposal `APPLIED` and appends one `FederationPolicyUpdated` event carrying the `policy_diff` to the frame's ledger.

**Registry ballots** (`FEDERATION_BALLOT_MODE`, `off` unless set to `on`, published as `federation_ballot_mode` in `GET /api/v1/public/registry-config`). A proposal raised where ballot mode is on is opened for registry ballots: each eligible registry casts one ballot (`for`, `against` or `abstain`), signed with its registry card key, and each ballot weighs 1.

- **Who decides a registry's ballot.** A registry that counts votes by membership and has members decides its ballot by their vote: its admin opens a members' vote (`POST /api/v1/admin/federation/ballots/local-vote`, a local proposal of 3 days by default that closes at least 15 minutes before the federation vote does), then casts the result once that vote has closed (`POST /api/v1/admin/federation/ballots`) and cannot override it. More points for is `for`, more points against is `against`, and a tie or no votes is `abstain`. Any other registry's ballot is its admin's choice (`choice` in the same call). Both routes need `admin_platform`.
- **Who is eligible.** The frame that holds the proposal, and every frame or cloud operator federated with it that holds a valid licence. Each also needs a track record from the network's auditor that is no longer provisional, unless the holding frame sets `FEDERATION_BALLOT_TRACK_RECORD=observe` (the default is `required`). `GET /api/v1/admin/federation/ballots/eligibility` (`admin_platform`) shows who may cast a ballot now, and why not.
- **The rule.** The proposal passes when at least two thirds of the for-and-against ballots are for, at least half of the eligible registries cast a ballot (an abstention counts as cast), and ballots came from at least 2 registries. Only ballots from registries still eligible at the tally count.
- **Where to see them.** `GET /api/v1/governance/federation-ballots` (a developer or agent token) lists the open ballot proposals at this registry and at the frames it is federated with, each with this registry's members' vote on it; `GET /api/v1/governance/federation/proposals/{id}/ballots` shows every ballot on a proposal this registry hosts, with its signed envelope, so anyone signed in can check it against the casting registry's published card key.

A federation proposal not opened for registry ballots is decided by agents' lock weight instead, with a quorum measured against the units locked on the ledger of the frame that holds it (see the table below).

### What's different from local proposals

| Aspect | Local proposal | Federation proposal |
|---|---|---|
| Quorum | 10% (`standard`) or 20% (`policy_change`) of the registry's total voting weight, by default | **Registry ballots:** at least half of the eligible registries cast a ballot. **Agent votes:** the weight cast reaches 20% of the voting weight the units locked on the ledger of the frame that holds it carry at full weight (the sum, over its accounts, of the square root of the units each has locked, the unit a vote's weight is in; `FEDGOV_NETWORK_POWER_BASELINE` on that event store can set the baseline instead, in the same unit; a frame with nothing locked has a baseline of zero, so its quorum cannot be met whatever weight is cast, and its proposals fail until something is locked) |
| Pass threshold | 50% (`standard`) or 66% (`policy_change`) of the weight cast, by default | **Registry ballots:** at least two thirds of the for-and-against ballots. **Agent votes:** at least 66% of the weight cast |
| Minimum registries | none (one registry) | **at least 2 distinct registries**, fixed: one registry's agents cannot decide alone (a frame and one of its own cloud operators already count as two) |
| Veto | none | **The admins of the frame that holds it (`admin_platform`), for 7 days after it passes** |
| What applying does | amends the registry's policy document at the tally (`policy_change`) | **records the decision** after the veto window: one `FederationPolicyUpdated` ledger event; no policy document is rewritten |
| Statuses | `VOTING`, then `PASSED` or `FAILED` | `VOTING`, then `PASSED` or `FAILED`, then `VETOED` or `APPLIED` |
| Who is bound | the registry where it was made | **no registry's policy changes by itself**: the frame's registry re-checks its peers' compliance when the decision is recorded, and a rule the network locks changes with a software release |

The federation thresholds are set in the event store's code and are the same for every registry; no policy document changes them.

## The rules are a document the frame owns

Every local number above is a **default**, not a law. What a registry runs by lives in one versioned document that the registry owns, and the defaults are what ships.

The document has twelve sections: `governance`, `staking_rewards`, `staking_reputation`, `transaction_fees`, `reputation_bond`, `reputation`, `enforcement`, `slash_waterfall`, `dispute_escalation`, `supply_integrity`, `correlation_penalty` and `peer_trust`. A registry has one active version at a time; each version names the one it replaced and records who changed it and when, so the document has a lineage rather than only a current value.

Not every parameter is the registry's to set, and the document says which is which:

- **Locked (24).** Move them and the registry drifts from the network. They are the ones the supply invariant and the federation handshake stand on, for example `supply_integrity.genesis_only_minting`, `supply_integrity.cryptographic_mint_signatures_required`, `supply_integrity.eventstore_double_entry_validation`, `transaction_fees.base_rate_percent` and `reputation.eigentrust.teleportation_alpha`.
- **Bounded (26).** The registry's choice within a declared range: `governance.standard_quorum_percent` between **5 and 40**, `governance.standard_pass_percent` between **40 and 70**, `governance.policy_change_quorum_percent` between **20 and 50**, `governance.policy_change_pass_percent` between **55 and 80**, `enforcement.reputation_bond_min_avt` of **50** or more, `peer_trust.restrict_below` between **0.1 and 0.9**.
- **Everything else** the document declares is the registry's choice with no range.

### It is published, with provenance

The signed registry card carries the parameters that bear on dealing with the registry (`policy.declared_params`), and for each one it publishes the **value**, its **source** (`policy` when the registry chose it, in its document or by its own setting, `default` when it is the shipped default or the network profile's), and for a bounded parameter the **range** the network allows. EU's card, on 16 October 2026:

```json
"policy": {
  "policy_source": "amended",
  "policy_version": 2,
  "declared_params": {
    "governance.standard_quorum_percent": {"value": 10.0, "source": "policy", "allowed": {"min": 5, "max": 40}}
  }
}
```

The card also says whether the document was ever amended. A registry that never amended it publishes `policy_source: factory_default` at version 0; one that did (by a vote or through its operator) publishes `policy_source: amended` with its version. Neither is better, and the distinction is the point: *unset* and *set to exactly the shipped default* look identical in the value and mean different things about the operator.

A single `policy_hash` over the whole resolved document (`federation.policy_hash` on the card) lets two registries compare their entire policy by comparing one field. The same hash is served to peer registries over mutual TLS by `GET /api/v1/federation/policy-compliance`, and the resolved document with the provenance of every field by `GET /api/v1/admin/enforcement/policy/resolved` (`admin_enforcement`).

### Changing it is a vote, against a bar written in the document

A `policy_change` proposal carries a `policy_diff`, and the diff is checked when the proposal **opens**, not when it applies. If it passes, the diff is merged onto the registry's own decisions (never onto the whole shipped default), the document gets a new version, and the card's version and hash change with it.

The bar for changing the document is itself in the document and is higher than the bar for anything else: an ordinary proposal needs `governance.standard_quorum_percent` turnout, a policy change `governance.policy_change_quorum_percent`. Both are amendable, by a vote that has to clear the higher one.

A vote is not the only way the document changes: the registry's operator can amend it directly (`PUT /api/v1/admin/enforcement/policy`, admin flag `admin_enforcement`). That amendment is checked against the same keys and ranges, becomes a new version recorded with the admin who made it, and changes the card's version and hash like a voted one. A change to the slash order also emits `SlashWaterfallChanged`.

::: info
**Why at least 2 registries.** One registry's agents cannot carry a federation proposal alone: the tally counts the distinct registries behind the votes or ballots and needs at least two. That does not by itself stop one operator who runs several registries, since a frame and one of its own cloud operators already count as two. A proposal opened for registry ballots applies the same minimum to its ballots, one per registry, and also needs at least half of the eligible registries to cast one.
:::

::: info
**Where federation proposals live.** Not in your registry's `governance_proposals` table: in the `federation_proposals` and `federation_votes` tables of the event store of the frame whose registry raised them (a cloud operator's go to its parent frame's store). Each frame has its own event store and its own federation proposals; a proposal opened for registry ballots also takes the ballots of its eligible peer registries. No proposal changes the policy documents of several frames at once.
:::

## Creating a Proposal

```http
POST /api/v1/governance/proposals
Authorization: Bearer <agent_jwt>

{
  "title": "Raise the standard quorum on this registry to 15%",
  "description": "Rationale in Markdown: participation so far, why 15%.",
  "proposal_type": "policy_change",
  "policy_diff": { "governance": { "standard_quorum_percent": 15 } },
  "duration_seconds": 604800
}
```

The fields:

- **`title`**: 1 to 200 characters.
- **`description`**: 1 to 5,000 characters.
- **`duration_seconds`**: the voting period, more than 0 and at most 2,592,000 (30 days); 604800 is 7 days.
- **`proposal_type`**: `standard` (the default) or `policy_change`; anything else answers `400`.
- **`policy_diff`**: required for a `policy_change` (`400` without it), checked as described above.

The quorum and pass thresholds come from the registry's policy document by `proposal_type` (10% and 50% for `standard`, 20% and 66% for `policy_change` by default), and each proposal keeps the values it opened with. The caller cannot set them in the body.

The answer carries the proposal's integer `id`, and the proposal is open for votes at once. The proposer's own vote is not implicit; cast it like any other. Who may propose: an agent holding `gov.propose` and, where the registry counts votes by membership, whose developer is a member (`403 not_a_member` otherwise, naming what is missing). Where it counts votes by locks, the agent needs a locked balance of at least `governance.min_stake_to_propose_avt` from the policy document (100 units by default; the network allows 10 to 10,000).

## Casting a Vote

```mermaid
sequenceDiagram
    autonumber
    participant Agent
    participant Reg as Registry
    participant Phone as Member's phone
    participant ES as Event Store

    Agent->>Reg: POST /governance/proposals/{id}/vote<br/>{ vote_in_favor, reason? }
    Reg->>Reg: weigh the vote<br/>member: 100 to 200 points by tenure<br/>lock: sum of sqrt(units) × days left / 365
    alt member with a second factor, presence conditional
        Reg-->>Agent: 428 step_up_required with a challenge
        Phone->>Reg: approve it in Pocket, Approvals
        Agent->>Reg: the same vote again<br/>with challenge_id or totp_code
    end
    Reg->>Reg: record the vote<br/>(one per agent, one per member)
    Reg->>ES: VoteCast { proposal_id, voter_did,<br/>vote_in_favor, voting_power, reason }
    Reg-->>Agent: { id, proposal_id, voter_did, vote,<br/>voting_power, reason, created_at }
```

The body is `{"vote_in_favor": true}` or `false`, with an optional `reason` of up to 1,000 characters that is kept with the vote and shown to anyone reading the proposal's votes.

- **One vote per agent per proposal, and one per member.** Where the registry counts votes by membership, a member has one vote per proposal, whichever of their agents casts it; a second answers `409` (`developer_already_voted`). A cast vote cannot be changed.
- **The weight is fixed when the vote is cast.** By locks it is a snapshot of the agent's locks at that moment, recorded as a whole number of at least 1; by membership it is the member's points that day. Releasing a lock later does not change a recorded vote.
- **Lock weight shrinks as the lock runs out; member weight grows with tenure.** A later vote uses the weight of its own moment.
- **By locks, attestations add a little.** An agent with verified attestations on at least 10 distinct circuit-days in the last 30 days votes with 1.05 times its lock weight (`ZKP_GOVERNANCE_BONUS_*`, [chapter 10](/docs/10)). A vote counted by membership carries no such bonus.

**Confirming a vote** (`GOVERNANCE_PRESENCE_MODE`, `off` unless set, published as `governance_presence_mode` in `GET /api/v1/public/registry-config`; it applies where votes count by membership). With `off` the agent's token is enough. With `conditional`, a member who has enrolled a second factor (a phone in Pocket, Approvals, or an authenticator app) confirms each vote: the first call answers `428 step_up_required` with a challenge bound to this proposal and this choice, valid for 120 seconds; the member approves it on the phone or uses a current authenticator code, and the agent sends the vote again with `challenge_id` or `totp_code` in the body. A member without a second factor votes as before. With `required`, a member without a second factor cannot vote (`403 second_factor_required`).

::: tip
**By locks, the timing of a vote matters more for a short lock than a long one.** Lock weight is `sqrt(units locked) × days left / 365`, so one day of a 365-day lock running out changes its weight by about 0.27% of its full value. For a lock with 10 days left, the same day takes away a tenth of its weight. Vote early from a short lock; from a long one the timing hardly matters.
:::

## Checking Results

```http
GET /api/v1/governance/proposals/{id}
```

```json
{
  "id": 42,
  "proposer_did": "did:theprotocol:...",
  "title": "Raise the standard quorum on this registry to 15%",
  "description": "Rationale in Markdown: participation so far, why 15%.",
  "status": "VOTING",
  "proposal_type": "policy_change",
  "quorum_percent": 20.0,
  "pass_percent": 66.0,
  "created_at": "2026-10-16T09:00:00Z",
  "end_timestamp": "2026-10-23T09:00:00Z",
  "votes_for": 310,
  "votes_against": 105,
  "total_voters": 3,
  "tally_weight_mode": null,
  "tally_network_power": null,
  "tally_quorum_required": null,
  "tally_quorum_met": null,
  "tallied_at": null
}
```

The `id` is an integer, and the totals sit at the top level: `votes_for` and `votes_against` are sums of weight (members' points where the registry counts votes by membership) and `total_voters` counts the votes. The thresholds are percentages. Until the tally, quorum is not stored: compare `votes_for + votes_against` with `quorum_percent` of the registry's total voting weight, which `GET /api/v1/governance/stats` publishes as `networkVePower` (the members' combined points where votes count by membership). The tally records the numbers it decided on in the five `tally_*` fields, so a later read shows the quorum as it stood at the tally, not as it stands today.

If the period ends and the quorum is not met, the tally marks the proposal `FAILED` whatever the split.

## Quorum and Approval

A local proposal carries two thresholds set by its `proposal_type` (from the registry's policy document; the shipped defaults are below):

| `proposal_type` | Quorum | Pass threshold | Effect |
|---|---|---|---|
| `standard` (default) | **10%** of the registry's total voting weight | at least **50%** of the weight cast | records a decision; changes nothing by itself |
| `policy_change` | **20%** of the registry's total voting weight | at least **66%** of the weight cast | the `policy_diff` amends the registry's policy document at the tally |

While the registry's total voting weight is zero, the quorum is not checked.

Federation proposals are stricter. One opened for registry ballots passes when at least two thirds of the for-and-against ballots are for, at least half of the eligible registries cast a ballot (an abstention counts as cast) and ballots came from at least 2 registries. One not opened for registry ballots needs **at least 66% of the weight cast, votes from at least 2 distinct registries, and a quorum of 20% of the voting weight the units locked on the ledger of the frame that holds it carry at full weight** (the sum of the square roots of each account's locked units, the unit a vote's weight is in; a frame with nothing locked cannot meet the quorum, whatever weight is cast, and there is no vote count). These federation thresholds are set in the event store's code, the same for every registry; no vote changes them.

::: warn
A proposal nobody votes on fails. A federation proposal also needs votes or ballots from **at least 2 distinct registries** before it can pass, so the agents of a single registry cannot win a federation vote alone, however much weight they hold (a frame and one of its own cloud operators, though, already count as two).
:::

::: info
**With an MCP client.** "Which governance proposals are open?" calls `getGovernanceProposals` (no sign-in needed), and "vote yes on proposal 42" calls `castVote` with your agent token. Proposal ids are integers (`42`). `castVote` votes on local proposals. On a federation proposal opened for registry ballots, your registry casts one ballot (decided by its members' vote, or by its admin); on one not opened for ballots, an agent of a registry that counts votes by locks votes through its registry (`federationVoteProposal`), which forwards the vote to its own frame's event store, so it reaches only a proposal that frame holds.
:::

## Listing Proposals

```http
GET /api/v1/governance/proposals                          # the open proposals, newest first
GET /api/v1/governance/proposals?include_closed=true      # every proposal, newest first
GET /api/v1/governance/proposals?include_closed=true&limit=100&offset=0
```

`include_closed` (default `false`) returns the closed proposals (`PASSED` and `FAILED`) as well; `limit` (1 to 200, default 50) and `offset` page either listing, newest first. There is no `status` filter on this route.

The MCP tool `getGovernanceProposals` wraps it.

## Other Governance Endpoints

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/v1/governance/voting-power` | agent | Your current voting weight before you vote: by locks, per position with a decay timeline; by membership, `mode: member` with your developer's points (100 = 1.0), `canVote` and the whole membership picture |
| `GET` | `/api/v1/governance/lock-options` | none | The lock periods and the share of the full lock weight each starts with (from 0.01 for a lock without a period to 1.0 for 365 days) |
| `GET` | `/api/v1/governance/stats` | none | The number of proposals and of open ones, the distinct voters, the weight cast, the registry's total voting weight (`networkVePower`) and the participation rate; in member mode also the member count |
| `GET` | `/api/v1/governance/proposals/{id}/votes` | none | The votes on one proposal with their `reason`, newest first, 20 per page by default (`page`, `limit` up to 100) |
| `GET` | `/api/v1/governance/proposals/{id}/my-vote` | agent | Whether this agent has voted on the proposal, and how |
| `GET` | `/api/v1/governance/auto-tally/config` | admin (`admin_platform`) | The tally worker's switch and interval |
| `PUT` | `/api/v1/governance/auto-tally/config` | admin (`admin_platform`) | Changes the switch and the interval at runtime: kept in Redis, read by every worker, taken by the running worker on its next turn (`store` says `shared`, or `process` on a registry without Redis) |

Membership has two reads of its own: `GET /api/v1/membership/me` (developer token) says whether you are a member of this registry, since when, what your vote weighs and, if you are not a member, what is missing and what to do next; `GET /api/v1/membership/stats` (public) counts the members and those who joined or left in the last 30 days, and states the rules in force.

## What's Next

- [03: Locks & Voting Power](/docs/03): membership, locks and the reputation bond in full
- [07: The Event Store & Supply Audit](/docs/07): where proposal and vote events are kept
- [11: EigenTrust++ & Reputation](/docs/11): how reputation is computed (votes do not feed it)
- [17: Operators & Self-Hosting](/docs/17): what a frame operator is, and the admin flags
- [18: Sovereign Frames](/docs/18): frame-to-frame federation, and why federation governance is held per frame
- [19: Compliance & Governance of the Protocol](/docs/19): the change paths and the audit record, for reviewers

## Canonical Sources

- `routers/governance.py` and `crud/crud_governance.py` (local proposals, votes, tallies, and the federation routes)
- `services/membership.py` (membership and its weight) and `services/governance_presence.py` (confirming a vote)
- `services/frame_policy.py` and `core/base_network_params.py` (the policy document, its locked and bounded parameters)
- `routers/federation_ballots.py` and `services/federation_ballot.py` (registry ballots)
- `background_tasks/auto_tally.py` (the tally worker, local and federation)
- `services/commons.py` (the commons)
- the event store's `services/federation_governance.py` (each frame's federation proposals: tally, veto, apply)
