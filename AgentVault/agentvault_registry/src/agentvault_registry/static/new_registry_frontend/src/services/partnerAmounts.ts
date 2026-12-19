/**
 * V0686 86-TP: exact decimal arithmetic for the amounts the partners page shows. The ledgers answer amounts as decimal STRINGS
 * ("13", "0.5", and a Python Decimal can print "0E-18" or "5E+3"); a float would turn 21.2 x 3 into 63.599999999999994 and
 * round the sum of what a treaty moved. Amounts are kept as a BigInt scaled by 10^18 (the ledgers' own precision).
 *
 * A value that is missing or not a number is `null`, and every function passes `null` on: the page then says "not read" and
 * never draws 0 for a number it could not read.
 */

const SCALE = 18
const ONE = 10n ** BigInt(SCALE)
const DECIMAL = /^([+-]?)(\d+)(?:\.(\d+))?(?:[eE]([+-]?\d+))?$/

/** A decimal amount scaled by 10^18, or null when it is not one (null, undefined, '', 'abc', NaN, Infinity). */
export type Dec = bigint | null

export function parseDec(v: unknown): Dec {
  if (typeof v === 'number') {
    if (!Number.isFinite(v)) return null
    v = String(v)
  }
  if (typeof v !== 'string') return null
  const m = DECIMAL.exec(v.trim())
  if (!m) return null
  const [, sign, whole, frac = '', exp = '0'] = m
  const digits = BigInt(whole + frac)
  const shift = Number(exp) - frac.length + SCALE
  if (!Number.isSafeInteger(shift) || Math.abs(shift) > 400) return null
  const scaled = shift >= 0 ? digits * 10n ** BigInt(shift) : digits / 10n ** BigInt(-shift)
  return sign === '-' ? -scaled : scaled
}

/** a - b, null when either could not be read */
export function subDec(a: Dec, b: Dec): Dec {
  return a === null || b === null ? null : a - b
}

/** a x pct / 100, truncated at the ledgers' 18 places; null when either could not be read */
export function percentOf(a: Dec, pct: Dec): Dec {
  if (a === null || pct === null) return null
  return (a * pct) / (100n * ONE)
}

/** the plain decimal string of a scaled amount: no exponent, no trailing zeros ("-0.5", "21.2", "3") */
export function decToString(d: Dec): string | null {
  if (d === null) return null
  const neg = d < 0n
  const abs = neg ? -d : d
  const whole = abs / ONE
  const frac = (abs % ONE).toString().padStart(SCALE, '0').replace(/0+$/, '')
  return (neg ? '-' : '') + whole.toString() + (frac ? '.' + frac : '')
}

/** the amount in the reader's number format (grouping and decimal mark of `locale`), exact to 18 places; null stays null */
export function formatDec(d: Dec, locale: string): string | null {
  const s = decToString(d)
  if (s === null) return null
  let nf: Intl.NumberFormat
  try { nf = new Intl.NumberFormat(locale, { maximumFractionDigits: SCALE }) } catch { nf = new Intl.NumberFormat(undefined, { maximumFractionDigits: SCALE }) }
  // a decimal string is formatted exactly by Intl.NumberFormat v3 (Chrome 106, Safari 15.4, Firefox 116); an older engine reads it as a number, which is right for every amount a person reads
  return nf.format(s as unknown as number)
}
