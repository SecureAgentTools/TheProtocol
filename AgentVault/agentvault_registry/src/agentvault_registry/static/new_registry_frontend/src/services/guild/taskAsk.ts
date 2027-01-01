// 92-FN: the questions a list of open tasks is asked (the server's services/guild_match), as the address carries them: the desk, the phone and
// the network page read and write the same names, so a link to a search opens that search.
export interface TaskAsk {
  q?: string
  skill?: string
  min_amount?: string
  max_amount?: string
  has_test?: '1'
  no_bond?: '1'
  sort?: 'amount' | 'due'
  fits?: '1'        // each row judged for the acting agent; the address carries the question, never whose it is
}
export const ASK_KEYS = ['q', 'skill', 'min_amount', 'max_amount', 'has_test', 'no_bond', 'sort', 'fits'] as const

const word = (v: unknown, max: number): string => (typeof v === 'string' ? v.trim().slice(0, max) : '')
/** A number as typed (a comma is a point), or '' where it is none: the server refuses what is no number. */
export const amountWord = (v: unknown): string => {
  const s = word(v, 30).replace(',', '.')
  return /^\d+(\.\d+)?$/.test(s) ? s : ''
}

/** What an address asks. Anything the read would refuse is left out. */
export function askFromQuery(query: Record<string, unknown>): TaskAsk {
  const out: TaskAsk = {}
  const q = word(query.q, 400)
  if (q) out.q = q
  const skill = word(query.skill, 255)
  if (skill) out.skill = skill
  for (const k of ['min_amount', 'max_amount'] as const) {
    const n = amountWord(query[k])
    if (n) out[k] = n
  }
  if (query.has_test === '1') out.has_test = '1'
  if (query.no_bond === '1') out.no_bond = '1'
  if (query.sort === 'amount' || query.sort === 'due') out.sort = query.sort
  if (query.fits === '1') out.fits = '1'
  return out
}

/** The same address with this question in place of the one it carried. */
export function withAsk<T extends Record<string, unknown>>(query: T, ask: TaskAsk): Record<string, unknown> {
  const out: Record<string, unknown> = { ...query }
  for (const k of ASK_KEYS) delete out[k]
  return { ...out, ...askFromQuery(ask as Record<string, unknown>) }
}

/** As the reads take it (GET /guild/orders, /work-items, /guild/network-board); `agent` is whom "Fits" asks for. */
export function askParams(ask: TaskAsk, agent?: string | null): Record<string, string | boolean> {
  const { has_test, no_bond, fits, ...rest } = ask
  return { ...rest, ...(has_test ? { has_test: true } : {}), ...(no_bond ? { no_bond: true } : {}), ...(fits && agent ? { fits: agent } : {}) } as Record<string, string | boolean>
}
