import { describe, it, expect } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import en from '@/i18n/locales/en.json'

/**
 * V0683 83-PB: every physicalCard and computeCard key the physical card, the compute card, their filters and the pay
 * page's machine notice ask resolves in en.json, and the English there is the English the call site falls back to (a
 * wording fix lands in both, or this fails).
 */
const dirs = ['.', '../compute', '../../services/physical', '../../services/compute'].map((d) => path.resolve(__dirname, d))
const files = dirs.flatMap((d) => fs.readdirSync(d)
  .filter((f) => /\.(vue|ts)$/.test(f) && !/\.test\.ts$/.test(f))
  .map((f) => path.join(d, f)))
const CALL = /(?<![\w$.])(?:t|tp)\(\s*(['"])((?:physicalCard|computeCard)\.[A-Za-z0-9_.]+)\1\s*(?:,\s*(['"])((?:\\.|(?!\3)[^\\])*)\3)?/g

type Ask = { file: string; key: string; fallback: string | null }
const asks: Ask[] = []
for (const f of files) {
  const src = fs.readFileSync(f, 'utf8')
  for (const m of src.matchAll(CALL)) {
    asks.push({ file: path.basename(f), key: m[2], fallback: m[4] === undefined ? null : m[4].replace(/\\(['"\\])/g, '$1') })
  }
}
const resolve = (key: string): unknown => key.split('.').reduce<any>((o, k) => (o && typeof o === 'object' ? o[k] : undefined), en)

describe('the physical and compute cards\' keys resolve in en.json', () => {
  it('the scan sees the population it is about (not zero keys from a broken pattern)', () => {
    for (const f of ['PhysicalCard.vue', 'ComputeCard.vue', 'PayMachineNotice.vue', 'PhysicalFilters.vue', 'ComputeFilters.vue']) {
      expect(asks.some((a) => a.file === f), f).toBe(true)
    }
    expect(new Set(asks.map((a) => a.key)).size).toBeGreaterThanOrEqual(150)
  })

  it('every asked key is a string in en.json', () => {
    const missing = [...new Set(asks.filter((a) => typeof resolve(a.key) !== 'string').map((a) => `${a.file}: ${a.key}`))]
    expect(missing).toEqual([])
  })

  it('every call site names its English, and en.json holds the same English', () => {
    expect(asks.filter((a) => a.fallback === null).map((a) => `${a.file}: ${a.key}`)).toEqual([])
    const differ = asks.filter((a) => a.fallback !== null && resolve(a.key) !== a.fallback)
      .map((a) => `${a.file}: ${a.key}: en.json "${String(resolve(a.key))}" vs "${a.fallback}"`)
    expect(differ).toEqual([])
  })
})
