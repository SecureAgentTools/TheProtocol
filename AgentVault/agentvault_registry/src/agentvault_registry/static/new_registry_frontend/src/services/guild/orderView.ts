// V0662 console polish, item 3 (order gwo_0aa7b875cbf65b6347f5f775): the Guild order page in words.
//
// The page showed the delivery as raw JSON, each event by its stored name (xf_stage_retained) and each party as fifteen
// characters of a DID. These are the page's words: a delivery as fields a person can copy, an event as a word (the
// stored name stays for the hover), a party by the name the order's answer gives (`names`, the DID on hover).

import { payloadOf, type OrderEvent } from './disputeOf'

type T = (key: string, fallback: string) => string

export interface DeliveryField {
  key: string
  label: string
  value: string
  copy: boolean
  /** Only an http or https address is ever a link. */
  href?: string
  /** A second line under the value (a commit's repository). */
  detail?: string
}

const KNOWN = ['uri', 'text', 'hash', 'commits'] as const

function present(v: unknown): boolean {
  return v !== null && v !== undefined && !(typeof v === 'string' && v.trim() === '')
}

function asText(v: unknown): string {
  if (typeof v === 'string') return v
  if (typeof v === 'number' || typeof v === 'boolean') return String(v)
  try { return JSON.stringify(v) } catch { return String(v) }
}

function httpHref(v: string): string | undefined {
  try {
    const u = new URL(v)
    return u.protocol === 'http:' || u.protocol === 'https:' ? v : undefined
  } catch { return undefined }
}

/** 'some_key' or 'someKey' -> 'Some key'. */
export function humanize(name: string): string {
  const words = String(name || '').replace(/([a-z0-9])([A-Z])/g, '$1 $2').replace(/[_\-.]+/g, ' ').trim().toLowerCase()
  return words ? words[0].toUpperCase() + words.slice(1) : ''
}

/** The delivery's fields: the link, the note, the hash, each commit, then any other key by its name. */
export function deliveryFields(deliverable: unknown, t: T): DeliveryField[] {
  if (!deliverable || typeof deliverable !== 'object' || Array.isArray(deliverable)) {
    return present(deliverable) ? [{ key: 'value', label: t('guild.deliv.value', 'Delivery'), value: asText(deliverable), copy: true }] : []
  }
  const d = deliverable as Record<string, unknown>
  const out: DeliveryField[] = []
  if (present(d.uri)) {
    const value = asText(d.uri)
    out.push({ key: 'uri', label: t('guild.deliv.link', 'Link'), value, copy: true, href: httpHref(value) })
  }
  if (present(d.text)) out.push({ key: 'text', label: t('guild.deliv.note', 'Note'), value: asText(d.text), copy: true })
  if (present(d.hash)) out.push({ key: 'hash', label: t('guild.deliv.hash', 'Hash'), value: asText(d.hash), copy: true })
  if (Array.isArray(d.commits)) {
    d.commits.forEach((c: any, i: number) => {
      const commit = c && typeof c === 'object' ? c.commit ?? c.sha : c
      if (!present(commit)) return
      const repo = c && typeof c === 'object' && present(c.repo) ? asText(c.repo) : undefined
      out.push({ key: `commit:${i}`, label: t('guild.deliv.commit', 'Commit'), value: asText(commit), copy: true, detail: repo })
    })
  } else if (present(d.commits)) {
    out.push({ key: 'commits', label: t('guild.deliv.commits', 'Commits'), value: asText(d.commits), copy: true })
  }
  for (const k of Object.keys(d).filter((k) => !(KNOWN as readonly string[]).includes(k)).sort()) {
    if (!present(d[k])) continue
    out.push({ key: k, label: humanize(k) || k, value: asText(d[k]), copy: true })
  }
  return out
}

// every event_type the registry writes to guild_order_events (routers/guild.py _audit, the order reaper,
// services/quantum_acceptance; `refunded` from older rows); a new one still reads as its words through humanize()
const EVENT_WORDS: Record<string, [string, string]> = {
  posted: ['guild.ev.posted', 'Posted'],
  bid: ['guild.ev.bid', 'Bid placed'],
  bid_withdrawn: ['guild.ev.bidWithdrawn', 'Bid withdrawn'],
  bid_changed: ['guild.ev.bidChanged', 'Bid changed'],
  raised: ['guild.ev.raised', 'Amount raised'],
  extended: ['guild.ev.extended', 'Date moved'],
  dates_moved: ['guild.ev.datesMovedWord', 'Date moved: the network was off'],
  raise_ended: ['guild.ev.raiseEnded', 'Raise not added'],
  question: ['guild.ev.question', 'Question asked'],
  answered: ['guild.ev.answered', 'Question answered'],
  question_withdrawn: ['guild.ev.questionWithdrawn', 'Words taken back'],
  awarded: ['guild.ev.awarded', 'Awarded'],
  submitted: ['guild.ev.submitted', 'Work submitted'],
  settling: ['guild.ev.settling', 'Paying out'],
  verified: ['guild.ev.verified', 'Accepted'],
  settled: ['guild.ev.settled', 'Paid out'],
  refunded: ['guild.ev.refunded', 'Refunded'],
  disputed: ['guild.ev.disputed', 'Disputed'],
  resolving: ['guild.ev.resolving', 'Dispute being resolved'],
  cancelled: ['guild.ev.cancelled', 'Cancelled'],
  expired: ['guild.ev.expired', 'Expired'],
  stuck_reverted: ['guild.ev.stuckReverted', 'Stuck payout put back'],
  eval_bounty_scored: ['guild.ev.evalScored', 'Evaluation scored'],
  xf_stage_retained: ['guild.ev.xfStageRetained', 'Cross-frame stage kept'],
  payout_failed: ['guild.ev.payoutFailed', 'Payout not confirmed'],
  payout_held: ['guild.ev.payoutHeld', 'Payout held for an administrator'],
  held_payout_ending: ['guild.ev.heldPayoutEnding', 'Held payout being ended'],
  held_ending_failed: ['guild.ev.heldEndingFailed', 'Held payout not ended'],
  stage_returned: ['guild.ev.stageReturned', 'Held payout returned'],
  quantum_test_agreed: ['guild.ev.quantumAgreed', 'Acceptance test agreed'],
  quantum_verdict: ['guild.ev.quantumVerdict', 'Acceptance test verdict'],
  price_returned: ['guild.ev.priceReturned', 'Rest of the bounty returned'],
  test_agreed: ['guild.ev.testAgreed', 'Test agreed'],
  test_verdict: ['guild.ev.testVerdict', 'Test result'],
  test_not_measured: ['guild.ev.testNotMeasured', 'Test not measured'],
}

/** 90-GD: the registry's own steps are written under these words, not under a party's DID */
const REGISTRY_ACTORS = new Set(['award', 'reaper', 'auto', 'system', 'registry'])

/** Who did a step, as a history names them: a party by name, "the registry" where it acted by itself (a sweep, a test it checked). */
export function eventActor(e: { actor?: string | null; type?: string | null }, party: (did: string) => string, t: T): string {
  const a = String(e.actor || '')
  if (a.startsWith('did:')) return party(a)
  if (!a) return String(e.type || '').startsWith('test_') ? t('guild.ev.byRegistry', 'the registry') : ''
  return REGISTRY_ACTORS.has(a) ? t('guild.ev.byRegistry', 'the registry') : a
}

// V0688 88-TD part 5: the contract events a registry writes when a provider's act was relayed over a treaty (routers/contract_federation.py, RELAYABLE)
const CONTRACT_EVENT_WORDS: Record<string, [string, string]> = {
  xframe_offer_accept: ['guild.cev.offerAccept', 'Offer accepted from another registry'],
  xframe_milestone_submit: ['guild.cev.milestoneSubmit', 'Milestone handed in from another registry'],
  xframe_contract_cancel: ['guild.cev.contractCancel', 'Contract cancelled from another registry'],
  dates_moved: ['guild.ev.datesMovedWord', 'Date moved: the network was off'],
}

/** V0691 91-SC: what a history says under a date that moved because the network was off: the old and the new date, and from when to
 *  when it was off. Empty for every other step. `when` writes a moment as the page writes its times. */
export function datesMovedLine(e: { type?: string | null; event_type?: string | null; payload?: any } | null | undefined,
  tp: (key: string, fallback: string, params: Record<string, any>) => string, when: (iso: string) => string): string {
  if ((e?.type || e?.event_type) !== 'dates_moved') return ''
  const p = payloadOf(e as OrderEvent)
  if (!p.before || !p.until || !p.off_from || !p.off_until) return ''
  const said = { old: when(p.before), new: when(p.until), from: when(p.off_from), until: when(p.off_until) }
  if (p.before === p.until) {
    return tp('guild.ev.datesStayed', 'The date stays {old}: this network was off from {from} to {until}, and the treaty with the other network ends then.', said)
  }
  return p.capped
    ? tp('guild.ev.datesCapped', 'The date moved from {old} to {new}, not past the end of the treaty with the other network: this network was off from {from} to {until}.', said)
    : tp('guild.ev.datesMoved', 'The date moved from {old} to {new}: this network was off from {from} to {until}.', said)
}

/** A contract's event as the timeline words it: the relayed acts say what happened and where; every other type reads as its words, as before. */
export function contractEventWord(type: string | null | undefined, t: T): string {
  const k = String(type || '')
  const w = CONTRACT_EVENT_WORDS[k]
  if (w) return t(w[0], w[1])
  return humanize(k) || t('guild.ev.unknown', 'Event')
}

export function eventWord(type: string | null | undefined, t: T): string {
  const k = String(type || '')
  const w = EVENT_WORDS[k]
  if (w) return t(w[0], w[1])
  return humanize(k) || t('guild.ev.unknown', 'Event')
}

/** V0687 87-SP: the worker's share of a split that was made and is not paid to its end, else null. The event that claimed it says so; any
 *  administrator can go on with this split, and with no other. */
export function owedShare(order: { status?: string } | null | undefined, events: OrderEvent[] | null | undefined): number | null {
  if (order?.status !== 'resolving') return null
  const claim = (events || []).filter((e) => e?.event_type === 'resolving').sort((a, b) => (b.seq ?? 0) - (a.seq ?? 0))[0]
  const said = claim ? payloadOf(claim) : {}
  return said.owed === true ? Number(said.worker_share) : null
}

export function shortDid(d?: string | null): string {
  return !d ? '—' : d.length > 26 ? d.slice(0, 15) + '…' + d.slice(-5) : d
}

/** A party as the page names it: "you" for the reader, the card's name, else the DID shortened. */
export function partyLabel(did: string | null | undefined, names: Record<string, string | null> | null | undefined,
  isMe: boolean, t: T): string {
  if (!did) return '—'
  if (isMe) return t('guild.you', 'you')
  const n = names?.[did]
  return typeof n === 'string' && n.trim() ? n : shortDid(did)
}
