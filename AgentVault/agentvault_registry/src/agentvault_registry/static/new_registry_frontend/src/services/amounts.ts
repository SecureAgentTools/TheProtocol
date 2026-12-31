/**
 * Sums of decimal amounts as the registry writes them ("2.000000"), added without floating point: up to 18 places.
 */
const PLACES = 18
const ONE = 10n ** BigInt(PLACES)

function units(amount: string): bigint {
  const m = /^\s*(\d+)(?:\.(\d*))?\s*$/.exec(String(amount ?? ''))
  if (!m) return 0n
  return BigInt(m[1]!) * ONE + BigInt(((m[2] || '') + '0'.repeat(PLACES)).slice(0, PLACES))
}

const text = (total: bigint): string => {
  const whole = total / ONE
  const rest = String(total % ONE).padStart(PLACES, '0').replace(/0+$/, '')
  return rest ? `${whole}.${rest}` : String(whole)
}

export function sumAmounts(amounts: string[]): string {
  return text(amounts.reduce((a, x) => a + units(x), 0n))
}

/** Whether this is an amount as a person writes it: digits, with a point or not. */
export const isAmount = (value: string): boolean => /^\s*\d+(\.\d{1,18})?\s*$/.test(String(value ?? ''))

/** a - b, or null when b is the larger one. */
export function minusAmounts(a: string, b: string): string | null {
  const left = units(a) - units(b)
  return left < 0n ? null : text(left)
}
