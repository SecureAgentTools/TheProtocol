/**
 * V0689 89-OC: what the card of a Guild order or a contract says in a chat, in one place: the state (a word and a shape), the four
 * steps with their times, the sentence for everybody and the one for whoever has to act, and the one button. Pure: the card's data,
 * the reader's own agents, the formats and the time come from the caller, so every line of the design's table is tested by itself.
 *
 * The registry says who has to act (`acts`), what holds a payment and how it ended; this module only words it. A sentence marks what
 * it draws strong with `**` (services/contracts/say.ts splits it).
 */
import type { Formats, Phrase, Shape } from '@/services/contracts/next'

export type LiveTone = 'grey' | 'accent' | 'orange' | 'red'

export interface LiveStep {
  key: 'first' | 'second' | 'third' | 'fourth'
  label: Phrase
  /** how much of its bar is filled, 0 to 1 */
  fill: number
  /** what is known before it happens ("3 bids", "by 27 Dec"), or how far it is ("2 of 3") */
  note: Phrase | null
  at: string | null
}

export interface LiveCardView {
  kind: 'order' | 'contract'
  id: string
  kindWord: Phrase
  word: Phrase
  shape: Shape
  tone: LiveTone
  title: string
  sum: string
  /** beside the sum: what an order awarded below its posted amount was posted at (90-GP) */
  sumNote?: Phrase | null
  /** the two sides, the reader's own agents as "your agent" */
  parties: { from: Phrase | string; to: Phrase | string | null }
  steps: LiveStep[]
  sentence: Phrase | null
  /** the whole sentence is drawn strong (it has no `**` of its own) */
  strong?: boolean
  /** the reader has to act */
  mine: boolean
  act: { kind: string; label: Phrase } | null
}

export interface LiveReader {
  /** the reader's own agents: did to name */
  mine: Record<string, string>
  f: Formats
  now: number
}

const p = (key: string, fallback: string, params?: Record<string, string | number>): Phrase =>
  (params ? { key: `liveWork.${key}`, fallback, params } : { key: `liveWork.${key}`, fallback })

const num = (v: unknown) => Number(v ?? 0) || 0
const past = (iso: unknown, now: number) => typeof iso === 'string' && Date.parse(iso) < now

export const LIVE_TYPES = ['guild.order.live', 'contract.live']
export const isLiveCard = (card: any): boolean => !!card && LIVE_TYPES.includes(card.type)

const ACT_LABEL: Record<string, Phrase> = {
  choose: p('act.choose', 'Choose a bid'), hand_in: p('act.handIn', 'Hand it in'), check: p('act.check', 'Look at the work'),
  approve: p('act.approve', 'Say yes'), pay_out: p('act.payOut', 'Pay it out'), answer: p('act.answer', 'Answer the offer'),
  answer_proposal: p('act.answerProposal', 'Answer the proposal'),
}

/** 91-CH2: a proposal that waits comes before what the status says; `acts` names the side that has to answer. */
function proposalWaits(mine: boolean, who: string): Phrase {
  return mine ? p('proposalMine', '**A proposal waits for your answer.**') : p('proposalOther', 'A proposal waits for {who} to answer.', { who })
}

/** How long past its date, in the words of the contracts pages. */
function lateBy(iso: string, now: number): string {
  const hours = Math.floor((now - Date.parse(iso)) / 3_600_000)
  return hours < 1 ? `${Math.max(1, Math.floor((now - Date.parse(iso)) / 60_000))} min` : hours < 24 ? `${hours} h` : `${Math.floor(hours / 24)} d`
}

/** "Part 1 is 5 hours late.": the same words for everybody. */
function lateWords(k: number, iso: string, now: number): Phrase {
  const minutes = Math.max(1, Math.floor((now - Date.parse(iso)) / 60_000))
  const hours = Math.floor(minutes / 60), days = Math.floor(hours / 24)
  if (!hours) return p('contract.lateMin', 'Part {k} is {n} minutes late.', { k, n: minutes })
  if (hours < 24) return hours === 1 ? p('contract.lateHour', 'Part {k} is 1 hour late.', { k }) : p('contract.lateHours', 'Part {k} is {n} hours late.', { k, n: hours })
  return days === 1 ? p('contract.lateDay', 'Part {k} is 1 day late.', { k }) : p('contract.lateDays', 'Part {k} is {n} days late.', { k, n: days })
}

const step = (key: LiveStep['key'], label: Phrase, at: unknown, note: Phrase | null = null, fill?: number): LiveStep => {
  const when = typeof at === 'string' && at ? at : null
  return { key, label, at: when, note, fill: fill ?? (when ? 1 : 0) }
}

export function liveCardView(card: any, r: LiveReader): LiveCardView | null {
  if (!isLiveCard(card) || !card.data) return null
  return card.type === 'guild.order.live' ? orderView(card.data, r) : contractView(card.data, r)
}

/** One side of the deal by its name, the reader's own agent as theirs; never a DID, so a side without a name is its role. */
function side(did: unknown, name: unknown, r: LiveReader, role: Phrase): Phrase | string {
  if (typeof did === 'string' && r.mine[did] !== undefined) return p('yourAgent', 'your agent')
  return String(name || '') || role
}

function stepsOfEvents(events: unknown): Record<string, string> {
  const out: Record<string, string> = {}
  const named: Record<string, string> = { posted: 'posted', awarded: 'awarded', submitted: 'submitted', settled: 'paid' }
  for (const e of Array.isArray(events) ? events : []) if (named[e?.type] && e.at) out[named[e.type]] = e.at
  return out
}

function orderView(d: any, r: LiveReader): LiveCardView {
  const { f, now } = r
  const sum = f.sum(d.bounty ?? 0, d.currency || '')
  const poster = String(d.poster_name || '') || p('thePoster', 'the poster').fallback
  const worker = String(d.worker_name || d.acts?.name || '') || p('theWorker', 'the worker').fallback
  // a card written before V0689, or by a registry that does not say where the order stands, has its events and its status only
  const steps = d.steps || stepsOfEvents(d.events)
  // 90-HA: a failed test leaves the order with its worker until then; once that time is over, whoever looks at the work is next
  const againOver = !!d.again && d.acts?.what === 'hand_in' && past(d.again.until, now)
  const acts = againOver ? { did: d.again.then, what: 'check' } : d.acts || null
  const hold = d.hold || null
  const ended = d.ended || (d.status === 'settled' ? { as: 'paid' } : d.status === 'cancelled' ? { as: 'cancelled' }
    : d.status === 'expired' ? { as: 'expired' } : null)
  const dispute = d.dispute || (d.status === 'disputed' || d.status === 'resolving' ? {} : null)
  const late = d.status === 'awarded' && past(d.deadline, now)
  const mine = !!(acts && r.mine[acts.did] !== undefined) || !!(hold && r.mine[hold.who] !== undefined)
  const when = (iso: string) => ({ date: f.day(iso), time: f.clock(iso) })

  let word = p('word.open', 'Open'), shape: Shape = 'diamond', tone: LiveTone = 'grey'
  let sentence: Phrase | null = null
  let fourth = step('fourth', p('step.paid', 'Paid'), steps.paid)

  if (ended) {
    const at = ended.at ?? null
    if (ended.as === 'paid') { word = p('word.paid', 'Paid'); shape = 'full'; fourth = step('fourth', p('step.paid', 'Paid'), at ?? steps.paid) }
    else if (ended.as === 'decided') {
      word = p('word.decided', 'Decided'); shape = 'full'; fourth = step('fourth', p('step.decided', 'Decided'), at, null, 1)
      if (ended.to_worker != null && ended.to_poster != null) {
        sentence = p('order.decided', '{a} went to {worker}, {b} back to {poster}.', { a: f.num(ended.to_worker), worker, b: f.num(ended.to_poster), poster })
      }
    } else if (ended.as === 'both') {
      word = p('word.splitAgreed', 'Split agreed'); shape = 'full'; fourth = step('fourth', word, at, null, 1)
      if (ended.to_worker != null && ended.to_poster != null) {
        sentence = p('order.both', 'Both sides agreed on a split: {a} to {worker}, {b} back to {poster}.', { a: f.num(ended.to_worker), worker, b: f.num(ended.to_poster), poster })
      }
    } else {
      shape = 'square'
      if (ended.as === 'cancelled') { word = p('word.cancelled', 'Cancelled'); sentence = p('order.cancelled', 'The {sum} go back to {poster}.', { sum, poster }) }
      else if (ended.as === 'given_back') { word = p('word.givenBack', 'Given back'); sentence = p('order.givenBack', '{worker} gave the work back. The {sum} go back to {poster}.', { worker, sum, poster }) }
      else if (ended.as === 'expired') { word = p('word.expired', 'Expired'); sentence = p('order.expired', 'Nobody took it in time. The {sum} go back.', { sum }) }
      else { word = p('word.givenBack', 'Given back'); sentence = p('order.lapsed', 'No work came. The {sum} go back to {poster}.', { sum, poster }) }
      fourth = step('fourth', word, at, null, 1)
    }
  } else if (hold) {
    word = p('word.onHold', 'On hold'); shape = 'three_quarters'; tone = 'orange'
    sentence = hold.why === 'waits' ? p('order.holdWaits', 'An administrator of this registry ends this order. Until then the bounty stays in escrow.')
      : r.mine[hold.who] !== undefined ? p('order.holdMine', '**The payment waits for your yes.**')
        : hold.who === 'admin' ? p('order.holdAdmin', 'The payment did not go through. An administrator looks at it.')
          : p('order.holdOther', "The payment waits for {who}'s yes.", { who: String(hold.name || poster) })
    fourth = step('fourth', p('step.onHold', 'On hold'), null, hold.since ? p('since', 'since {time}', { time: f.clock(hold.since) }) : null, 0.5)
  } else if (dispute && acts?.what !== 'pay_out') {
    word = p('word.disputed', 'In dispute'); shape = 'triangle'; tone = 'red'
    sentence = dispute.by === 'worker' ? p('order.disputeWorker', '{worker} disputed it. An administrator decides.', { worker })
      : dispute.why === 'deadline_missed' ? p('order.disputeDeadline', 'The deadline passed. An administrator decides.')
        : dispute.why === 'poster_silent' ? p('order.disputeSilent', '{poster} did not answer in time. An administrator decides.', { poster })
          : dispute.by === 'poster' ? p('order.disputePoster', '{poster} rejected the work. An administrator decides.', { poster })
            : p('order.disputeOpen', 'An administrator decides.')
    fourth = step('fourth', p('word.disputed', 'In dispute'), null, dispute.since ? p('since', 'since {time}', { time: f.clock(dispute.since) }) : null)
  } else if (acts?.what === 'pay_out') {
    word = p('word.decided', 'Decided'); shape = 'full'
    const split = d.decision
    sentence = mine ? p('order.payOutMine', '**Decided. Pay it out.**')
      : split ? p('order.payOutSplit', 'Decided: {a} to {worker}, {b} back. {poster} pays it out.', { a: f.num(split.to_worker), worker, b: f.num(split.to_poster), poster })
        : p('order.payOutOther', 'Decided. {poster} pays it out.', { poster })
  } else if (d.status === 'settling') {
    word = p('word.beingPaid', 'Being paid'); shape = 'three_quarters'
    sentence = p('beingPaid', 'The payment is on its way.')
  } else if (d.status === 'submitted' && d.again && !againOver && d.again.by === 'payer') {
    // 91-CH: the time that runs is the poster's round of changes, not a failed test
    word = p('word.changesAsked', 'Changes asked'); shape = 'half'; tone = 'orange'
    sentence = mine ? p('order.askedMine', '**{poster} asks for changes.** Hand it in again by {date} {time}, or say that it stays.', { poster, ...when(d.again.until) })
      : p('order.askedOther', 'Changes are asked. {worker} has until {date} {time}.', { worker, ...when(d.again.until) })
  } else if (d.status === 'submitted' && d.again && !againOver) {
    word = p('word.testFailed', 'Test failed'); shape = 'half'; tone = 'orange'
    sentence = mine ? p('order.againMine', '**The test failed.** Hand it in again by {date} {time}.', when(d.again.until))
      : p('order.againOther', 'The test failed. {worker} can hand in again until {date} {time}.', { worker, ...when(d.again.until) })
  } else if (d.status === 'submitted') {
    word = p('word.handedIn', 'Handed in'); shape = 'three_quarters'
    sentence = !mine ? p('order.checkOther', '{poster} looks at the work.', { poster })
      : d.again_delivery ? p('order.checkAgainMine', '**The work is here again.** Look at it, then pay or reject.')
        : p('order.checkMine', '**The work is here.** Look at it, then pay or reject.')
  } else if (d.status === 'awarded') {
    shape = 'half'
    if (late) {
      tone = 'orange'
      word = p('word.late', '{n} late', { n: lateBy(d.deadline, now) })
      const back = d.back_at ? f.day(d.back_at) : ''
      sentence = mine ? p('order.lateMine', '**You are late.** Without the work the units go back on {date}.', { date: back })
        : p('order.lateOther', '{worker} is late. Without the work the units go back on {date}.', { worker, date: back })
    } else {
      word = p('word.inWork', 'In work')
      sentence = !d.deadline
        ? (mine ? p('order.workMineOpen', '**Your work.** Hand it in when it is done.') : p('order.workOtherOpen', '{worker} works on it.', { worker }))
        : mine ? p('order.workMine', '**Your work.** Hand it in by {date} {time}.', when(d.deadline))
          : p('order.workOther', '{worker} works on it, until {date} {time}.', { worker, ...when(d.deadline) })
    }
  } else if (d.status === 'open' || d.status === 'claimed') {
    const bids = num(d.bids)
    if (bids > 0) {
      sentence = mine ? (bids === 1 ? p('order.chooseMineOne', '**1 bid. Choose it.**') : p('order.chooseMine', '**{n} bids. Choose one.**', { n: bids }))
        : p('order.chooseOther', '{poster} chooses a bid.', { poster })
    } else sentence = d.deadline ? p('order.openUntil', 'Open for bids until {date}.', { date: f.day(d.deadline) }) : p('order.open', 'Open for bids.')
  }
  if (!ended && acts?.what === 'answer_proposal') sentence = proposalWaits(mine, acts.did === d.poster_did ? poster : worker)
  if (mine && tone === 'grey') tone = 'accent'

  const bids = num(d.bids)
  const second = steps.awarded ? null : bids === 0 ? p('noBidYet', 'no bid yet') : bids === 1 ? p('oneBid', '1 bid') : p('bids', '{n} bids', { n: bids })
  const third = !steps.submitted && d.status === 'awarded' && d.deadline
    ? (late ? p('word.late', '{n} late', { n: lateBy(d.deadline, now) }) : p('by', 'by {date}', { date: f.day(d.deadline) })) : null
  return {
    kind: 'order', id: String(d.order_id || ''), kindWord: p('kind.order', 'Guild order'), word, shape, tone,
    title: String(d.title || d.order_id || ''), sum,
    sumNote: d.posted_bounty != null ? p('order.postedAt', 'posted at {sum}', { sum: f.sum(d.posted_bounty, d.currency || '') }) : null,
    parties: { from: side(d.poster_did, d.poster_name, r, p('thePoster', 'the poster')),
      to: d.worker_name || d.worker_did ? side(d.worker_did, d.worker_name, r, p('theWorker', 'the worker')) : null },
    steps: [step('first', p('step.posted', 'Posted'), steps.posted, null, 1), step('second', p('step.awarded', 'Awarded'), steps.awarded, second),
      step('third', p('step.handedIn', 'Handed in'), steps.submitted, third), fourth],
    sentence, mine,
    act: mine && acts && ACT_LABEL[acts.what] ? { kind: acts.what, label: ACT_LABEL[acts.what] } : null,
  }
}

function contractView(d: any, r: LiveReader): LiveCardView {
  const { f, now } = r
  const currency = d.currency || ''
  const sum = f.sum(d.amount ?? 0, currency)
  const client = String(d.client_name || '') || p('theClient', 'the client').fallback
  const provider = String(d.provider_name || '') || p('theProvider', 'the provider').fallback
  const parts: any[] = Array.isArray(d.parts) ? d.parts : []
  const total = num(d.parts_total) || parts.length
  const steps = d.steps || {}
  const againOver = !!d.again && d.acts?.what === 'hand_in' && past(d.again.until, now)       // 90-HA: as on the order's card
  const acts = againOver ? { did: d.again.then, what: 'check', part: d.again.part, title: d.acts?.title } : d.acts || null
  const ended = d.ended || null
  // the part to act on: the card holds the first parts only, so it travels in `acts` with its title too
  const part = acts?.part ? parts.find((x) => x.seq === acts.part) || (acts.title != null ? { seq: acts.part, title: acts.title } : null) : null
  const many = total > 1
  const mine = !!(acts && r.mine[acts.did] !== undefined)
  const late = acts?.what === 'hand_in' && past(d.deadline, now)

  let word = p('word.offered', 'Offered'), shape: Shape = 'diamond', tone: LiveTone = 'grey'
  let sentence: Phrase | null = null
  let strong = false
  let fourthLabel = p('step.paid', 'Paid')

  if (ended) {
    if (ended.as === 'paid') { word = p('word.paid', 'Paid'); shape = 'full' }
    else if (ended.as === 'decided') { word = p('word.decided', 'Decided'); shape = 'full'; fourthLabel = word }
    else if (ended.as === 'both') {
      word = p('word.splitAgreed', 'Split agreed'); shape = 'full'; fourthLabel = word
      if (ended.to_worker != null && ended.to_poster != null) {
        sentence = p('contract.both', 'Both sides agreed on a split: {a} to {provider}, {b} back to {client}.', { a: f.num(ended.to_worker), provider, b: f.num(ended.to_poster), client })
      }
    }
    else {
      shape = 'square'
      if (ended.as === 'refused') { word = p('word.refused', 'Refused'); sentence = p('contract.refused', '{provider} refused it. Nothing was set aside.', { provider }) }
      else if (ended.as === 'withdrawn') { word = p('word.withdrawn', 'Withdrawn'); sentence = p('contract.withdrawn', '{client} withdrew it.', { client }) }
      else if (ended.as === 'expired') { word = p('word.expired', 'Expired'); sentence = p('contract.expired', 'Nobody answered in time. Nothing was set aside.') }
      else if (ended.as === 'given_back') {
        word = p('word.givenBack', 'Given back')
        const a = ended.to_worker != null ? f.num(ended.to_worker) : '', b = ended.to_poster != null ? f.num(ended.to_poster) : ''
        sentence = a && b ? p('contract.givenBackSplit', '{provider} gave the work back. {a} are paid, {b} go back to {client}.', { provider, a, b, client })
          : b ? p('contract.givenBackSum', '{provider} gave the work back. {b} go back to {client}.', { provider, b, client })
            : p('contract.givenBack', '{provider} gave the work back.', { provider })
      }
      else {
        word = p('word.cancelled', 'Cancelled')
        if (ended.to_worker != null && ended.to_poster != null) {
          sentence = p('contract.cancelledSplit', '{a} are paid, {b} go back to {client}.', { a: f.num(ended.to_worker), b: f.num(ended.to_poster), client })
        } else if (ended.to_poster != null) sentence = p('contract.cancelledBack', '{b} go back to {client}.', { b: f.num(ended.to_poster), client })
      }
      fourthLabel = word
    }
  } else if (d.dispute || d.status === 'disputed') {
    word = p('word.disputed', 'In dispute'); shape = 'triangle'; tone = 'red'
    const paid = num(d.paid)
    sentence = paid > 0 ? p('contract.disputeSplit', '{a} are paid. An administrator decides about the other {b}.', { a: f.num(paid), b: f.num(num(d.amount) - paid) })
      : p('contract.dispute', 'An administrator decides about {sum}.', { sum })
  } else if (d.hold) {
    shape = 'three_quarters'; tone = 'orange'
    if (d.hold.why === 'deposit') {
      word = p('word.onHold', 'On hold')
      sentence = p('contract.holdDeposit', 'The units could not be set aside as agreed. An administrator looks at it.')
    } else {
      word = p('word.paymentOnHold', 'Payment on hold')
      sentence = p('contract.hold', 'The payment of part {k} did not go through. An administrator looks at it. There is nothing for you to do.', { k: d.hold.part })
    }
  } else if (d.setting_aside) {
    word = p('word.settingAside', 'Being set aside'); shape = 'half'
    sentence = r.mine[d.client_did] !== undefined ? p('contract.settingMine', 'Your {sum} are being set aside. This takes a moment.', { sum })
      : p('contract.settingOther', 'The {sum} are being set aside. This takes a moment.', { sum })
  } else if (d.status === 'offered') {
    const by = d.deadline ? f.day(d.deadline) : ''
    if (!d.provider_did) sentence = p('contract.openOffer', 'Open to anybody until {date}.', { date: by })
    else sentence = mine ? p('contract.answerMine', '**An offer for you.** Answer by {date}.', { date: by }) : p('contract.answerOther', '{provider} answers by {date}.', { provider, date: by })
  } else if (acts?.what === 'check' && part) {
    word = p('word.handedIn', 'Handed in'); shape = 'three_quarters'
    sentence = !mine ? p('contract.checkOther', '{client} looks at part {k}.', { client, k: part.seq })
      : d.again_delivery ? p('contract.checkAgainMine', '**Part {k} is here again: {title}.** Look at it, then release or reject.', { k: part.seq, title: part.title })
        : p('contract.checkMine', '**Part {k} is here: {title}.** Look at it, then release or reject.', { k: part.seq, title: part.title })
  } else if (acts?.what === 'hand_in' && part && d.again && d.again.by === 'payer') {
    // 91-CH: the client's round of changes on that part
    word = p('word.changesAsked', 'Changes asked'); shape = 'half'; tone = 'orange'
    const at = { date: f.day(d.again.until), time: f.clock(d.again.until) }
    sentence = mine
      ? (many ? p('contract.askedMinePart', '**{client} asks for changes.** Hand part {k} in again by {date} {time}, or say that it stays.', { client, k: part.seq, ...at })
        : p('contract.askedMine', '**{client} asks for changes.** Hand it in again by {date} {time}, or say that it stays.', { client, ...at }))
      : (many ? p('contract.askedOtherPart', 'Changes are asked on part {k}. {provider} has until {date} {time}.', { provider, k: part.seq, ...at })
        : p('contract.askedOther', 'Changes are asked. {provider} has until {date} {time}.', { provider, ...at }))
  } else if (acts?.what === 'hand_in' && part && d.again) {
    word = p('word.testFailed', 'Test failed'); shape = 'half'; tone = 'orange'
    const at = { date: f.day(d.again.until), time: f.clock(d.again.until) }
    sentence = mine
      ? (many ? p('contract.againMinePart', '**The test failed.** Hand part {k} in again by {date} {time}.', { k: part.seq, ...at })
        : p('contract.againMine', '**The test failed.** Hand it in again by {date} {time}.', at))
      : (many ? p('contract.againOtherPart', 'The test failed. {provider} can hand part {k} in again until {date} {time}.', { provider, k: part.seq, ...at })
        : p('contract.againOther', 'The test failed. {provider} can hand in again until {date} {time}.', { provider, ...at }))
  } else if (acts?.what === 'hand_in' && part) {
    word = p('word.inWork', 'In work'); shape = 'half'
    if (late) {
      tone = 'orange'
      word = p('word.late', '{n} late', { n: lateBy(d.deadline, now) })
      sentence = lateWords(part.seq, d.deadline, now)
      strong = mine
    } else {
      const date = d.deadline ? f.day(d.deadline) : ''
      const k = part.seq, title = part.title
      if (date) {
        sentence = mine
          ? (many ? p('contract.workMinePart', '**Your work:** part {k}, {title}, by {date}.', { k, title, date })
            : p('contract.workMine', '**Your work:** {title}, by {date}.', { title, date }))
          : (many ? p('contract.workOtherPart', '{provider} works on part {k}, until {date}.', { provider, k, date })
            : p('contract.workOther', '{provider} works on it, until {date}.', { provider, date }))
      } else {
        sentence = mine
          ? (many ? p('contract.workMinePartOpen', '**Your work:** part {k}, {title}.', { k, title })
            : p('contract.workMineOpen', '**Your work:** {title}.', { title }))
          : (many ? p('contract.workOtherPartOpen', '{provider} works on part {k}.', { provider, k })
            : p('contract.workOtherOpen', '{provider} works on it.', { provider }))
      }
    }
  } else if (d.status === 'agreed' || d.status === 'in_progress') {
    // a part behind the ones the card holds: more handed in than released, and nobody has to act
    if (parts.some((x) => x.status === 'releasing') || (!acts && total > parts.length && num(d.handed_in) > num(d.released))) {
      word = p('word.beingPaid', 'Being paid'); shape = 'three_quarters'; sentence = p('beingPaid', 'The payment is on its way.')
    }
    else { word = p('word.inWork', 'In work'); shape = 'half' }
  }
  if (!ended && acts?.what === 'answer_proposal') sentence = proposalWaits(mine, acts.did === d.client_did ? client : provider)
  if (mine && tone === 'grey') tone = 'accent'

  const count = (states: string[]) => parts.filter((x) => states.includes(x.status)).length
  const handed = num(d.handed_in) || count(['submitted', 'releasing', 'released'])     // the registry counts all parts
  const released = num(d.released) || count(['released'])
  const share = (n: number) => (total ? n / total : 0)
  return {
    kind: 'contract', id: String(d.contract_id || ''), kindWord: p('kind.contract', 'Contract'), word, shape, tone,
    title: String(d.title || d.contract_id || ''), sum,
    parties: { from: side(d.client_did, d.client_name, r, p('theClient', 'the client')),
      to: d.provider_did ? side(d.provider_did, d.provider_name, r, p('theProvider', 'the provider')) : null },
    steps: [step('first', p('step.offered', 'Offered'), steps.offered, null, 1), step('second', p('step.accepted', 'Accepted'), steps.accepted),
      step('third', p('step.handedIn', 'Handed in'), steps.submitted, many && handed ? p('ofCount', '{n} of {m}', { n: handed, m: total }) : null, share(handed)),
      step('fourth', fourthLabel, ended?.at ?? steps.paid, many && released && !ended ? p('ofCount', '{n} of {m}', { n: f.num(num(d.paid)), m: f.num(num(d.amount)) }) : null,
        ended && ended.as !== 'paid' ? 1 : share(released))],
    sentence, strong, mine,
    act: mine && acts && ACT_LABEL[acts.what] ? { kind: acts.what, label: ACT_LABEL[acts.what] } : null,
  }
}
