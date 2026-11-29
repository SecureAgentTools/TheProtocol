/**
 * V0674 74-HB (order gwo_2ac332a4e6cf56fdacc0d7ea and its amendment): what of a fleet's own units is HELD, as the registry reports it
 * (GET /developers/me/teg-summary: `held`, `held_by_agent`, `authorized_open`, `treasuries`; services/held_units on the server).
 *
 * LOCKED read `total_staked_balance` alone, the voting locks (staking is out), so a fleet whose agents held thousands in bonds read 0.00.
 * LOCKED is now everything held: bonds, open AGORA buy escrow, Guild escrow from the agent's own wallet, escrowed contract totals not yet
 * released, and voting locks; TOTAL BALANCE is liquid plus held. An open payment authorization holds nothing (its units stay liquid until
 * settle), so it is named beside LOCKED and never added. LIQUID keeps its meaning and says how much of it sits in the organizations'
 * treasuries the developer owns.
 *
 * A registry before V0674 answers no `held`: the figures fall back to the voting locks and `fromServer` is false, so a view can say the
 * registry does not report the rest.
 */

export const HELD_KINDS = ['bonds', 'agora_buy_orders', 'guild_escrow', 'contract_escrow', 'voting_locks'] as const
export type HeldKind = typeof HELD_KINDS[number]

/** The i18n key and English fallback of each kind's label. */
export const HELD_LABELS: Record<HeldKind, [string, string]> = {
  bonds: ['fleetHeld.kind.bonds', 'Bonds'],
  agora_buy_orders: ['fleetHeld.kind.agoraBuyOrders', 'AGORA buy orders'],
  guild_escrow: ['fleetHeld.kind.guildEscrow', 'Guild escrow'],
  contract_escrow: ['fleetHeld.kind.contractEscrow', 'Contract escrow'],
  voting_locks: ['fleetHeld.kind.votingLocks', 'Voting locks'],
}

export interface HeldPart { kind: HeldKind; amount: number }
export interface Held {
  total: number
  parts: HeldPart[]            // the kinds holding something, largest first
  authorizedOpen: number       // promised by open payment authorizations: still liquid, never in `total`
  fromServer: boolean          // false: a registry before V0674, the total is its voting locks alone
}

function num(v: unknown): number {
  const n = Number(v)
  return Number.isFinite(n) ? n : 0
}

function fromKinds(kinds: Record<string, unknown> | null | undefined, fallbackStaked: unknown): Held {
  if (!kinds || typeof kinds !== 'object') {
    const staked = num(fallbackStaked)
    return { total: staked, parts: staked > 0 ? [{ kind: 'voting_locks', amount: staked }] : [], authorizedOpen: 0, fromServer: false }
  }
  const parts = HELD_KINDS.map(kind => ({ kind, amount: num(kinds[kind]) })).filter(p => p.amount > 0).sort((a, b) => b.amount - a.amount)
  const total = 'total' in kinds ? num(kinds.total) : parts.reduce((s, p) => s + p.amount, 0)
  return { total, parts, authorizedOpen: num(kinds.authorized_open), fromServer: true }
}

/** The fleet's held units, from the summary. */
export function fleetHeld(summary: any): Held {
  const h = fromKinds(summary?.held, summary?.total_staked_balance)
  if (h.fromServer) h.authorizedOpen = num(summary?.authorized_open)
  return h
}

/** One agent's held units, from the summary's `held_by_agent` (an agent holding nothing is absent there: zero), else its own staked field. */
export function agentHeld(summary: any, did: string | null | undefined, stakedFallback?: unknown): Held {
  if (summary?.held_by_agent && typeof summary.held_by_agent === 'object') {
    const row = did ? summary.held_by_agent[did] : null
    return row ? fromKinds(row, 0) : { total: 0, parts: [], authorizedOpen: 0, fromServer: true }
  }
  return fromKinds(null, stakedFallback)
}

/** TOTAL BALANCE: liquid plus held (the summary's own `total_with_held` when it reports one). */
export function fleetTotal(summary: any): number {
  if (summary?.total_with_held != null) return num(summary.total_with_held)
  return num(summary?.total_liquid_balance) + fleetHeld(summary).total
}

/** How much of LIQUID sits in the organizations' treasuries the developer owns: [{organization, amount}], and their sum. */
export function liquidInTreasuries(summary: any): { total: number; parts: { organization: string; amount: number }[] } {
  const parts = (Array.isArray(summary?.treasuries) ? summary.treasuries : [])
    .map((t: any) => ({ organization: String(t?.organization || ''), amount: num(t?.liquid) }))
    .filter((t: { amount: number }) => t.amount > 0)
  return { total: num(summary?.liquid_in_treasuries), parts }
}

type Tr = (key: string, fallback: string, params: Record<string, any>) => string   // the app's tp (composables/useI18n)

/** The split as lines (a tile's hover title, and the lines its tap shows). */
export function heldLines(h: Held, fmt: (n: number) => string, unit: string, tp: Tr): string[] {
  const lines = h.parts.map(p => `${tp(HELD_LABELS[p.kind][0], HELD_LABELS[p.kind][1], {})}: ${fmt(p.amount)} ${unit}`)
  if (!h.parts.length) lines.push(tp('fleetHeld.nothing', 'Nothing held', {}))
  if (h.authorizedOpen > 0) {
    lines.push(tp('fleetHeld.authorizedOpen', 'Promised to open payments (still liquid, not counted here): {amount} {unit}',
      { amount: fmt(h.authorizedOpen), unit }))
  }
  if (!h.fromServer) lines.push(tp('fleetHeld.olderRegistry', 'This registry reports only the voting locks.', {}))
  return lines
}

/** The LIQUID tile's lines: how much of it sits in an organization's treasury (none: no line). */
export function liquidLines(summary: any, fmt: (n: number) => string, unit: string, tp: Tr): string[] {
  return liquidInTreasuries(summary).parts.map(t => tp('fleetHeld.inTreasury', "{amount} {unit} of it in {organization}'s treasury",
    { amount: fmt(t.amount), unit, organization: t.organization }))
}
