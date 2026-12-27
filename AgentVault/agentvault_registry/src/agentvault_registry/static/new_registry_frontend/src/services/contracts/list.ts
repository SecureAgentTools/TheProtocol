/** V0689 89-CP: the list of contracts: its groups, the order within them and the sums on top. */
import type { ContractLike, Group, Phrase, Row } from './next'

export const GROUPS: Group[] = ['yours', 'running', 'disputed', 'ended']

export const GROUP_WORDS: Record<Group | 'all', Phrase> = {
  yours: { key: 'contracts.group.yours', fallback: 'Waits for you' },
  running: { key: 'contracts.group.running', fallback: 'Running' },
  disputed: { key: 'contracts.group.disputed', fallback: 'In dispute' },
  ended: { key: 'contracts.group.ended', fallback: 'Ended' },
  all: { key: 'contracts.group.all', fallback: 'All' },
}

export const isGroup = (v: unknown): v is Group => (GROUPS as readonly string[]).includes(String(v))

export interface Figure { count: number; sums: Array<{ currency: string; count: number; amount: string; paid: string | null; held: string | null }> }
export type Figures = Record<Group, Figure>

/** Under a figure: what is held where work goes on, what was paid where it ended, the sum of what waits. A sum that is not
 *  known here (units held by another network's registry) gives no number rather than a smaller one. */
export function figureSum(group: Group, figure: Figure | undefined, sum: (v: string | number, currency: string) => string): string {
  const key = group === 'ended' ? 'paid' : group === 'yours' ? 'amount' : 'held'
  return (figure?.sums || []).map(x => x[key]).every(v => v !== null)
    ? (figure?.sums || []).map(x => sum(x[key] as string, x.currency)).join(' · ')
    : ''
}

export function total(figures: Figures | null): number {
  return figures ? GROUPS.reduce((n, g) => n + (figures[g]?.count || 0), 0) : 0
}

/** Within a group: what has ended by the newest end, everything else by the nearest moment that counts. */
export function ordered<T extends { row: Row; c: ContractLike }>(group: Group, list: T[]): T[] {
  const at = (x: T) => (x.row.at ? Date.parse(x.row.at) : NaN)
  return [...list].sort((a, z) => {
    const l = at(a)
    const r = at(z)
    if (Number.isNaN(l) || Number.isNaN(r)) return Number.isNaN(l) === Number.isNaN(r) ? 0 : Number.isNaN(l) ? 1 : -1
    return group === 'ended' ? r - l : l - r
  })
}
