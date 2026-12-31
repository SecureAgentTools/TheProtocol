/**
 * §SHOWN P3 (2026-08-31) — WHAT WAS ON THE SCREEN, hashed.
 *
 * 🔴 THE PROBLEM THIS SOLVES. `challenge_presentations` records `render_version`
 * and `locale`. Those identify the TEMPLATE, not the INSTANCE — they cannot tell
 * "2.00 BVT to Acme" from "2.00 AVT to Acme". That is §FOREIGNACT exactly: the
 * ledgers were right and the label lied, and a human authorised something other
 * than what they read. A chain without this proves only that the server was
 * self-consistent, which is the easy half.
 *
 * 🔴 WHY IT HASHES RESOLVED VALUES AND NOT DOM TEXT. The plan allowed either. DOM
 * text is not stabilisable here for a decisive reason: the decision card contains a
 * COUNTDOWN. Hashing everything painted would produce a different hash every second,
 * and a hash that flaps is worse than none — it trains everyone to ignore the
 * mismatch that matters. So the unit of hashing is the ordered list of FACT LINES
 * the renderer was handed: post-i18n, post-number-formatting, post-unit-resolution,
 * and free of chrome that is not a fact.
 *
 * 🔴 THE DISCIPLINE THAT MAKES IT TRUE. `buildPresentation()` produces the lines,
 * the component RENDERS those same lines, and `presentationHash()` hashes that same
 * array. There is no second description of "what we showed" that could drift from
 * the first. If a renderer ever paints a fact this function did not return, the hash
 * stops meaning what it claims — so panes render `lines`, never `facts` directly.
 *
 * 91-CA: what an approval's acts will do is painted by its own components (ChallengeActs, the queue's plan list). Its lines are
 * returned here all the same (`acts`), from the rules those components paint with, so the hash holds them; the list of lines leaves
 * them out. A test holds that what is painted and what is hashed say the same.
 *
 * ⚠ Trust level: CLIENT-ASSERTED, always, and stored and rendered as such (R5). It
 * is still decisive — a mismatch between what the server would render and what the
 * client says it rendered IS the finding — but it must never sit indistinguishably
 * beside a server-attested timestamp in a chain whose whole claim is provable intent.
 */

import { actFactsDiff, actFactsShowable, challengeActsShowable, factRows, readActFacts,
         type ActFacts, type ActPart } from '@/services/chat/actFacts'
import { challengePlanSteps } from '@/services/chat/approvalPlans'

export interface PresentedLine {
  /** Stable machine key — never translated, so a locale change moves `label`/`value`, not this. */
  key: string
  /** Exactly the label painted, in the viewer's locale. */
  label: string
  /** Exactly the value painted, including its unit — or the honest absence of one. */
  value: string
  /** painted by the components for an act's facts, not by the list of lines; not part of the hashed bytes */
  acts?: true
}

// ASCII unit/record separators, built by code point so this source stays plain text.
// Control characters ON PURPOSE: they cannot occur in a rendered label or value, so
// no line can impersonate a line boundary. A comma-joined hash would be forgeable by
// a counterparty name that contains a comma.
const US = String.fromCharCode(31)
const RS = String.fromCharCode(30)

/** The exact bytes that get hashed. Exported so a server-side re-render can be compared. */
export function canonicalPresentation(lines: PresentedLine[], locale: string): string {
  return [
    `locale${US}${locale}`,
    ...lines.map(l => `${l.key}${US}${l.label}${US}${l.value}`),
  ].join(RS)
}

/**
 * sha256 of the canonical presentation, hex.
 *
 * Returns null when the platform cannot compute one (`crypto.subtle` is undefined
 * outside a secure context). NULL IS THE HONEST ANSWER — the receipt then says the
 * client could not attest what it showed, which is a different and weaker claim than
 * silence, and a very different one from a hash that happens to match.
 */
export async function presentationHash(lines: PresentedLine[], locale: string): Promise<string | null> {
  const subtle = (globalThis.crypto && (globalThis.crypto as any).subtle) || null
  if (!subtle) return null
  try {
    const bytes = new TextEncoder().encode(canonicalPresentation(lines, locale))
    const digest = await subtle.digest('SHA-256', bytes)
    return Array.from(new Uint8Array(digest)).map(b => b.toString(16).padStart(2, '0')).join('')
  } catch {
    return null
  }
}

/** The version of THIS renderer. Bumped when the set or order of lines changes, or the words of a line in any bundle
 *  (each line's label is hashed) —
 *  a hash mismatch across a render_version boundary is expected, not a finding.
 *  /2 (§MEMBERSHIP, 2026-10-02): a member's binding vote or commons ballot is shown with what it decides (the
 *  proposal and the choice, or the season and the points), and the verb falls back to the facts' `action`.
 *  /3 (V0683 83-DZ): a money decision shows the hand acting for the agent, when one acts.
 *  /4 (91-IN): a chat decision is named by what was asked (a choice, a plan going on, a change of a step), and a change
 *  shows both acts.
 *  /5 (91-CA): a chat decision's lines hold what each act will do, and every step of a plan. */
export const RENDER_VERSION = 'cockpit-decision/5'

type T = (key: string, fallback: string) => string

/**
 * The lines a human is shown for one decision, in paint order.
 *
 * §FACTS2 makes `currency` present on new challenges and absent on legacy ones. The
 * unit-unrecorded case is rendered as a VALUE here, not omitted, because "this
 * amount declared no unit" is itself part of what the human saw and has to be part
 * of what they are held to.
 */
export function buildPresentation(facts: Record<string, any>, t: T): PresentedLine[] {
  const lines: PresentedLine[] = []
  const push = (key: string, label: string, value: string | null | undefined) => {
    if (value === null || value === undefined || value === '') return
    lines.push({ key, label, value })
  }

  push('verb', t('cockpit.shown.action', 'Action'), String(facts.verb || facts.action_type || facts.action || ''))

  // V0650 (l): a decision on approval requests in an org room names what it decides, request by request, and the
  // artifacts' hashes; the decider confirms exactly these lines.
  if (facts.action === 'chat.approval') {
    // 91-IN: the word of the decision that was asked, never "Deny" for another one: a choice, a stopped plan that goes on
    // (`resume`) and a change of a step (`amend:<id>`) ask for the same confirmation
    const d = String(facts.decision || '')
    push('decision', t('cockpit.shown.decision', 'Decision'),
         d === 'approve' ? t('cockpit.shown.approve', 'Approve')
           : d === 'deny' ? t('cockpit.shown.deny', 'Deny')
             : d === 'choose' ? t('cockpit.shown.chooseOption', 'Choose an option')
               : d === 'resume' ? t('cockpit.shown.goOn', 'Go on after a failed step')
                 : d.startsWith('amend:') ? t('cockpit.shown.acceptChange', 'Accept a change of one step') : d)
    // a change is confirmed by both acts: what the step opens now and what it would open instead, each with its hash's end
    const change = facts.amendment as { step?: number; old?: { label?: string; sha256_tail?: string }; new?: { label?: string; sha256_tail?: string } } | undefined
    if (change) {
      const act = (a?: { label?: string; sha256_tail?: string }) => (a?.label ? `${a.label} (…${a.sha256_tail || ''})` : null)
      push('change_step', t('cockpit.shown.changeStep', 'Step'), change.step ? String(change.step) : null)
      push('change_now', t('cockpit.shown.changeNow', 'Opens now'), act(change.old))
      push('change_new', t('cockpit.shown.changeNew', 'Would open instead'), act(change.new))
    }
    const titles = Array.isArray(facts.titles) ? facts.titles.map((x: unknown) => String(x)).filter(Boolean) : []
    push('requests', t('cockpit.shown.requests', 'Requests'), titles.join(' · '))
    const shas = Array.isArray(facts.artifact_sha256) ? facts.artifact_sha256.map((x: unknown) => String(x).slice(0, 12)) : []
    push('artifacts', t('cockpit.shown.artifacts', 'Artifacts (sha256)'), shas.join(' · '))
    if (facts.production_impact) push('production', t('cockpit.shown.production', 'Affects production'), t('cockpit.shown.yes', 'Yes'))
  }

  // §MEMBERSHIP: a binding vote (kind governance.vote) or a commons ballot (kind commons.ballot) carries what it
  // decides; the member signs exactly these lines, so each one is part of what they are held to. Only those two
  // kinds get them: a money decision renders exactly the lines it always had.
  const governing = facts.kind === 'governance.vote' || facts.kind === 'commons.ballot'
  if (governing && (facts.proposal_title || facts.proposal_id)) {
    const id = facts.proposal_id !== undefined && facts.proposal_id !== null ? `#${facts.proposal_id}` : ''
    push('proposal', t('cockpit.shown.proposal', 'Proposal'), [id, facts.proposal_title].filter(Boolean).join(' '))
  }
  if (governing && (facts.choice === 'for' || facts.choice === 'against')) {
    push('choice', t('cockpit.shown.choice', 'Your vote'),
         facts.choice === 'for' ? t('cockpit.shown.choiceFor', 'For') : t('cockpit.shown.choiceAgainst', 'Against'))
  }
  if (governing && facts.season_id !== undefined && facts.season_id !== null) {
    push('season', t('cockpit.shown.season', 'Commons season'), [`#${facts.season_id}`, facts.season_title].filter(Boolean).join(' '))
  }
  if (governing && facts.total_points !== undefined && facts.total_points !== null) {
    push('points', t('cockpit.shown.points', 'Points given'), String(facts.total_points))
  }
  if (governing) {
    push('weight', t('cockpit.shown.weight', 'Vote weight'), facts.weight ? String(facts.weight) : null)
    push('registry', t('cockpit.shown.registry', 'Registry'), facts.registry ? String(facts.registry) : null)
  }

  const amount = facts.amount
  if (amount !== null && amount !== undefined && amount !== '') {
    const ccy = String(facts.currency || '').trim()
    push('amount', t('cockpit.shown.amount', 'Amount'),
         ccy ? `${amount} ${ccy}` : `${amount} ${t('cockpit.decisions.unitUnrecorded', 'unit unrecorded')}`)
  }

  if ('counterparty_did' in facts) {
    const cp = facts.counterparty_did
    push('counterparty', t('cockpit.shown.counterparty', 'Counterparty'),
         cp ? String(cp) : t('cockpit.shown.noCounterparty', 'none at this stage'))
  }
  push('counterparty_home', t('cockpit.shown.counterpartyHome', 'Counterparty home'),
       facts.counterparty_home_registry ? String(facts.counterparty_home_registry) : null)
  push('action_ref', t('cockpit.shown.reference', 'Reference'), facts.action_ref ? String(facts.action_ref) : null)
  push('agent', t('cockpit.shown.agent', 'Acting agent'), facts.agent_did ? String(facts.agent_did) : null)
  // V0683 83-DZ: the hand acting for the agent is one of the facts confirmed (the liability gate's own question)
  push('hand', t('cockpit.shown.hand', 'Through its hand'), facts.acting_hand_did ? String(facts.acting_hand_did) : null)
  push('mandate', t('cockpit.shown.mandate', 'Under mandate'), facts.mandate_id ? String(facts.mandate_id) : null)
  if (facts.action === 'chat.approval') pushActLines(facts, t, lines)
  return lines
}

/** 91-CA: in paint order, what ChallengeActs and then the queue's plan list show of the acts. A heading is the label of the lines it
 *  stands over, or a line of its own where it stands alone. */
function pushActLines(facts: Record<string, any>, t: T, lines: PresentedLine[]): void {
  const add = (key: string, label: string, value: string) => { if (value) lines.push({ key, label, value, acts: true }) }
  const rows = (v: unknown): any[] => (Array.isArray(v) ? v.filter(x => x && typeof x === 'object') : [])
  const names = { where: t('ourstate.act.where', 'Where'), version: t('ourstate.act.version', 'Version'),
                  way_back: t('ourstate.act.wayBack', 'Way back'), starts: t('ourstate.act.starts', 'Starts') }
  const notStated = t('ourstate.act.notStated', 'not stated')
  const none = t('ourstate.act.none', 'This act states no facts.')
  const set = (key: string, shown: ActFacts, head: string, marks: { parts: Set<ActPart> } | null) => {
    shown.does.forEach((line, i) => add(`${key}_does${i + 1}`, head, line))
    for (const r of factRows(shown, marks, notStated)) add(`${key}_${r.part}`, names[r.part], r.value)
  }
  const acts = rows(facts.acts)
  const steps = challengePlanSteps(facts)
  if (!challengeActsShowable(facts)) {
    add('acts_old', '', t('ourstate.act.olderPage', 'This page is older than the act’s facts. Reload it, then try again.'))
  } else {
    acts.forEach((a, i) => {
      const shown = readActFacts(a.act_facts)
      if (acts.length > 1) add(`act${i + 1}_title`, '', String(a.title || ''))
      if (shown) {
        set(`act${i + 1}`, shown, t('ourstate.act.head', 'What it will do'), null)
        add(`act${i + 1}_only`, '', t('ourstate.act.only', 'The act can only start with exactly these facts.'))
      } else if (a.production) add(`act${i + 1}_none`, '', none)
    })
    if (facts.production_impact && !acts.length && !steps.length && !facts.amendment) add('acts_none', '', none)
    const now = readActFacts(facts.amendment?.new?.act_facts)
    const before = readActFacts(facts.amendment?.old?.act_facts)
    if (now || before) {
      const marks = now && before ? actFactsDiff(before, now) : null
      add('now_title', '', t('ourstate.act.now', 'Asked now'))
      if (now) set('now', now, '', marks)
      else add('now_none', '', none)
      add('before_title', '', t('ourstate.act.before', 'Approved before'))
      if (before) set('before', before, '', marks)
      else add('before_none', '', none)
      if (now) add('change_only', '', t('ourstate.act.onlyChange', 'If you accept, the step can only start with exactly the new facts.'))
    }
  }
  steps.forEach((s, i) => {
    const key = `step${i + 1}`
    add(`${key}_label`, '', `${s.step}. ${s.label}`)
    if (s.kind === 'restore') add(`${key}_restore`, '', t('cockpit.decide.planRestore', 'restore'))
    if (s.production) add(`${key}_production`, '', t('cockpit.decide.planProduction', 'production'))
    add(`${key}_sha`, '', `…${s.sha256_tail}`)
    const shown = readActFacts(s.act_facts)
    if (shown) set(key, shown, '', null)
    else if (s.production && actFactsShowable(s.act_facts)) add(`${key}_none`, '', none)
  })
  if (steps.some(s => readActFacts(s.act_facts))) {
    add('steps_only', '', t('ourstate.act.onlySteps', 'Each step can only start with exactly its own facts.'))
  }
}
