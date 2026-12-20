/**
 * V0687 87-FP part B: the notice about new Terms.
 *
 * BASE (6b7221f3d): the notice took each document's version (except the Terms') and its day from the legal config the page read when it
 * started, which a page kept for weeks; a refused version (409) showed the registry's JSON in a toast and the next press sent the same
 * old version; the title named the Terms alone, the button named no document; and "Later" was keyed by the Terms' version alone, so it
 * also hid a second document that stayed open. Each test marked BASE fails there.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'

const h = vi.hoisted(() => ({
  cfg: null as any, user: null as any, post: vi.fn(), refresh: vi.fn(), loadLegal: vi.fn(), profiles: [] as any[],
}))
vi.mock('@/services/legal/config', async () => {
  const { ref: r } = await import('vue')
  return { useLegalConfig: () => ({ config: r(h.cfg), state: r('loaded'), reload: vi.fn() }), loadLegalConfig: (...a: unknown[]) => h.loadLegal(...a) }
})
vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({ isAuthenticated: true, get user() { return h.user }, refreshProfile: () => h.refresh() }),
}))
vi.mock('@/services/api/client', () => ({ apiClient: { post: (...a: unknown[]) => h.post(...a) } }))

import LegalReconsentModal from './LegalReconsentModal.vue'

// the page started when set 2.5 was served: its legal config is weeks old
const STALE = { tos_version: '2.5', effective_label: '3 November 2026', documents: { terms: '2.5', operators: '2.4', age18: '1' },
  documents_effective_label: { terms: '3 November 2026', operators: '3 November 2026' } }
const BOTH = {
  tos_current_version: '2.7', tos_reconsent_required: true, reconsent_documents: ['terms', 'operators'],
  reconsent_versions: { terms: '2.7', operators: '2.9' },
  reconsent_effective: { terms: '2027-01-20', operators: '2027-01-20' },
  reconsent_effective_label: { terms: '20 January 2027', operators: '20 January 2027' },
}
const ONLY_OPERATORS = { ...BOTH, tos_reconsent_required: true, reconsent_documents: ['operators'],
  reconsent_versions: { operators: '2.9' }, reconsent_effective: { operators: '2027-01-20' }, reconsent_effective_label: { operators: '20 January 2027' } }
const conflict = (document: string, served: string) => Object.assign(new Error('409'), {
  response: { status: 409, data: { detail: { code: 'legal_version_mismatch', document, served, message: `The current version of ${document} is ${served}; reload and accept that.` } } },
})

function open(user: any, cfg: any = STALE) {
  h.user = reactive({ ...user })
  h.cfg = cfg
  return mount(LegalReconsentModal, { global: { stubs: { Teleport: true } } })
}
const text = (w: any, sel: string) => (w.find(sel).exists() ? w.find(sel).text() : '')

beforeEach(() => {
  sessionStorage.clear()
  h.post.mockReset().mockResolvedValue({ data: { accepted: true } })
  h.loadLegal.mockReset().mockResolvedValue(null)
  h.refresh.mockReset().mockResolvedValue(true)
})
afterEach(() => { sessionStorage.clear() })

describe('B2: what the notice shows and sends is what the registry said in the answer that asks', () => {
  it('sends each document at the version of the profile\'s answer, not at the version of an old legal config (BASE: operators 2.4)', async () => {
    const w = open(BOTH)
    await w.find('[data-testid="legal-reconsent-accept"]').trigger('click')
    await flushPromises()
    expect(h.post.mock.calls.map((c) => [c[0], c[1]])).toEqual([
      ['/legal/accept', { document: 'terms', version: '2.7' }],
      ['/legal/accept', { document: 'operators', version: '2.9' }],
    ])
    w.unmount()
  })

  it('shows each document with its own version and its own day from the same answer (BASE: the old config\'s 2.4 and 3 November 2026)', () => {
    const w = open(BOTH)
    const rows = w.findAll('.lrc-docs li').map((li) => li.text().replace(/\s+/g, ' '))
    expect(rows[0]).toContain('v2.7'); expect(rows[0]).toContain('20 January 2027')
    expect(rows[1]).toContain('v2.9'); expect(rows[1]).toContain('20 January 2027')
    expect(w.text()).not.toContain('3 November 2026')
    expect(w.text()).not.toContain('v2.4')
    w.unmount()
  })

  it('a registry older than this (no versions in the answer) is read as before, from the legal config (control)', async () => {
    const { reconsent_versions: _v, reconsent_effective: _e, reconsent_effective_label: _l, ...older } = BOTH
    const w = open(older, { ...STALE, tos_version: '2.7', documents: { terms: '2.7', operators: '2.9' }, documents_effective_label: { terms: '20 January 2027', operators: '20 January 2027' } })
    await w.find('[data-testid="legal-reconsent-accept"]').trigger('click')
    await flushPromises()
    expect(h.post.mock.calls.map((c) => c[1].version)).toEqual(['2.7', '2.9'])
    w.unmount()
  })
})

describe('B3: a refused version is read again and said in words', () => {
  it('terms accepted, operators refused: the profile and the legal config are read afresh, one sentence stands, no JSON, and the next press sends the version in force', async () => {
    h.post.mockImplementation(async (_u: string, b: any) => { if (b.document === 'operators' && b.version === '2.9') throw conflict('operators', '2.10'); return { data: {} } })
    // the registry moved on to 2.10 while the window was open; the re-read profile says so and no longer lists the accepted Terms
    h.refresh.mockImplementation(async () => { h.user.reconsent_documents = ['operators']; h.user.reconsent_versions = { operators: '2.10' }; h.user.reconsent_effective_label = { operators: '1 February 2027' }; return true })
    const w = open(BOTH)
    await w.find('[data-testid="legal-reconsent-accept"]').trigger('click')
    await flushPromises()
    expect(h.refresh).toHaveBeenCalled()
    expect(h.loadLegal).toHaveBeenCalledWith(true)
    const said = text(w, '[data-testid="legal-reconsent-notice"]')
    expect(said).toContain('Federation Operator Terms'); expect(said).toContain('2.10')
    expect(said).not.toMatch(/[{}"]|legal_version_mismatch|reload and accept that/)
    expect(w.find('.lrc-error').exists()).toBe(false)
    // the notice stands with the right version
    expect(w.findAll('.lrc-docs li')).toHaveLength(1)
    expect(text(w, '.lrc-docs')).toContain('v2.10')
    h.post.mockClear()
    await w.find('[data-testid="legal-reconsent-accept"]').trigger('click')
    await flushPromises()
    expect(h.post.mock.calls.map((c) => c[1])).toEqual([{ document: 'operators', version: '2.10' }])   // BASE: the same old version again
    w.unmount()
  })

  it('the accept call names 409 as an answer it expects (BASE: the client\'s toast printed the registry\'s JSON)', async () => {
    const w = open(BOTH)
    await w.find('[data-testid="legal-reconsent-accept"]').trigger('click')
    await flushPromises()
    for (const c of h.post.mock.calls) expect(c[2]).toEqual({ expectedStatuses: [409] })
    w.unmount()
  })

  it('a failure that is not a refused version still says the old sentence (control)', async () => {
    h.post.mockRejectedValue(Object.assign(new Error('boom'), { response: { status: 500, data: {} } }))
    const w = open(BOTH)
    await w.find('[data-testid="legal-reconsent-accept"]').trigger('click')
    await flushPromises()
    expect(text(w, '.lrc-error')).toContain('could not be recorded')
    expect(w.find('[data-testid="legal-reconsent-notice"]').exists()).toBe(false)
    w.unmount()
  })
})

describe('B4: title, text and button name the open documents, each with its own version', () => {
  it('the Terms alone', () => {
    const w = open({ ...BOTH, reconsent_documents: ['terms'], reconsent_versions: { terms: '2.7' } })
    expect(text(w, '#lrc-title')).toBe('The Terms of Service have changed')
    expect(text(w, '[data-testid="legal-reconsent-accept"]')).toBe('I accept Terms of Service 2.7')
    w.unmount()
  })
  it('the operator terms alone (BASE: "The Terms of Service have changed" and "I accept version 2.7")', () => {
    const w = open(ONLY_OPERATORS)
    expect(text(w, '#lrc-title')).toBe('The Federation Operator Terms have changed')
    expect(text(w, '[data-testid="legal-reconsent-body"]')).toContain('Federation Operator Terms (2.9) applies from 20 January 2027')
    expect(text(w, '[data-testid="legal-reconsent-accept"]')).toBe('I accept Federation Operator Terms 2.9')
    w.unmount()
  })
  it('both', () => {
    const w = open(BOTH)
    expect(text(w, '#lrc-title')).toBe('The Terms of Service and the Federation Operator Terms have changed')
    expect(text(w, '[data-testid="legal-reconsent-accept"]')).toBe('I accept Terms of Service 2.7 + Federation Operator Terms 2.9')
    w.unmount()
  })
  it('one accepted and the other refused: only the open one is left, in the title and on the button', async () => {
    h.post.mockImplementation(async (_u: string, b: any) => { if (b.document === 'operators') throw conflict('operators', '2.10'); return { data: {} } })
    h.refresh.mockImplementation(async () => { h.user.reconsent_documents = ['operators']; h.user.reconsent_versions = { operators: '2.10' }; return true })
    const w = open(BOTH)
    await w.find('[data-testid="legal-reconsent-accept"]').trigger('click')
    await flushPromises()
    expect(text(w, '#lrc-title')).toBe('The Federation Operator Terms have changed')
    expect(text(w, '[data-testid="legal-reconsent-accept"]')).toBe('I accept Federation Operator Terms 2.10')
    w.unmount()
  })
})

describe('B6: the notice comes back after a reload while an acceptance is open, unless "Later" was pressed for this very set', () => {
  it('a reload with nothing dismissed shows the notice', async () => {
    const w = open(ONLY_OPERATORS)
    await flushPromises()
    expect(w.find('[data-testid="legal-reconsent"]').exists()).toBe(true)
    w.unmount()
    const again = open(ONLY_OPERATORS)             // the next opening: the profile restored, the registry's answer in
    await flushPromises()
    expect(again.find('[data-testid="legal-reconsent"]').exists()).toBe(true)
    again.unmount()
  })
  it('"Later" hides this set, also after a reload of the same tab, and is not a decision for any other set', async () => {
    const w = open(BOTH)
    await w.find('[data-testid="legal-reconsent-later"]').trigger('click')
    expect(w.find('[data-testid="legal-reconsent"]').exists()).toBe(false)
    w.unmount()
    const reload = open(BOTH)
    await flushPromises()
    expect(reload.find('[data-testid="legal-reconsent"]').exists(), 'the same set stays put for this session').toBe(false)
    reload.unmount()
    // the Terms were accepted meanwhile, one document stays open at the same Terms version (BASE: still hidden)
    const next = open(ONLY_OPERATORS)
    await flushPromises()
    expect(next.find('[data-testid="legal-reconsent"]').exists()).toBe(true)
    next.unmount()
  })
  it('a newer version of the same document asks again (BASE: hidden while the Terms\' version is the same)', async () => {
    const w = open(ONLY_OPERATORS)
    await w.find('[data-testid="legal-reconsent-later"]').trigger('click')
    w.unmount()
    const newer = open({ ...ONLY_OPERATORS, reconsent_versions: { operators: '2.10' } })
    await flushPromises()
    expect(newer.find('[data-testid="legal-reconsent"]').exists()).toBe(true)
    newer.unmount()
  })
  it('an answer that carries the versions needs no legal config to show (the config read may be late or failed)', async () => {
    const w = open(ONLY_OPERATORS, null)
    await flushPromises()
    expect(w.find('[data-testid="legal-reconsent"]').exists()).toBe(true)
    w.unmount()
  })
})
