/** V0689 89-CP: the form of a new contract: what is typed, what it adds up to, what is sent, and what is kept on the device. */

export interface PartDraft { title: string; amount: string; day: string }
export interface Draft { provider: string; title: string; scope: string; parts: PartDraft[]; answerBy: string }

export const emptyPart = (): PartDraft => ({ title: '', amount: '', day: '' })
export const emptyDraft = (): Draft => ({ provider: '', title: '', scope: '', parts: [emptyPart()], answerBy: '' })

const AMOUNT = /^\d+(\.\d{1,8})?$/
const UNIT = 100_000_000n

/** A sum as whole hundred-millionths, or null when it is no sum: a comma counts as the decimal point. */
export function units(v: string): bigint | null {
  const s = String(v).trim().replace(',', '.')
  if (!AMOUNT.test(s)) return null
  const [whole, frac = ''] = s.split('.')
  return BigInt(whole) * UNIT + BigInt(frac.padEnd(8, '0') || '0')
}

/** One comma or point between 1 to 3 digits (not a lone 0) and exactly 3: "1.000" is a thousand to one reader and one to another. */
export function twoReadings(v: string): { big: string; small: string } | null {
  const m = /^([1-9]\d{0,2})[.,](\d{3})$/.exec(String(v).trim())
  if (!m) return null
  const rest = m[2].replace(/0+$/, '')
  return { big: `${m[1]}${m[2]}`, small: rest ? `${m[1]}.${rest}` : m[1] }
}

/** What a person typed into a sum field: null where it is no sum or can be read as two. */
export const typed = (v: string): bigint | null => (twoReadings(v) ? null : units(v))

/** A number this page puts into a field itself, written so that it has one reading. */
export const oneReading = (s: string): string => (twoReadings(s) ? `${s}0` : s)

export function asSum(n: bigint): string {
  const frac = (n % UNIT).toString().padStart(8, '0').replace(/0+$/, '')
  return `${n / UNIT}${frac ? `.${frac}` : ''}`
}

/** The exact sum of the parts that hold a sum. */
export const totalOf = (parts: PartDraft[]): string => asSum(parts.reduce((n, p) => n + (typed(p.amount) ?? 0n), 0n))

/** The last minute of a day of the form, in the reader's own time. */
export const endOfDay = (day: string): Date => new Date(`${day}T23:59:00`)

const secondsUntil = (day: string, now: number) => Math.round((endOfDay(day).getTime() - now) / 1000)

export type Missing = 'title' | 'provider' | 'part_unclear' | 'part_amount' | 'past_day'

/** What keeps the offer from being sent: nothing when it may go. */
export function missingOf(d: Draft, now: number): Missing | null {
  if (!d.title.trim()) return 'title'
  if (d.provider.trim() && !/^did:[a-z0-9]+:.+/i.test(d.provider.trim())) return 'provider'
  if (d.parts.some(p => twoReadings(p.amount))) return 'part_unclear'
  if (d.parts.some(p => !((units(p.amount) ?? 0n) > 0n))) return 'part_amount'
  if ([d.answerBy, ...d.parts.map(p => p.day)].some(day => day && secondsUntil(day, now) < 60)) return 'past_day'
  return null
}

/** The body of POST /contracts/v2. The deadline of the whole is the latest day of its parts. */
export function bodyOf(d: Draft, now: number, draft = false): Record<string, any> {
  const days = d.parts.map(p => p.day).filter(Boolean).sort()
  const last = days[days.length - 1]
  const scope = d.scope.trim()
  return {
    title: d.title.trim(),
    total_amount: totalOf(d.parts),
    milestones: d.parts.map((p, i) => ({
      title: p.title.trim() || `${i + 1}`,
      amount: asSum(units(p.amount) ?? 0n),
      ...(p.day ? { due_seconds: secondsUntil(p.day, now) } : {}),
    })),
    ...(scope ? { terms: { scope_description: scope } } : {}),
    ...(d.provider.trim() ? { provider_did: d.provider.trim() } : {}),
    ...(d.answerBy ? { offer_expires_seconds: secondsUntil(d.answerBy, now) } : {}),
    ...(last ? { deadline_seconds: secondsUntil(last, now) } : {}),
    ...(draft ? { draft: true } : {}),
  }
}

interface KV { getItem(k: string): string | null; setItem(k: string, v: string): void; removeItem(k: string): void }

/** What was typed stays on this device, per person and per acting agent, until it is sent. */
export function draftShelf(store: KV, person: string | number, agent: string) {
  const key = `contractDraft.v1.${person}.${agent}`
  return {
    read(): Draft | null {
      try {
        const d = JSON.parse(store.getItem(key) || 'null')
        return d && typeof d.title === 'string' && Array.isArray(d.parts) && d.parts.length ? { ...emptyDraft(), ...d } : null
      } catch { return null }
    },
    write(d: Draft) { try { store.setItem(key, JSON.stringify(d)) } catch { /* a full or closed store keeps nothing */ } },
    clear() { try { store.removeItem(key) } catch { /* nothing to clear */ } },
  }
}

/** A sum of the registry as it would be typed, without the zeros behind the point; nothing for no sum. A contract's parts arrive as
 *  numbers, other sums as strings with up to ten places. */
function typedSum(v: string | number): string {
  let s = String(v)
  if (/e/i.test(s)) s = Number(v).toFixed(8)      // below a millionth a number is written with an exponent
  if (s.includes('.')) s = s.replace(/0+$/, '').replace(/\.$/, '')
  const n = units(s)
  return n ? oneReading(asSum(n)) : ''
}

/** A new offer filled in from a contract that is there already: the same work, parts and sums; days are chosen anew. */
export function draftFrom(c: { title: string; terms?: Record<string, any> | null; provider_did?: string | null; milestones?: Array<{ title: string; amount: string }> | null }): Draft {
  return {
    provider: c.provider_did || '', title: c.title || '', scope: String(c.terms?.scope_description || ''), answerBy: '',
    parts: c.milestones?.length ? c.milestones.map(m => ({ title: m.title || '', amount: typedSum(m.amount), day: '' })) : [emptyPart()],
  }
}
