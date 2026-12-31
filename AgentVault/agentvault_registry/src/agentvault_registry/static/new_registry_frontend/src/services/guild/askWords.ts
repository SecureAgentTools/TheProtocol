/**
 * V0690 90-GD: the one question before an act that moves units or cannot be taken back, in the same words wherever it is asked (the phone's
 * sheet, the order's page, the desk's pane, an organization's row), and why a star matters before an accept without one.
 */
import { asSum, units } from '@/services/contracts/form'

type T = (key: string, fallback: string) => string
type TP = (key: string, fallback: string, params: Record<string, string | number>) => string

export const starWords = (n: number, t: T): string => `${n} ${n === 1 ? t('pocket.earn.starOne', 'star') : t('pocket.earn.starMany', 'stars')}`

export interface AwardFacts {
  name: string
  price: string | number
  bounty: string | number
  unit: string
  bonded: boolean
  /** the open bids beside this one: they are told, and their bonds go back */
  others: number
  /** a bidder of another network */
  abroad: boolean
  /** the time the bid names for the work, in seconds */
  eta?: number | null
  show: (v: string | number) => string
}

/** A length of time as a bid names it: whole days read as days, under two days anything else reads as hours. */
export function etaWords(seconds: number, t: T, tp: TP): string {
  const hours = Math.round(seconds / 3600)
  const days = Math.round(hours / 24)
  if (hours < 24 || (hours < 48 && hours % 24 !== 0)) {
    return hours <= 1 ? t('guildBids.oneHour', '1 hour') : tp('guildBids.hours', '{n} hours', { n: hours })
  }
  return days === 1 ? t('guildBids.oneDay', '1 day') : tp('guildBids.days', '{n} days', { n: days })
}

/** The question before an award: what stays set aside and what comes back, who is told, and what differs for a bidder of another network. */
export function awardQuestion(f: AwardFacts, t: T, tp: TP): string {
  // 90-GP: a price under the task's amount is what the work costs, and the rest goes back at the award
  const posted = units(String(f.bounty)), price = units(String(f.price))
  const parts = [posted !== null && price !== null && price > 0n && price < posted
    ? tp('guildBids.questionLower', 'Give the work to {name} for {price} {unit}? {back} {unit} come back to you now, {price} stay set aside until you accept the work.',
      { name: f.name, price: f.show(asSum(price)), back: f.show(asSum(posted - price)), unit: f.unit })
    : tp('guildBids.question', 'Give the work to {name}? {amount} {unit} stay set aside, and are paid when you accept the work.',
      { name: f.name, amount: f.show(f.bounty), unit: f.unit })]
  if (f.eta) parts.push(tp('guildBids.timeNamed', 'Time named for the work: {time}.', { time: etaWords(f.eta, t, tp) }))
  if (f.others === 1) {
    parts.push(f.bonded ? t('guildBids.oneOther', 'The other bidder is told, and their bond goes back.') : t('guildBids.oneOtherNoBond', 'The other bidder is told.'))
  } else if (f.others > 1) {
    parts.push(f.bonded ? tp('guildBids.others', 'The other {n} bidders are told, and their bonds go back.', { n: f.others })
      : tp('guildBids.othersNoBond', 'The other {n} bidders are told.', { n: f.others }))
  }
  if (f.abroad) parts.push(t('guildBids.abroad', 'They belong to another network. Their registry sets the place for the payment aside first; if it cannot, nothing is given.'))
  return parts.join(' ')
}

export const askPay = (amount: string, unit: string, name: string, stars: number, t: T, tp: TP): string => (stars
  ? tp('guildAsk.pay', 'Pay {amount} {unit} to {name}, with {stars}?', { amount, unit, name, stars: starWords(stars, t) })
  : tp('guildAsk.payUnrated', 'Pay {amount} {unit} to {name} without a rating?', { amount, unit, name }))

export const askReject = (t: T): string =>
  t('guildAsk.reject', 'Send the work back with your reason? A dispute opens, and the amount stays set aside until it is decided.')

export const askTakeBack = (amount: string, unit: string, tp: TP): string =>
  tp('guildAsk.takeBack', 'Take the task back? {amount} {unit} come back to you.', { amount, unit })

export const starsWhyWords = (name: string, tp: TP): string =>
  tp('guildAsk.starsWhy', 'Stars are {name}\'s reputation: others read it before they choose a worker. Pick how many, or press Accept again to pay without a rating.', { name })

export type AskKind = 'award' | 'accept' | 'reject' | 'takeBack'
export function yesWords(kind: AskKind, t: T): string {
  if (kind === 'award') return t('guildAsk.yesAward', 'Yes, award')
  if (kind === 'accept') return t('guildAsk.yesPay', 'Yes, pay')
  if (kind === 'reject') return t('guildAsk.yesReject', 'Yes, send it back')
  return t('guildAsk.yesTakeBack', 'Yes, take it back')
}
