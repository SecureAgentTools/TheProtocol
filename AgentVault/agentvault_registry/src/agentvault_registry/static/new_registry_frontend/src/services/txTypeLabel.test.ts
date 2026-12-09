import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { txTypeLabel } from './txTypeLabel'

/**
 * V0681 80-F2 token-economics 8 (gwo_04aab06be9d3a1446055510f): the Forex desk's recent list read "Fx Fx Swap Lock". The TEG stores an FX swap's
 * type as `fx_` + its reason, and the swap's reason is already `fx_swap_lock` (endpoints_treasury.py), so stored rows read `fx_fx_swap_lock`, and
 * the desk printed the code with its underscores as spaces. The label now says a repeated leading word once and writes FX as the acronym it is;
 * stored rows keep their value. RED before: the module did not exist and the desk printed "fx fx swap lock".
 */
describe('a transaction type as words', () => {
  it('says a repeated leading word once', () => {
    expect(txTypeLabel('fx_fx_swap_lock')).toBe('FX swap lock')
    expect(txTypeLabel('fx_swap_lock')).toBe('FX swap lock')
  })
  it('keeps every other type as its words', () => {
    expect(txTypeLabel('cross_teg_send')).toBe('cross teg send')
    expect(txTypeLabel('transfer')).toBe('transfer')
    expect(txTypeLabel('fee-collect')).toBe('fee collect')
  })
  it('reads an empty type as a transfer', () => {
    expect(txTypeLabel(null)).toBe('transfer')
    expect(txTypeLabel('__')).toBe('transfer')
  })
  it('is the label the Forex desk prints', () => {
    const src = fs.readFileSync(path.resolve(__dirname, '../views/ForexDesk.vue'), 'utf8')
    expect(src).toMatch(/import \{[^}]*txTypeLabel[^}]*\} from '@\/services\/txTypeLabel'/)
    expect(src).not.toMatch(/function txTypeLabel\(/)
  })
})
