/**
 * V0683 83-GR: a set can change neither document people accept (set 2.8 changes the Privacy Policy alone). The notice names the day of the
 * document it asks for, as the registry serves it (documents_effective_label), never the set's day; a registry older than that names only its
 * set's day, which was the document's own. RED before: the notice read the set's day ("applies from 15 December 2026" for Terms 2.6 of 26 December).
 */
import { describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ cfg: null as any, user: {} as any }))
vi.mock('@/services/legal/config', async () => {
  const { ref: r } = await import('vue')
  return { useLegalConfig: () => ({ config: r(h.cfg), state: r(h.cfg ? 'loaded' : 'failed'), reload: vi.fn() }) }
})
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ isAuthenticated: true, user: h.user }) }))
vi.mock('@/services/api/client', () => ({ apiClient: { post: vi.fn() } }))

import LegalReconsentModal from './LegalReconsentModal.vue'

const SET_28 = { tos_version: '2.6', effective: '2026-12-15', effective_label: '15 December 2026', documents: { terms: '2.6', operators: '2.7', age18: '1' },
  documents_effective_label: { terms: '26 December 2026', operators: '27 December 2026' } }

function body(user: any, cfg: any): string {
  h.user = user
  h.cfg = cfg
  const w = mount(LegalReconsentModal, { global: { stubs: { Teleport: true } } })
  const text = w.find('.lrc-body').text()
  w.unmount()
  return text
}

describe('the re-acceptance notice names the asked document\'s own day', () => {
  it('names the Terms\' day when the Terms are asked, never the set\'s', () => {
    const t = body({ tos_current_version: '2.6', tos_reconsent_required: true, reconsent_documents: ['terms', 'operators'] }, SET_28)
    expect(t).toContain('applies from 26 December 2026.')
    expect(t).not.toContain('15 December 2026')
  })

  it('names the operator terms\' day when they alone are asked', () => {
    const t = body({ tos_current_version: '2.6', tos_reconsent_required: false, reconsent_documents: ['operators'] }, SET_28)
    expect(t).toContain('27 December 2026')
  })

  it('names the set\'s day for a registry that names no document\'s day', () => {
    const { documents_effective_label: _drop, ...older } = SET_28
    const t = body({ tos_current_version: '2.6', tos_reconsent_required: true, reconsent_documents: ['terms'] }, older)
    expect(t).toContain('applies from 15 December 2026.')
  })
})
