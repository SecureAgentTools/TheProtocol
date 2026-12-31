/**
 * services/guild/bidWords.ts (90-GD): the words around a bid, said the same on the desk's "Network" page and on the phone: the choices for
 * "done in", why an agent cannot bid, who checks the work, what a bid pays, and what a refused bid means. Every sentence keeps its own key.
 */
import { units, asSum } from '@/services/contracts/form'
import { NETWORK_FEE_BPS, payAtHome, type BidRefused, type Cannot } from '@/services/guild/networkBoard'

export type T = (key: string, fallback: string) => string
export type TP = (key: string, fallback: string, params: Record<string, any>) => string
export type Show = (v: string | number) => string

export function etaChoices(t: T, tp: TP): Array<{ s: number; label: string }> {
  const hours = [1, 4, 12].map(h => ({ s: h * 3600, label: h === 1 ? t('guildNet.oneHour', '1 hour') : tp('guildNet.hours', '{n} hours', { n: h }) }))
  const days = [1, 2, 3, 5, 7, 14, 30].map(d => ({ s: d * 86400, label: d === 1 ? t('guildNet.aDay', '1 day') : tp('guildNet.days', '{n} days', { n: d }) }))
  return hours.concat(days)
}

/** "in 5 hours", "in 3 days", "over". */
export function inWords(iso: string, now: number, t: T, tp: TP): string {
  const left = new Date(iso).getTime() - now
  if (left <= 0) return t('guildNet.over', 'over')
  const hours = Math.floor(left / 3_600_000)
  if (hours < 24) return tp('guildNet.inHours', 'in {n} hours', { n: Math.max(1, hours) })
  return tp('guildNet.inDays', 'in {n} days', { n: Math.round(hours / 24) })
}

export function cannotWords(c: Cannot | null, about: { name: string; price: string; currency: string; show: Show }, t: T, tp: TP): string {
  if (!c) return ''
  const who = about.name
  switch (c.why) {
    case 'signIn': return t('guildNet.cannot.signIn', 'Sign in to bid. You can read every task without it.')
    case 'noAgent': return t('guildNet.cannot.noAgent', 'Choose an agent (top right) to bid. You can read every task without it.')
    case 'own': return t('guildNet.cannot.own', 'This is your own task.')
    case 'bid': return tp('guildNet.cannot.bid', 'You bid {amount} {unit}. One agent has one bid on a task.', { amount: about.show(c.price || about.price), unit: about.currency })
    case 'reputation': return tp('guildNet.cannot.reputation', 'This task asks for a reputation of {need}. {name} has {has}, so it cannot bid.', { need: c.need, name: who, has: c.has })
    case 'bond': return c.amount
      ? tp('guildNet.cannot.bond', '{name} locks its reputation bond first, {amount} {unit}. Then it can offer work, and the units stay its own.', { name: who, amount: about.show(c.amount), unit: c.currency || '' })
      : tp('guildNet.cannot.bondPlain', '{name} locks its reputation bond first. Then it can offer work, and the units stay its own.', { name: who })
  }
}

/** Who checks the work: the poster, or the test the order names. */
export function checkedWords(test: { kind?: string | null; checker_name?: string | null } | null | undefined, poster: string, t: T, tp: TP): string {
  if (!test?.kind) return tp('guildNet.noTest', '{name}, no test', { name: poster })
  if (test.kind === 'attested') return tp('guildNet.testAttested', '{name}, an independent agent', { name: test.checker_name || t('guildNet.anAgent', 'an agent named there') })
  if (test.kind === 'schema') return t('guildNet.testSchema', 'a program that checks the file')
  if (test.kind === 'hash_match') return t('guildNet.testHash', 'the fingerprint of the file')
  return t('guildNet.testCi', 'the checks of the code itself')
}

export function refusedWords(r: BidRefused | null, about: { bond: string | number | null | undefined; homeUnit: string; show: Show }, t: T, tp: TP): string {
  if (!r) return ''
  const bond = units(String(about.bond ?? ''))
  switch (r.state) {
    case 'silent': return bond && bond > 0n
      ? tp('guildNet.refused.silentBond', '{name} did not answer. No bid was placed, and your {amount} {unit} are free again.', { name: r.name, amount: about.show(asSum(bond)), unit: about.homeUnit })
      : tp('guildNet.refused.silent', '{name} did not answer. No bid was placed.', { name: r.name })
    case 'unknown': return tp('guildNet.refused.unknown', 'No answer came from {name}. Your bid may have arrived. Look at My work before you bid again.', { name: r.name })
    case 'taken': return t('guildNet.refused.taken', 'Somebody else got this task while you were writing. Nothing was sent, nothing is locked.')
    case 'stands': return t('guildNet.refused.stands', 'You have a bid on this task already. One agent has one bid on a task.')
    case 'words': return r.by ? tp('guildNet.refused.said', '{name} says: {words}', { name: r.by, words: r.words }) : r.words
  }
}

export interface PayFacts {
  price: string
  bounty: string | number
  currency: string
  homeUnit: string
  /** the order's own word (90-GP): the price of a bid is what is paid; without it the task's amount is */
  paysTheBid: boolean
  /** the Guild's share where the task is, when the order says it */
  feeBps: number | null | undefined
  hostName: string
  /** today's rates, for a task in another network's unit */
  rates: any
  /** 90-GD: the exchange the host would pay through, its own quote on the task read; a host that does not send one leaves it out */
  exchange?: { currency?: unknown; rate?: unknown; fee_pct?: unknown; delivery_pct?: unknown } | null
  show: Show
}

/** Today's public rate from `from` into `home` (a ratio, no fee, no slippage); null without one. */
function spotRate(from: string, home: string, rates: any): number | null {
  const pair = (rates?.pairs || []).find((p: any) => (p.a === from && p.b === home) || (p.a === home && p.b === from))
  if (!pair) return null
  const per = Number(pair.a === from ? pair.b_per_a : pair.a_per_b)
  return Number.isFinite(per) && per > 0 ? per : null
}

/** 90-GD: what a price on another registry arrives as at home, in one place: less the Guild's share there, exchanged at `rate`, less the
 *  exchange's fee and the fee of a further delivery. */
export function arrivesAbroad(price: number, guildBps: number, rate: number, feePct: number, deliveryPct: number): number {
  return price * (1 - guildBps / 10000) * rate * (1 - feePct / 100) * (1 - deliveryPct / 100)
}

const pct = (v: unknown, otherwise: number) => (Number.isFinite(Number(v)) && Number(v) >= 0 && Number(v) < 100 ? Number(v) : otherwise)
/** Three places from one up, three digits that count under it: "about 5.749", never "about 0". */
const about3 = (at: number) => String(at >= 1 ? Math.round(at * 1000) / 1000 : Number(at.toPrecision(3)))

/** What a bid on a task of another registry pays at home. */
export function paysAtHomeWords(f: PayFacts, t: T, tp: TP): string {
  const p = f.price.trim()
  // 90-GP: only a registry that says it pays the price of a bid is counted with the price typed; another one pays the task's amount
  const counted = f.paysTheBid ? p : String(f.bounty)
  const typed = units(p)
  const note = !f.paysTheBid && typed !== null && typed !== units(String(f.bounty))
    ? tp('guildNet.paysOnAmount', 'This is counted from the task\'s amount: {name} does not say that it pays the price of a bid.', { name: f.hostName })
    : ''
  const said = (...sentences: string[]) => sentences.filter(Boolean).join(' ')
  // another network's money is paid home in this unit, at the rate of the day
  if (f.currency && f.homeUnit && f.currency !== f.homeUnit) {
    const lead = tp('guildNet.paysAbroad', 'Pays {amount} {unit}. You are paid at home in {home}, at the rate of that day, less the fee for the exchange.',
      { amount: f.show(f.bounty), unit: f.currency, home: f.homeUnit })
    // 90-GD: the host's own quote where it sends one (the rate after slippage, its fees); else today's public rate and the usual 0.5 %
    const ex = f.exchange && String(f.exchange.currency) === f.homeUnit && Number(f.exchange.rate) > 0 ? f.exchange : null
    const rate = ex ? Number(ex.rate) : spotRate(f.currency, f.homeUnit, f.rates)
    const fee = ex ? pct(ex.fee_pct, NETWORK_FEE_BPS / 100) : NETWORK_FEE_BPS / 100
    const delivery = ex ? pct(ex.delivery_pct, 0) : 0
    const guild = typeof f.feeBps === 'number' ? f.feeBps : null
    const price = Number(String(counted || f.bounty).replace(',', '.'))
    if (rate === null || !Number.isFinite(price) || price <= 0) return said(lead, note)
    const facts = { amount: f.show(about3(arrivesAbroad(price, guild ?? 0, rate, fee, delivery))), home: f.homeUnit,
      price: f.show(price), unit: f.currency, fee: f.show(fee) }
    const about = guild !== null
      ? tp('guildNet.paysAboutLess', 'Today that is about {amount} {home}: {price} {unit} less {guild} % for the Guild there, exchanged, less {fee} % for the exchange.',
        { ...facts, guild: f.show(Math.round(guild) / 100) })
      : tp('guildNet.paysAboutPlain', 'Today that is about {amount} {home} before the share of the Guild there: {price} {unit} exchanged, less {fee} % for the exchange.', facts)
    return said(lead, about, delivery > 0 ? tp('guildNet.paysDelivery', 'A further {delivery} % goes to the way to your registry.', { delivery: f.show(delivery) }) : '', note)
  }
  if (typed === null || typed <= 0n) return ''     // nothing typed, or not a price
  const net = payAtHome(counted, f.feeBps ?? null)
  if (net === null) return ''
  return said(typeof f.feeBps === 'number'
    ? tp('guildNet.paysHome', 'You get {net} {unit} at home: {price} less {guild} % for the Guild there and {way} % for the way between the registries.',
      { net: f.show(net), unit: f.currency, price: f.show(counted), guild: f.show(Math.round(f.feeBps) / 100), way: f.show(NETWORK_FEE_BPS / 100) })
    : tp('guildNet.paysHomePlain', 'You get {net} {unit} at home: {price} less {way} % for the way between the registries, and the share of the Guild there.',
      { net: f.show(net), unit: f.currency, price: f.show(counted), way: f.show(NETWORK_FEE_BPS / 100) }), note)
}
