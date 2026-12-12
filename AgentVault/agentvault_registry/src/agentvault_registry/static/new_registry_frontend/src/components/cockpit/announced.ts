/**
 * V0683 83-DZ: an agent's announcement read against the ask it announced. An announcement states some of the facts
 * (the server sends each comparable fact the agent left out as null, and the hand only when one was named), so the desk
 * compares the ask with the ask as the announcement describes it, which this module builds. Nothing here grants or
 * refuses anything: it feeds a banner.
 */

/* One plain decimal written two ways ("12", "+12", "12.0", "012.50"). A string amount is compared as its
 * written digits, never through a float (a JSON number has been read as one already, before any of this runs). Any
 * other form ("1e3", ".5") or anything longer than an amount runs to compares as written: a needless banner at worst.
 * The amount's pattern is anchored, runs in linear time and never reads more than 64 characters; the zeros are counted
 * by hand. */
const DECIMAL = /^([+-]?)(\d+)(?:\.(\d+))?$/
const AMOUNT_MAX_CHARS = 64
function plainDecimal(m: RegExpExecArray): string {
  const int = m[2], frac = m[3] || ''
  let i = 0
  while (i < int.length - 1 && int[i] === '0') i++
  let e = frac.length
  while (e > 0 && frac[e - 1] === '0') e--
  const whole = int.slice(i), part = frac.slice(0, e)
  const zero = whole === '0' && !part
  return `${m[1] === '-' && !zero ? '-' : ''}${whole}${part ? `.${part}` : ''}`
}
export function sameAmount(a: string, b: string): boolean {
  const x = a.trim(), y = b.trim()
  if (x === y) return true
  if (x.length > AMOUNT_MAX_CHARS || y.length > AMOUNT_MAX_CHARS) return false
  const mx = DECIMAL.exec(x), my = DECIMAL.exec(y)
  return !!mx && !!my && plainDecimal(mx) === plainDecimal(my)
}

/* What an agent stated, as text, whatever it sent: an object or a list stands as its JSON text, so it is
 * shown and compared (and differs) instead of stopping the queue that would render it. One the engine cannot write out
 * (nested too deep for it) stands as its bare shape. The desk hands over an announcement as it arrived, not a reactive
 * view of it. */
export function statedText(v: unknown): string {
  if (typeof v === 'string') return v
  if (typeof v === 'number' || typeof v === 'boolean') return String(v)
  try {
    return JSON.stringify(v)
  } catch {
    return Array.isArray(v) ? '[…]' : '{…}'
  }
}

/* Two units, trimmed, that differ at most in the case of letters a to z, compared character by character: the full
 * Unicode mapping would also read some other letters as these ("ſ" as "S", the Kelvin sign as "k"), and a unit that
 * only looks like the ask's is not the ask's. Two lengths that differ settle it at once. */
function sameUnit(a: string, b: string): boolean {
  const x = a.trim(), y = b.trim()
  if (x.length !== y.length) return false
  for (let i = 0; i < x.length; i++) {
    let c = x.charCodeAt(i), d = y.charCodeAt(i)
    if (c >= 97 && c <= 122) c -= 32
    if (d >= 97 && d <= 122) d -= 32
    if (c !== d) return false
  }
  return true
}

/* The facts a confirmation can hold as none (no counterparty, no home for it, no hand, no amount, no unit): the ones an
 * announcement can state as null and mean it. */
const NONE_STATABLE = new Set(['counterparty_did', 'counterparty_home_registry', 'acting_hand_did', 'amount', 'currency'])

/** The ask as the agent's announcement describes it, the ask's facts with each fact the announcement stated put over
 *  them. The server sends each comparable fact the agent left out as null (the hand: absent); such a fact keeps the
 *  ask's value, so only what was stated is compared, and only through a line the card shows: a counterparty through its
 *  own line, a unit through the amount line (so on an ask without an amount a unit is not compared). A plain decimal
 *  amount equal but for how it is written, or a unit that, trimmed, is equal but for the case of letters a to z, is the
 *  ask's own. A verb is compared only when the announcement's facts carry one.
 *  V0684 83-EA: `stated` names the comparable facts the agent stated (the server keeps them apart from the ones it left
 *  out): a fact stated as null reads as "none" (no counterparty, say) and is compared as such. Without it (an older
 *  announcement) an explicit null reads as left out, as before. A fact a confirmation always holds (the verb, the
 *  reference, the mandate, the agent) stated as null still reads as left out. */
export function announcedOver(ask: Record<string, any>, preview: Record<string, any> | null | undefined,
                              stated?: readonly unknown[] | null): Record<string, any> | null {
  if (!preview) return null
  const said: Record<string, string | null> = {}
  for (const [k, v] of Object.entries(preview)) if (v !== null && v !== undefined && v !== '') said[k] = statedText(v)
  if (Array.isArray(stated)) {
    for (const k of stated) if (typeof k === 'string' && NONE_STATABLE.has(k) && !(k in said)) said[k] = null
  }
  if (typeof said.currency === 'string' && ask.currency
      && sameUnit(said.currency, statedText(ask.currency))) said.currency = ask.currency
  if (typeof said.amount === 'string' && ask.amount !== null && ask.amount !== undefined
      && sameAmount(said.amount, statedText(ask.amount))) said.amount = ask.amount
  return { ...ask, ...said }
}
