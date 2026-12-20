/**
 * V0687 87-FP2, point 5: the Terms window's two buttons on a phone.
 *
 * At 390 px the row held "Later" and the long "I accept Terms of Service 2.7" side by side, Later narrow and the accept label wrapped to
 * two lines in a wider button: two different widths, the main button last. Now the accept button comes first in the window's order
 * and the two stand one below the other as wide as the card (390 px and narrower); where the window is wide the row looks as it did,
 * Later on the left and the accept button on the right.
 * BASE (cbf2f5eb0): Later first, a wrapping row.
 */
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { reactive } from 'vue'

const h = vi.hoisted(() => ({ cfg: null as any, user: null as any }))
vi.mock('@/services/legal/config', async () => {
  const { ref: r } = await import('vue')
  return { useLegalConfig: () => ({ config: r(h.cfg), state: r('loaded'), reload: vi.fn() }), loadLegalConfig: vi.fn().mockResolvedValue(null) }
})
vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({ isAuthenticated: true, get user() { return h.user }, refreshProfile: vi.fn().mockResolvedValue(true) }),
}))
vi.mock('@/services/api/client', () => ({ apiClient: { post: vi.fn().mockResolvedValue({ data: { accepted: true } }) } }))

import LegalReconsentModal from './LegalReconsentModal.vue'

const CFG = { tos_version: '2.7', effective_label: '20 January 2027', documents: { terms: '2.7', age18: '1' }, documents_effective_label: { terms: '20 January 2027' } }
const USER = { tos_current_version: '2.7', tos_reconsent_required: true, reconsent_documents: ['terms'], reconsent_versions: { terms: '2.7' },
  reconsent_effective: { terms: '2027-01-20' }, reconsent_effective_label: { terms: '20 January 2027' } }

beforeEach(() => { sessionStorage.clear(); h.cfg = CFG; h.user = reactive({ ...USER }) })

describe("the Terms window's two buttons", () => {
  it('the accept button comes first and Later second, in one row element', () => {
    const w = mount(LegalReconsentModal, { global: { stubs: { Teleport: true } } })
    const row = w.find('[data-testid="legal-reconsent-actions"]')
    expect(row.exists()).toBe(true)
    const ids = row.findAll('button').map((b) => b.attributes('data-testid'))
    expect(ids).toEqual(['legal-reconsent-accept', 'legal-reconsent-later'])
    expect(row.find('[data-testid="legal-reconsent-accept"]').text()).toContain('I accept')
  })

  it('on a phone (480 px and narrower) the row is a column and both buttons are as wide as the card; wide, it keeps its old look', () => {
    const src = readFileSync(resolve(__dirname, 'LegalReconsentModal.vue'), 'utf8')
    const style = src.slice(src.indexOf('<style'))
    // wide: the accept button on the right, Later on its left (the order reversed on the row, so the window's order stays accept first)
    expect(style).toMatch(/\.lrc-actions\s*\{[^}]*flex-direction:\s*row-reverse[^}]*justify-content:\s*flex-start/)
    // narrow: one below the other, each as wide as the card
    const narrow = style.match(/@media\s*\(max-width:\s*(\d+)px\)\s*\{([\s\S]*?)\n\}/)
    expect(narrow, 'a media rule for the phone').not.toBeNull()
    expect(Number(narrow![1])).toBeGreaterThanOrEqual(390)
    expect(narrow![2]).toMatch(/\.lrc-actions\s*\{[^}]*flex-direction:\s*column[^}]*align-items:\s*stretch/)
    expect(narrow![2]).toMatch(/\.lrc-actions \.nc-btn\s*\{[^}]*width:\s*100%/)
  })
})
