/** V0689 89-CP: sums and dates as every contracts page writes them. A sum is never rounded: up to eight places, and no tail of zeros. */
import { formatTokenAmount } from '@/config/currencies'
import { appLocale } from '@/services/appLocale'
import type { Formats } from './next'

const num = (v: string | number) => formatTokenAmount(v, { decimals: 8 })

export const contractFormats: Formats = {
  num,
  sum: (v, currency) => `${num(v)} ${currency}`,
  day: iso => new Date(iso).toLocaleDateString(appLocale(), { day: 'numeric', month: 'short' }),
  clock: iso => new Date(iso).toLocaleTimeString(appLocale(), { hour: '2-digit', minute: '2-digit' }),
}
