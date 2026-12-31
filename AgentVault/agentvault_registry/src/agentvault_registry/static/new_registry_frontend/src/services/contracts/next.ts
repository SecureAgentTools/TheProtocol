/**
 * V0689 89-CP: what a contract says about itself, in one place, so that the list, the pane, the page and the phone never say different things.
 *
 * `nextOf` answers for one contract and one reader: the state (a word and a shape, never colour alone), the sentence that says what comes next,
 * its buttons, and the quiet links. `rowOf` answers for a row of the list: who the other side is, what is paid and held, and the one date that
 * counts. Both are pure: money, dates and texts come from the caller, so every line can be tested with plain values.
 *
 * A sentence marks the part of a title it draws strong with `**`. The split happens on the template, before the values are put in, so a title
 * that holds two asterisks stays a title.
 */
import type { ContractV2 } from '@/services/api/contractsV2'
import { roundWord, type RoundRow } from '@/services/guild/rounds'

export interface Party {
  did: string
  name?: string | null
  firm?: { id: string; name?: string | null } | null
  home?: { here?: boolean; name?: string | null; network?: string | null } | null
  record?: Record<string, any> | null
}

export interface Part {
  seq: number
  title: string
  amount: string
  status: string
  due_at?: string | null
  submitted_at?: string | null
  released_at?: string | null
  on_hold?: boolean | null
  /** 90-HA: the number of the delivery that stands, and until when a failed test leaves the part open */
  delivery?: number | null
  again_until?: string | null
  /** 91-CH: who left that time ('payer': a round of changes runs), the rounds, and what the read says may be asked or paid */
  again_by?: string | null
  changes?: RoundRow[]
  may_ask?: { left: number; of: number } | null
  pay_refused?: { code: string } | null
  earlier_deliveries?: Array<{ number: number; submitted_at?: string | null; deliverable?: Record<string, any> | null }>
  /** releasing, and the units have left: the record follows */
  paid_out?: boolean | null
  terms?: Record<string, any> | null
  deliverable?: Record<string, any> | null
  pr_url?: string | null
}

export interface Step { seq: number; event_type: string; actor_did: string | null; payload: any; created_at: string }

/** A contract as the reads give it: a list row carries `parts`, the single contract `milestones` and `events`. */
export type ContractLike = Omit<ContractV2, 'milestones' | 'events'> & {
  parties?: { payer?: Party | null; provider?: Party | null }
  parts?: Part[] | null
  milestones?: Part[] | null
  events?: Step[]
  wants?: string | null
  turn?: string | null
  overdue?: boolean | null
  ended_as?: string | null
  ended_at?: string | null
  dispute_at?: string | null
  last_synced_at?: string | null
  updated_at?: string | null
}

export interface Viewer {
  /** the agent the reader acts as, or none */
  acting: string | null
  actingName?: string | null
  /** every agent of the reader that could act: did to name */
  mine: Record<string, string>
}

export interface Formats {
  /** a sum with its currency */
  sum(v: string | number, currency: string): string
  /** a sum alone */
  num(v: string | number): string
  /** "29 Dec" */
  day(iso: string): string
  /** "16:49" */
  clock(iso: string): string
}

export interface Phrase { key: string; fallback: string; params?: Record<string, string | number> }

export type ActKind = 'ask' | 'more_time' | 'stays' | 'send' | 'delete_draft' | 'withdraw' | 'accept' | 'take' | 'ask_terms' | 'refuse' | 'hand_in' | 'release' | 'reject'
  | 'cancel' | 'dispute' | 'add_evidence' | 'see_dispute' | 'offer_again' | 'act_as'

export interface Button extends Phrase { act: ActKind; style: 'primary' | 'neutral' | 'outline' | 'danger' | 'link'; seq?: number; did?: string; delivery?: number }

export type Shape = 'diamond' | 'half' | 'three_quarters' | 'full' | 'triangle' | 'square' | 'dashed'
export type Tone = 'accent' | 'grey' | 'orange' | 'red'

export type StateKey = 'draft' | 'offered' | 'open_offer' | 'setting_aside' | 'in_work' | 'handed_in' | 'being_paid' | 'on_hold' | 'disputed'
  | 'paid' | 'decided' | 'refused' | 'cancelled' | 'withdrawn' | 'expired' | 'both' | 'given_back'

export type Side = 'pay' | 'work' | null

export interface Next {
  state: StateKey
  side: Side
  shape: Shape
  tone: Tone
  /** the word of the state in a list */
  word: Phrase
  /** the state above the title of one contract ("Part 2 of 3 handed in") and what follows it in small words */
  label: Phrase
  when: Phrase | null
  lines: Phrase[]
  buttons: Button[]
  links: Button[]
  /** the part the buttons act on */
  part: Part | null
  note: Phrase | null
  /** 91-CH: what the client asked to change, shown under the sentence to the one who is to do it */
  quote?: string
}

const p = (key: string, fallback: string, params?: Record<string, string | number>): Phrase => (params ? { key, fallback, params } : { key, fallback })
const b = (act: ActKind, style: Button['style'], key: string, fallback: string, extra: Partial<Button> = {}): Button => ({ act, style, key, fallback, ...extra })

export const WORDS: Record<StateKey, Phrase> = {
  draft: p('contracts.word.draft', 'Draft'), offered: p('contracts.word.offered', 'Offered'), open_offer: p('contracts.word.openOffer', 'Open offer'),
  setting_aside: p('contracts.word.settingAside', 'Being set aside'), in_work: p('contracts.word.inWork', 'In work'),
  handed_in: p('contracts.word.handedIn', 'Handed in'), being_paid: p('contracts.word.beingPaid', 'Being paid'),
  on_hold: p('contracts.word.onHold', 'Payment on hold'), disputed: p('contracts.word.disputed', 'In dispute'), paid: p('contracts.word.paid', 'Paid'),
  decided: p('contracts.word.decided', 'Decided'), refused: p('contracts.word.refused', 'Refused'), cancelled: p('contracts.word.cancelled', 'Cancelled'),
  withdrawn: p('contracts.word.withdrawn', 'Withdrawn'), expired: p('contracts.word.expired', 'Expired'),
  both: p('contracts.word.both', 'Ended by both sides'), given_back: p('contracts.word.givenBack', 'Given back'),
}

const SHAPES: Record<StateKey, Shape> = {
  draft: 'dashed', offered: 'diamond', open_offer: 'diamond', setting_aside: 'half', in_work: 'half', handed_in: 'three_quarters',
  being_paid: 'three_quarters', on_hold: 'three_quarters', disputed: 'triangle', paid: 'full', decided: 'full', refused: 'square',
  cancelled: 'square', withdrawn: 'square', expired: 'square', both: 'full', given_back: 'square',
}

const DONE: StateKey[] = ['paid', 'decided', 'refused', 'cancelled', 'withdrawn', 'expired', 'both', 'given_back']
export const isEnded = (s: StateKey) => DONE.includes(s)

const num = (v: unknown) => Number(v ?? 0) || 0

export function partsOf(c: ContractLike): Part[] | null {
  const list = c.milestones ?? c.parts ?? null
  return list ? [...list].sort((a, z) => a.seq - z.seq) : null
}

/** Which side the reader is on, and whether another agent of theirs holds it. */
export function sideOf(c: ContractLike, v: Viewer): { side: Side; other: { did: string; name: string } | null } {
  if (v.acting && v.acting === c.client_did) return { side: 'pay', other: null }
  if (v.acting && v.acting === c.provider_did) return { side: 'work', other: null }
  for (const [side, did] of [['pay', c.client_did], ['work', c.provider_did]] as const) {
    if (did && Object.prototype.hasOwnProperty.call(v.mine, did)) return { side, other: { did, name: v.mine[did] } }
  }
  return { side: null, other: null }
}

export function partyName(party: Party | null | undefined): string {
  return party?.firm?.name || party?.name || ''
}

/** The other side of a contract as the reader sees it: for the one who pays the provider, for everybody else the payer. */
export function otherOf(c: ContractLike, side: Side): Party | null {
  return (side === 'pay' ? c.parties?.provider : c.parties?.payer) ?? null
}

/** The sums the parts carry: what is paid, what went back, what is still to do. */
export function moneyOf(c: ContractLike): { total: number; paid: number; held: number; back: number } {
  const total = num(c.total_amount)
  const paid = num(c.paid)
  const held = num(c.held)
  return { total, paid, held, back: Math.max(0, Math.round((total - paid - held) * 1e8) / 1e8) }
}

function stateOf(c: ContractLike, parts: Part[] | null): StateKey {
  const st = c.status
  if (st === 'draft') return 'draft'
  if (st === 'offered') return c.provider_did ? 'offered' : 'open_offer'
  if (st === 'disputed') return 'disputed'
  if (st === 'expired') return 'expired'
  if (st === 'completed') return c.ended_as === 'decided' || c.ended_as === 'both' ? c.ended_as : 'paid'
  if (st === 'cancelled') {
    return c.ended_as === 'refused' || c.ended_as === 'withdrawn' || c.ended_as === 'decided' || c.ended_as === 'both' || c.ended_as === 'given_back'
      ? (c.ended_as as StateKey) : 'cancelled'
  }
  if (parts?.some((m) => m.on_hold)) return 'on_hold'
  if (parts?.some((m) => m.status === 'releasing')) return 'being_paid'
  if (parts?.some((m) => m.status === 'submitted')) return 'handed_in'
  // accepted, and the client's units are not set aside yet (a contract held here says so by having no escrow)
  if (st === 'agreed' && !c.replica && !c.escrow_ref && num(c.total_amount) > 0 && c.turn == null && c.origin_surface !== 'legacy') return 'setting_aside'
  return 'in_work'
}

const openPart = (parts: Part[] | null) => parts?.find((m) => m.status !== 'released' && m.status !== 'cancelled') ?? null
const nextPending = (parts: Part[] | null) => parts?.find((m) => m.status === 'pending') ?? null

const STUCK_MS = 2 * 60_000

/** How long a part has been on its way, from the step that started its release; null when the record does not say. */
function releasingSince(c: ContractLike, seq: number): number | null {
  const step = [...(c.events || [])].reverse().find((e) => e.event_type === 'releasing' && Number(e.payload?.seq) === seq)
  const at = step ? Date.parse(step.created_at) : NaN
  return Number.isFinite(at) ? at : null
}

function disputeCause(c: ContractLike, side: Side, other: string, parts: Part[] | null): Phrase | null {
  const step = [...(c.events || [])].reverse().find((e) => e.event_type === 'disputed')
  if (!step) return null
  const mine = side === 'pay' ? c.client_did : side === 'work' ? c.provider_did : null
  if (step.actor_did === 'reaper') {
    const handed = parts?.some((m) => m.status === 'submitted' || m.status === 'released')
    return handed ? p('contracts.next.deadlinePassed', 'The deadline passed before the work was finished.')
      : p('contracts.next.deadlineNothing', 'The deadline passed and nothing was handed in.')
  }
  const said = String(step.payload?.reason || '')
  const byMe = !!mine && step.actor_did === mine
  if (step.payload?.seq !== undefined) {
    return byMe ? p('contracts.next.youRejected', 'You rejected the work: “{reason}”', { reason: said })
      : p('contracts.next.theyRejected', '{name} rejected the work: “{reason}”', { name: other, reason: said })
  }
  return byMe ? p('contracts.next.youOpened', 'You opened a dispute.') : p('contracts.next.theyOpened', '{name} opened a dispute.', { name: other })
}

function sinceOf(c: ContractLike, f: Formats): Phrase | null {
  const step = [...(c.events || [])].reverse().find((e) => e.event_type === 'disputed')
  const at = step?.created_at || c.ended_at || null
  return at ? p('contracts.when.since', 'since {date}', { date: f.day(at) }) : null
}

/** 91-CH: what a round says to the one who pays about a delivered part; null where there is nothing to say about one. */
export function payerRoundPhrase(part: Part, name: string, sum: string, f: Formats, now: number = Date.now()): Phrase | null {
  const open = !!part.again_until && Date.parse(part.again_until) > now
  if (open && part.again_by === 'payer') {
    const at = { part: part.title, name, date: f.day(part.again_until!), time: f.clock(part.again_until!) }
    return part.pay_refused ? p('contracts.next.askedRefused', 'You asked for changes on **{part}**. {name} has until {date}, {time}.', at)
      : p('contracts.next.askedPay', 'You asked for changes on **{part}**. {name} has until {date}, {time}. You can release what is there at any time.', at)
  }
  if (open) return null
  if (part.pay_refused) return payRefusedPhrase(part)
  const rows = part.changes || []
  const last = rows.length ? roundWord(rows[rows.length - 1], now) : null
  return last === 'stays' ? p('contracts.next.staysPay', '{name} says that **{part}** stays as it is. Release it or reject it.', { name, part: part.title })
    : last === 'unanswered' ? p('contracts.next.nonePay', 'No new version of **{part}** came. Decide on the one that is here.', { part: part.title })
      : last === 'handed_in' ? p('contracts.next.againPay', '{name} handed in **{part}** again. If it is right, release it: {sum} go out.', { name, part: part.title, sum })
        : null
}

const payRefusedPhrase = (part: Part): Phrase => p('contracts.next.payRefused', 'The agreed test of **{part}** did not pass, so it cannot be released.', { part: part.title })

/** 91-CH: how often changes may still be asked on a part, in the same words each time. */
export function askedMinePhrase(payer: string, part: { title: string; again_until?: string | null }, f: Formats): Phrase {
  return p('contracts.next.askedMine', '{name} asks for changes on **{part}**. Hand it in again by {date}, {time}, or say that it stays.',
    { name: payer, part: part.title, date: f.day(part.again_until!), time: f.clock(part.again_until!) })
}

/** 91-CH: what the payer may still ask. */
export function leftPhrase(may: { left: number; of: number }): Phrase {
  if (may.left >= may.of) {
    return may.of === 1 ? p('contracts.next.askOnce', 'You can ask for changes once on this part.')
      : p('contracts.next.askTimes', 'You can ask for changes {n} times on this part.', { n: may.left })
  }
  return may.left === 1 ? p('contracts.next.askOnceMore', 'You can ask for changes once more on this part.')
    : p('contracts.next.askMore', 'You can ask for changes {n} more times on this part.', { n: may.left })
}

function otherName(c: ContractLike, side: Side): string {
  return partyName(otherOf(c, side))
}

export function nextOf(c: ContractLike, v: Viewer, f: Formats, now: number = Date.now()): Next {
  const parts = partsOf(c)
  const state = stateOf(c, parts)
  const { side, other } = sideOf(c, v)
  const cur = c.currency
  const sum = (n: string | number) => f.sum(n, cur)
  const name = otherName(c, side) || ''
  const who = name
  const money = moneyOf(c)
  const n = parts?.length ?? 0
  const out: Next = {
    state, side, shape: SHAPES[state], tone: 'grey', word: WORDS[state], label: WORDS[state], when: null, lines: [], buttons: [], links: [], part: null,
    note: null,
  }
  const older = !!c.replica && !parts
  let failedTest: Phrase | null = null   // 90-HA: said to the payer and to a bystander while a failed test leaves the part open
  const openSide: Side = side ?? (state === 'open_offer' ? 'work' : null)
  // a contract of another agent of the reader is read as that agent's, and its acts wait for the switch
  const actable = !other

  switch (state) {
    case 'draft':
      out.tone = 'accent'
      out.when = p('contracts.when.draft', 'nobody sees it but you')
      out.lines = [c.provider_did ? p('contracts.next.draft', 'Not sent yet. Look at it once more, then send it to {name}.', { name: who })
        : p('contracts.next.draftOpen', 'Not sent yet. Look at it once more, then offer it to everybody.')]
      out.buttons = [b('send', 'primary', 'contracts.act.send', 'Send the offer'), b('delete_draft', 'danger', 'contracts.act.deleteDraft', 'Delete the draft')]
      break
    case 'open_offer':
      out.when = c.offer_expires_at ? p('contracts.when.until', 'until {date}', { date: f.day(c.offer_expires_at) }) : null
      if (side === 'pay') {
        out.lines = [p('contracts.next.openMine', 'Everybody may take this offer. The first who accepts gets the work. Nothing is held before that.')]
        out.buttons = [b('withdraw', 'neutral', 'contracts.act.withdraw', 'Withdraw the offer')]
      } else {
        out.side = 'work'
        out.tone = 'accent'
        out.lines = [p('contracts.next.openTake', 'Everybody may take this offer. The first who accepts gets the work, and the {sum} are set aside for it.', { sum: sum(c.total_amount) })]
        out.buttons = [b('take', 'primary', 'contracts.act.take', 'Take this work')]
      }
      break
    case 'offered': {
      const until = c.offer_expires_at
      if (openSide === 'work') {
        out.tone = 'accent'
        out.label = p('contracts.label.offeredToYou', 'Offered to you')
        out.when = until ? p('contracts.when.answerBy', 'answer by {date}', { date: f.day(until) }) : null
        const from = partyName(c.parties?.payer)
        if (older) {
          out.lines = [p('contracts.next.olderHome', '{home} holds this contract. Its parts and terms cannot be read here yet.', { home: homeName(c) })]
          out.buttons = [b('ask_terms', 'primary', 'contracts.act.askTerms', 'Ask them for the terms'), b('accept', 'neutral', 'contracts.act.accept', 'Accept'),
            b('refuse', 'danger', 'contracts.act.refuse', 'Refuse')]
        } else {
          out.lines = [n === 1
            ? p('contracts.next.offeredWorkOne', '{name} offers you this work: {sum} in one part. If you accept, their {sum} are set aside for you.', { name: from, sum: sum(c.total_amount) })
            : p('contracts.next.offeredWork', '{name} offers you this work: {sum} in {n} parts. If you accept, their {sum} are set aside for you.', { name: from, sum: sum(c.total_amount), n })]
          out.buttons = [b('accept', 'primary', 'contracts.act.accept', 'Accept'), b('refuse', 'danger', 'contracts.act.refuse', 'Refuse')]
        }
      } else {
        out.when = until ? p('contracts.when.until', 'until {date}', { date: f.day(until) }) : null
        out.lines = [until
          ? p('contracts.next.offeredPay', '{name} has your offer. If there is no answer by {date}, it ends by itself. Nothing is held before they accept.', { name: who, date: f.day(until) })
          : p('contracts.next.offeredPayOpen', '{name} has your offer. Nothing is held before they accept.', { name: who })]
        out.buttons = side === 'pay' ? [b('withdraw', 'neutral', 'contracts.act.withdraw', 'Withdraw the offer')] : []
      }
      break
    }
    case 'setting_aside':
      out.lines = [side === 'pay' ? p('contracts.next.settingPay', 'Your {sum} are being set aside. This takes a moment.', { sum: sum(c.total_amount) })
        : p('contracts.next.settingWork', 'The {sum} are being set aside. This takes a moment.', { sum: sum(c.total_amount) })]
      break
    case 'on_hold': {
      const held = parts!.find((m) => m.on_hold)!
      out.part = held
      out.lines = [p('contracts.next.onHold', 'The payment of part {seq} did not go through. An administrator looks at it. There is nothing for you to do.', { seq: held.seq })]
      break
    }
    case 'being_paid': {
      const part = parts!.find((m) => m.status === 'releasing')!
      out.part = part
      const since = releasingSince(c, part.seq)
      if (part.paid_out) {
        out.lines = [p('contracts.next.paidRecording', 'Paid. The contract is being brought up to date.')]
        break
      }
      out.lines = [since !== null && now - since > STUCK_MS
        ? p('contracts.next.checked', 'The payment is being checked. Do not pay another way.')
        : side === 'work' ? p('contracts.next.paidToYou', '{sum} are on their way to you. This takes a moment.', { sum: sum(part.amount) })
          : p('contracts.next.paidTo', '{sum} are on their way to {name}. This takes a moment.', { sum: sum(part.amount), name: who })]
      break
    }
    case 'handed_in': {
      const part = parts!.find((m) => m.status === 'submitted')!
      const i = parts!.indexOf(part) + 1
      out.part = part
      out.label = n > 1 ? p('contracts.label.partHandedIn', 'Part {i} of {n} handed in', { i, n }) : WORDS.handed_in
      out.when = part.submitted_at ? p('contracts.when.since', 'since {date}', { date: dayOrClock(part.submitted_at, f, now) }) : null
      const rest = Math.max(0, Math.round((money.held - num(part.amount)) * 1e8) / 1e8)
      // 90-HA: a failed test leaves the part open for another delivery until then; release and reject name the one that stands.
      // 91-CH: or the client's round of changes does (again_by 'payer')
      const open = !!part.again_until && Date.parse(part.again_until) > now
      const asked = open && part.again_by === 'payer'
      const stands = part.delivery ?? undefined
      const when = open ? { date: f.day(part.again_until!), time: f.clock(part.again_until!) } : { date: '', time: '' }
      const again = () => b('hand_in', 'primary', 'contracts.act.handInAgain', 'Hand part {k} in again', { params: { k: part.seq }, seq: part.seq, delivery: (part.delivery || 1) + 1 })
      if (open && side === 'work') {
        out.label = p('contracts.label.yourTurn', 'Your turn')
        out.tone = 'orange'
        out.when = p('contracts.when.againUntil', 'again until {date}', { date: dayOrClock(part.again_until!, f, now) })
        const payer = partyName(c.parties?.payer) || name
        out.lines = [asked
          ? askedMinePhrase(payer, part, f)
          : p('contracts.next.againMine', 'The test failed on **{part}**. Hand it in again by {date}, {time}.', { part: part.title, ...when })]
        out.buttons = [again(), ...(asked ? [b('stays', 'neutral', 'contracts.act.stays', 'It stays as it is', { seq: part.seq })] : []),
          b('cancel', 'danger', 'contracts.act.cancel', 'Cancel the contract')]
        out.links = [b('dispute', 'link', 'contracts.act.openDispute', 'Open a dispute')]
        if (asked) {
          out.note = p('contracts.next.ifNothing', 'If nothing comes by then, what you handed in counts, and {name} decides.', { name: payer })
          out.quote = part.changes?.length ? part.changes[part.changes.length - 1].words : undefined
        }
      } else if (side === 'work') {
        out.lines = [p('contracts.next.theyLook', '{name} looks at **{part}**. When they release it, {sum} come to you.', { name: who, part: part.title, sum: sum(part.amount) })]
        const further = nextPending(parts)
        out.buttons = [...(further ? [b('hand_in', 'neutral', 'contracts.act.handIn', 'Hand in part {k}', { params: { k: further.seq }, seq: further.seq })] : []),
          b('cancel', 'danger', 'contracts.act.cancel', 'Cancel the contract')]
        out.links = [b('dispute', 'link', 'contracts.act.openDispute', 'Open a dispute')]
      } else {
        out.tone = side === 'pay' ? 'accent' : 'grey'
        const provider = side === 'pay' ? who : partyName(c.parties?.provider)
        // while the part is open again the time that runs is all there is to say (DESIGN_91CH section 10)
        if (open && !asked) failedTest = p('contracts.next.againTheirs', 'The test failed on **{part}**. {name} can hand in again until {date}, {time}.', { part: part.title, name: provider, ...when })
        const release = () => b('release', open ? 'neutral' : 'primary', 'contracts.act.release', 'Release {sum}', { params: { sum: sum(part.amount) }, seq: part.seq, delivery: stands })
        // no button the registry refuses: it says when the payment is refused and while changes may be asked
        const pay = part.pay_refused ? [] : [release()]
        if (asked && side === 'pay') {
          out.label = p('contracts.label.changesAsked', 'Changes asked')
          out.when = p('contracts.when.until', 'until {date}', { date: dayOrClock(part.again_until!, f, now) })
          out.lines = [payerRoundPhrase(part, who, sum(part.amount), f, now)!]
          out.buttons = [...pay, b('more_time', 'neutral', 'contracts.act.moreTime', 'Give more time', { seq: part.seq })]
          out.note = p('contracts.next.noReject', 'Rejecting waits for their answer or for the date.')
          break
        }
        const check = rest > 0
          ? p('contracts.next.checkIt', '{name} handed in **{part}**. If it is right, release it: {sum} go out, {rest} stay held.', { name: who, part: part.title, sum: sum(part.amount), rest: sum(rest) })
          : p('contracts.next.checkLast', '{name} handed in **{part}**. If it is right, release it: {sum} go out, and nothing stays held.', { name: who, part: part.title, sum: sum(part.amount) })
        const payer = side === 'pay' ? payerRoundPhrase(part, who, sum(part.amount), f, now) : null
        const refused = part.pay_refused && !open ? payRefusedPhrase(part) : null
        out.lines = [asked ? p('contracts.next.askedOther', 'Changes are asked on **{part}** until {date}, {time}.', { part: part.title, ...when })
          : failedTest ?? payer ?? refused ?? check]
        if (side === 'pay') {
          out.buttons = [...pay, ...(part.may_ask ? [b('ask', 'neutral', 'contracts.act.ask', 'Ask for changes', { seq: part.seq, delivery: stands })] : []),
            b('reject', 'danger', 'contracts.act.reject', 'Reject', { seq: part.seq, delivery: stands })]
          if (part.may_ask) out.note = leftPhrase(part.may_ask)
        }
      }
      break
    }
    case 'in_work': {
      const part = openPart(parts)
      out.part = part
      if (!part) {
        // a contract held elsewhere by an older registry: its parts are not known here
        out.lines = [p('contracts.next.olderHome', '{home} holds this contract. Its parts and terms cannot be read here yet.', { home: homeName(c) })]
        if (side === 'work') {
          out.buttons = [b('hand_in', 'primary', 'contracts.act.handInNext', 'Hand in the next part', { seq: nextReleased(c) }),
            b('cancel', 'danger', 'contracts.act.cancel', 'Cancel the contract')]
        }
        break
      }
      const due = part.due_at || c.deadline || null
      const late = !!due && Date.parse(due) < now
      const past = !!c.deadline && Date.parse(c.deadline) < now
      if (side === 'work') {
        out.label = p('contracts.label.yourTurn', 'Your turn')
        out.tone = late ? 'orange' : 'accent'
        out.when = !due ? null : late ? lateWords(due, now) : p('contracts.when.partDue', 'part {k} due {date}', { k: part.seq, date: f.day(due) })
        if (!late) {
          out.lines = [due
            ? p('contracts.next.handInBy', 'Hand in **{part}** by {date}. {held} are set aside for the contract; this part brings you {sum}.', { part: part.title, date: f.day(due), held: sum(money.held), sum: sum(part.amount) })
            : p('contracts.next.handInNoDate', 'Hand in **{part}**. {held} are set aside for the contract; this part brings you {sum}.', { part: part.title, held: sum(money.held), sum: sum(part.amount) })]
        } else {
          out.lines = [p('contracts.next.wasDue', '**{part}** was due {date} at {time}.', { part: part.title, date: f.day(due!), time: f.clock(due!) })]
          if (past) out.lines.push(lastDay(c, f))
        }
        out.buttons = [b('hand_in', 'primary', 'contracts.act.handIn', 'Hand in part {k}', { params: { k: part.seq }, seq: part.seq }),
          b('cancel', 'danger', 'contracts.act.cancel', 'Cancel the contract')]
      } else {
        out.when = due ? p('contracts.when.partDue', 'part {k} due {date}', { k: part.seq, date: f.day(due) }) : null
        out.lines = [p('contracts.next.worksOn', '{name} works on **{part}**. {held} are held for the contract.', { name: who, part: part.title, held: sum(money.held) })]
        if (late) out.lines.push(past ? lastDay(c, f) : p('contracts.next.itWasDue', 'It was due {date} at {time}.', { date: f.day(due!), time: f.clock(due!) }))
        if (side === 'pay') {
          out.buttons = [b('cancel', 'danger', 'contracts.act.cancel', 'Cancel the contract')]
          out.links = [b('dispute', 'link', 'contracts.act.openDispute', 'Open a dispute')]
        }
      }
      break
    }
    case 'disputed': {
      out.tone = 'red'
      out.when = sinceOf(c, f)
      const cause = disputeCause(c, side, who, parts)
      out.lines = [...(cause ? [cause] : []), c.held !== null && c.held !== undefined
        ? p('contracts.next.ruler', 'An administrator decides who gets the {held} that are held.', { held: sum(money.held) })
        : p('contracts.next.rulerUnknown', 'An administrator decides who gets what is held.')]
      out.buttons = [b('add_evidence', 'outline', 'contracts.act.addEvidence', 'Add evidence'), b('see_dispute', 'neutral', 'contracts.act.seeDispute', 'See the dispute')]
      break
    }
    case 'paid': {
      const all = sum(money.paid || money.total)
      out.when = c.ended_at ? p('contracts.when.on', '{date}', { date: f.day(c.ended_at) }) : null
      out.lines = [side === 'work'
        ? (n === 2 ? p('contracts.next.paidBothWork', 'Both parts are paid: {sum} came to you.', { sum: all })
          : n > 2 ? p('contracts.next.paidAllWork', 'All {n} parts are paid: {sum} came to you.', { n, sum: all })
            : p('contracts.next.paidOneWork', 'Paid: {sum} came to you.', { sum: all }))
        : (n === 2 ? p('contracts.next.paidBoth', 'Both parts are paid: {sum} went to {name}.', { sum: all, name: who })
          : n > 2 ? p('contracts.next.paidAll', 'All {n} parts are paid: {sum} went to {name}.', { n, sum: all, name: who })
            : p('contracts.next.paidOne', 'Paid: {sum} went to {name}.', { sum: all, name: who }))]
      break
    }
    case 'decided': {
      out.when = c.ended_at ? p('contracts.when.on', '{date}', { date: f.day(c.ended_at) }) : null
      const back = Math.max(0, Math.round((money.total - money.paid) * 1e8) / 1e8)
      out.lines = [side === 'work'
        ? p('contracts.next.decidedWork', 'An administrator decided: {paid} came to you, {back} went back to them.', { paid: sum(money.paid), back: sum(back) })
        : p('contracts.next.decidedPay', 'An administrator decided: {paid} went to them, {back} came back to you.', { paid: sum(money.paid), back: sum(back) })]
      break
    }
    case 'both': {
      // 91-CP: the two amounts both signed stand in the step's words; without it, what the parts say
      const signed: any = [...(c.events || [])].reverse().find((e) => e.event_type === 'split_signed')?.payload || {}
      const paid = sum(Number(signed.to_worker ?? money.paid))
      const back = sum(Number(signed.to_payer ?? Math.max(0, Math.round((money.total - money.paid) * 1e8) / 1e8)))
      out.when = c.ended_at ? p('contracts.when.on', '{date}', { date: f.day(c.ended_at) }) : null
      out.lines = [side === 'work'
        ? p('contracts.next.bothWork', 'You both ended it: {paid} came to you, {back} went back to them.', { paid, back })
        : p('contracts.next.bothPay', 'You both ended it: {paid} went to them, {back} came back to you.', { paid, back })]
      break
    }
    case 'given_back': {
      const back = sum(Math.max(0, Math.round((money.total - money.paid) * 1e8) / 1e8))
      out.when = c.ended_at ? p('contracts.when.on', '{date}', { date: f.day(c.ended_at) }) : null
      out.lines = [side === 'work' ? p('contracts.next.youGaveBack', 'You gave the work back. {back} went back to them.', { back })
        : p('contracts.next.gaveBack', '{name} gave the work back. {back} came back to you.', { name: who, back })]
      if (side === 'pay') out.buttons = [b('offer_again', 'neutral', 'contracts.act.offerAgain', 'Offer it again')]
      break
    }
    case 'refused': {
      const said = String([...(c.events || [])].reverse().find((e) => e.event_type === 'refused')?.payload?.reason || '')
      out.when = c.ended_at ? p('contracts.when.on', '{date}', { date: f.day(c.ended_at) }) : null
      out.lines = [side === 'work' ? p('contracts.next.youRefused', 'You refused it.')
        : said ? p('contracts.next.refused', '{name} refused it: “{reason}” Nothing was held.', { name: who, reason: said })
          : p('contracts.next.refusedSilent', '{name} refused it. Nothing was held.', { name: who })]
      if (side === 'pay') out.buttons = [b('offer_again', 'neutral', 'contracts.act.offerAgain', 'Offer it again')]
      break
    }
    case 'withdrawn':
      out.lines = [side === 'work' ? p('contracts.next.theyWithdrew', '{name} withdrew it.', { name: who }) : p('contracts.next.youWithdrew', 'You withdrew it.')]
      if (side === 'pay') out.buttons = [b('offer_again', 'neutral', 'contracts.act.offerAgain', 'Offer it again')]
      break
    case 'expired':
      out.lines = [p('contracts.next.expired', 'Nobody answered in time. Nothing was held.')]
      if (side === 'pay') out.buttons = [b('offer_again', 'neutral', 'contracts.act.offerAgain', 'Offer it again')]
      break
    case 'cancelled': {
      const step = [...(c.events || [])].reverse().find((e) => e.event_type === 'cancelled')
      const mine = side === 'pay' ? c.client_did : side === 'work' ? c.provider_did : null
      const byMe = !!step && !!mine && step.actor_did === mine
      const lead = !step ? p('contracts.next.wasCancelled', 'It was cancelled.')
        : byMe ? p('contracts.next.youCancelled', 'You cancelled it.') : p('contracts.next.theyCancelled', '{name} cancelled it.', { name: who })
      out.when = c.ended_at ? p('contracts.when.on', '{date}', { date: f.day(c.ended_at) }) : null
      out.lines = [lead]
      if (c.paid !== null && c.paid !== undefined) {
        const back = Math.max(0, Math.round((money.total - money.paid - money.held) * 1e8) / 1e8)
        out.lines.push(side === 'work'
          ? p('contracts.next.cancelledWork', '{back} went back to {name}, {paid} were paid to you before.', { back: sum(back), name: who, paid: sum(money.paid) })
          : p('contracts.next.cancelledPay', '{back} came back to you, {paid} were paid before.', { back: sum(back), paid: sum(money.paid) }))
      }
      break
    }
  }

  if (side === null && state !== 'open_offer') {
    out.tone = state === 'disputed' ? 'red' : 'grey'
    out.label = WORDS[state]
    out.lines = [failedTest ?? p('contracts.next.observer', '{payer} pays, {provider} does the work.', { payer: partyName(c.parties?.payer), provider: partyName(c.parties?.provider) })]
    out.buttons = out.buttons.filter((x) => x.act === 'see_dispute')
    out.links = []
  }

  if (other && !isEnded(state)) {
    out.tone = 'grey'
    out.buttons = [b('act_as', 'outline', 'contracts.act.actAs', 'Act as {name}', { params: { name: other.name }, did: other.did })]
    out.links = []
    out.lines = [v.actingName
      ? p('contracts.next.otherAgent', 'This contract belongs to your agent **{name}**. You act as {acting} now.', { name: other.name, acting: v.actingName })
      : p('contracts.next.otherAgentNone', 'This contract belongs to your agent **{name}**. You act as no agent now.', { name: other.name })]
  } else if (!actable) {
    out.buttons = []
    out.links = []
  }
  if (c.replica && !older) out.note = replicaNote(c, f)
  return out
}

function homeName(c: ContractLike): string {
  return otherOf(c, 'work')?.home?.name || c.home_registry || ''
}

function replicaNote(c: ContractLike, f: Formats): Phrase {
  const at = c.last_synced_at || c.updated_at || null
  const home = homeName(c)
  return at ? p('contracts.note.replica', '{home} holds this contract. What you do here is sent there. Last read from there {time}.', { home, time: f.clock(at) })
    : p('contracts.note.replicaNever', '{home} holds this contract. What you do here is sent there.', { home })
}

/** The number of the next part of a contract whose parts are not known here: one past the paid ones. */
function nextReleased(c: ContractLike): number {
  const done = (c.released_milestones || []) as number[]
  return done.length ? Math.max(...done) + 1 : 1
}

function lastDay(c: ContractLike, f: Formats): Phrase {
  const day = f.day(c.deadline!)
  return c.dispute_at
    ? p('contracts.next.lastDayUntil', 'The last day was {date}. If it is not finished by {end} {time}, it goes to a dispute.', { date: day, end: f.day(c.dispute_at), time: f.clock(c.dispute_at) })
    : p('contracts.next.lastDay', 'The last day was {date}. If it is not finished soon, it goes to a dispute.', { date: day })
}

function lateWords(due: string, now: number): Phrase {
  const ms = now - Date.parse(due)
  const hours = Math.floor(ms / 3_600_000)
  const minutes = Math.max(1, Math.floor(ms / 60_000))
  if (hours < 1) return minutes === 1 ? p('contracts.when.lateMinute', '1 minute late') : p('contracts.when.lateMin', '{n} minutes late', { n: minutes })
  if (hours < 24) return hours === 1 ? p('contracts.when.lateHour', '1 hour late') : p('contracts.when.lateHours', '{n} hours late', { n: hours })
  const days = Math.floor(hours / 24)
  return days === 1 ? p('contracts.when.lateDay', '1 day late') : p('contracts.when.lateDays', '{n} days late', { n: days })
}

/** A time of today, else the day. */
export function dayOrClock(iso: string, f: Formats, now: number): string {
  const d = new Date(iso)
  const t = new Date(now)
  return d.getFullYear() === t.getFullYear() && d.getMonth() === t.getMonth() && d.getDate() === t.getDate() ? f.clock(iso) : f.day(iso)
}

// ── the bar of parts ─────────────────────────────────────────────────────────────────────────

export type PieceKind = 'paid' | 'handed' | 'todo' | 'dispute' | 'back'
export interface Piece { seq: number; flex: number; kind: PieceKind }

export function barOf(c: ContractLike): Piece[] {
  const parts = partsOf(c)
  if (!parts?.length) return []
  return parts.map((m) => ({
    seq: m.seq,
    flex: num(m.amount) || 1,
    kind: m.status === 'released' ? 'paid' : c.status === 'disputed' ? 'dispute' : m.status === 'cancelled' || m.status === 'rejected' ? 'back'
      : m.status === 'submitted' || m.status === 'releasing' ? 'handed' : 'todo',
  }))
}

// ── a row of the list ────────────────────────────────────────────────────────────────────────

export type Group = 'yours' | 'running' | 'disputed' | 'ended'

/** The group of a row: what wants an act of the reader first (the registry says which), then by what happened to it. */
export function groupOf(c: ContractLike): Group {
  if (c.wants) return 'yours'
  if (c.status === 'disputed') return 'disputed'
  if (['completed', 'cancelled', 'expired', 'settled', 'failed'].includes(c.status)) return 'ended'
  return 'running'
}

export interface Row {
  state: StateKey
  side: Side
  shape: Shape
  word: Phrase
  group: Group
  /** the other side's name and, when it is not this network's, its network */
  party: string
  network: string
  /** "you pay", "you work" and, once ended, "you paid", "you worked" */
  role: Phrase | null
  extra: Phrase | null
  /** what is under the sum: "2 parts", "80 paid, 160 held" */
  under: Phrase | null
  date: { lead: Phrase | null; value: string; late: boolean }
  /** the moment behind the date, for the order of a group */
  at: string | null
}

export function rowOf(c: ContractLike, v: Viewer, f: Formats, now: number = Date.now()): Row {
  const nx = nextOf(c, v, f, now)
  const { state } = nx
  const side = nx.side
  const other = otherOf(c, side)
  const ended = isEnded(state)
  const role = side === 'pay' ? (ended ? p('contracts.row.youPaid', 'you paid') : p('contracts.row.youPay', 'you pay'))
    : side === 'work' ? (ended ? p('contracts.row.youWorked', 'you worked') : p('contracts.row.youWork', 'you work')) : null
  const parts = partsOf(c)
  const money = moneyOf(c)
  let under: Phrase | null = null
  if (c.paid !== null && c.paid !== undefined && (money.paid > 0 || money.held > 0)) {
    const paid = f.num(money.paid)
    const held = f.num(money.held)
    under = money.paid > 0 && money.held > 0 ? p('contracts.row.paidHeld', '{paid} paid, {held} held', { paid, held })
      : money.held > 0 ? p('contracts.row.held', '{held} held', { held }) : p('contracts.row.paid', '{paid} paid', { paid })
  } else if (parts?.length && !ended) {
    under = parts.length === 1 ? p('contracts.row.onePart', '1 part') : p('contracts.row.parts', '{n} parts', { n: parts.length })
  }
  const extra = state === 'disputed' ? p('contracts.row.ruler', 'an administrator decides')
    : state === 'expired' ? p('contracts.row.expired', 'nobody answered, nothing was held') : null
  return {
    state, side, shape: nx.shape, word: nx.word, group: groupOf(c), party: partyName(other), network: other?.home?.network || '', role, extra, under,
    date: rowDate(c, nx, f, now), at: countingMoment(c, nx),
  }
}

/** The moment that counts for a row: the end, the answer's last day, the hand-in that waits, the next due day. */
function countingMoment(c: ContractLike, nx: Next): string | null {
  if (isEnded(nx.state)) return c.ended_at || null
  if (nx.state === 'offered' || nx.state === 'open_offer') return c.offer_expires_at || null
  if (nx.state === 'handed_in') return nx.part?.submitted_at || null
  return nx.part?.due_at || c.deadline || c.updated_at || null
}

/** The one date of a row. Work that has ended shows only its day and is never late. */
function rowDate(c: ContractLike, nx: Next, f: Formats, now: number): Row['date'] {
  const none = { lead: null, value: '', late: false }
  const { state, side, part } = nx
  if (isEnded(state)) return c.ended_at ? { lead: null, value: f.day(c.ended_at), late: false } : none
  if (state === 'offered' || state === 'open_offer') {
    return c.offer_expires_at ? { lead: p('contracts.row.answerBy', 'answer by'), value: f.day(c.offer_expires_at), late: false } : none
  }
  if (state === 'handed_in' && part?.submitted_at) {
    return { lead: side === 'work' ? p('contracts.row.handedIn', 'handed in') : p('contracts.row.waitsSince', 'waits since'),
      value: dayOrClock(part.submitted_at, f, now), late: false }
  }
  if (state === 'disputed') {
    const at = [...(c.events || [])].reverse().find((e) => e.event_type === 'disputed')?.created_at || c.updated_at || null
    return at ? { lead: p('contracts.row.since', 'since'), value: f.day(at), late: false } : none
  }
  const due = part?.due_at || c.deadline || null
  if (!due) return none
  const diff = Date.parse(due) - now
  if (diff < 0) {
    const w = lateWords(due, now)
    return { lead: w, value: f.day(due), late: true }
  }
  const days = Math.floor(diff / 86_400_000)
  const lead = days >= 2 ? p('contracts.row.inDays', 'in {n} days', { n: days })
    : days === 1 ? p('contracts.row.inOneDay', 'in 1 day') : p('contracts.row.inHours', 'in {n} hours', { n: Math.max(1, Math.floor(diff / 3_600_000)) })
  return { lead, value: f.day(due), late: false }
}

// ── the words of the record ──────────────────────────────────────────────────────────────────

/** The steps of the record in words, newest first; steps that say nothing to a person are left out. */
export function stepsOf(c: ContractLike, v: Viewer, f: Formats): Array<{ seq: number; at: string; phrase: Phrase }> {
  const { side } = sideOf(c, v)
  const mine = side === 'pay' ? c.client_did : side === 'work' ? c.provider_did : null
  const parts = partsOf(c)
  const nameOf = (did: string | null) => did === c.client_did ? partyName(c.parties?.payer) : did === c.provider_did ? partyName(c.parties?.provider) : ''
  const out: Array<{ seq: number; at: string; phrase: Phrase }> = []
  for (const e of c.events || []) {
    const by = e.actor_did
    const me = !!mine && by === mine
    const who = nameOf(by)
    const seq = e.payload?.seq
    const part = seq !== undefined ? parts?.find((m) => m.seq === Number(seq)) : undefined
    const amount = e.payload?.amount ?? part?.amount
    let phrase: Phrase | null = null
    switch (e.event_type) {
      case 'created': phrase = me ? p('contracts.step.youWrote', 'you wrote it down') : p('contracts.step.wrote', '{name} wrote it down', { name: who }); break
      case 'offered': {
        const to = partyName(c.parties?.provider)
        phrase = me ? (to ? p('contracts.step.youOffered', 'you offered it to {name}', { name: to }) : p('contracts.step.youOfferedOpen', 'you offered it to everybody'))
          : p('contracts.step.offered', '{name} offered it', { name: who })
        break
      }
      case 'agreed': phrase = me ? p('contracts.step.youAccepted', 'you accepted') : p('contracts.step.accepted', '{name} accepted', { name: who }); break
      case 'escrowed': phrase = p('contracts.step.setAside', '{sum} set aside', { sum: f.sum(c.total_amount, c.currency) }); break
      case 'milestone_submitted':
        phrase = me ? p('contracts.step.youHandedIn', 'you handed in part {k}', { k: Number(seq) })
          : p('contracts.step.handedIn', '{name} handed in part {k}', { name: who, k: Number(seq) })
        break
      case 'milestone_released':
        phrase = amount === undefined ? (me ? p('contracts.step.youReleasedNo', 'you released part {k}', { k: Number(seq) })
          : p('contracts.step.releasedNo', '{name} released part {k}', { name: who, k: Number(seq) }))
          : me ? p('contracts.step.youReleased', 'you released part {k}, {sum}', { k: Number(seq), sum: f.sum(amount, c.currency) })
            : p('contracts.step.released', '{name} released part {k}, {sum}', { name: who, k: Number(seq), sum: f.sum(amount, c.currency) })
        break
      case 'refused': phrase = me ? p('contracts.step.youRefused', 'you refused it') : p('contracts.step.refused', '{name} refused it', { name: who }); break
      case 'cancelled': phrase = me ? p('contracts.step.youCancelled', 'you cancelled it') : p('contracts.step.cancelled', '{name} cancelled it', { name: who }); break
      case 'disputed':
        phrase = by === 'reaper' ? p('contracts.step.deadline', 'the deadline passed, a dispute was opened')
          : me ? p('contracts.step.youDisputed', 'you opened a dispute') : p('contracts.step.disputed', '{name} opened a dispute', { name: who })
        break
      case 'resolved': phrase = p('contracts.step.decided', 'an administrator decided'); break
      case 'ruled': phrase = p('contracts.step.decidedGoesOn', 'an administrator decided: the contract goes on'); break
      case 'expired': phrase = p('contracts.step.expired', 'the offer ran out'); break
      case 'release_failed': phrase = p('contracts.step.releaseFailed', 'a payment did not go through'); break
    }
    if (phrase) out.push({ seq: e.seq, at: e.created_at, phrase })
  }
  return out.reverse()
}
