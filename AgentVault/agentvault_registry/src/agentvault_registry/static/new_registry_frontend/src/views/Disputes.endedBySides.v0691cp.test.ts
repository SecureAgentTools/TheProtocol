// V0691 91-CP: a record the two sides ended without a ruling is closed as DISMISSED with no ruler. The page names what they did, in its
// list, its detail and its timeline, and offers no correction of a ruling there.
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'

const h = vi.hoisted(() => ({ readAll: vi.fn(), queue: vi.fn() }))
vi.mock('@/services/api/disputes', async (orig) => ({
  ...(await orig<Record<string, unknown>>()),
  disputesApi: { readAll: h.readAll, rulerQueue: h.queue },
}))
vi.mock('@/composables/useCurrency', async () => {
  const { ref } = await import('vue')
  return { useCurrency: () => ({ localCurrency: ref('ECU') }) }
})
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ activeAgent: { did: 'did:theprotocol:a' }, isAuthenticated: true,
  isAdmin: true, user: { id: 1, is_admin: true }, availableAgents: [] }) }))

import Disputes from './Disputes.vue'

const stubs = { Icon: true, DisputeTimeline: true, DisputeAnalytics: true, ReadFailedNotice: true, teleport: true, RouterLink: true }
const Empty = { render: () => null }
const record = (kind: string, ruled_by: number | null = null) => ({ id: 5, status: 'dismissed', ruling: 'DISMISSED', ruled_by, reason: 'other',
  claimant_did: 'did:theprotocol:a', respondent_did: 'did:theprotocol:b', description: 'd', filed_by: 'party',
  created_at: '2026-12-28T10:00:00+00:00', updated_at: '2026-12-29T10:00:00+00:00', evidence: [],
  outcome: { reputation: [], enforcement: null, money: { kind, by: 'payer' } } })

async function opened(row: ReturnType<typeof record>) {
  h.readAll.mockResolvedValue({ rows: [row], stats: { total_disputes: 1, open_disputes: 0, resolved_disputes: 0, resolution_rate: 0,
    average_resolution_time: 1, capped: false } })
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/disputes', component: Empty }] })
  await router.push('/disputes')
  const w = mount(Disputes, { global: { stubs, plugins: [router] } })
  await flushPromises()
  const card = w.find('.drc-status-pill').text()
  await w.find('.drc-card__cta').trigger('click')
  await flushPromises()
  await w.find('[data-tab="ruling"]').trigger('click')
  return { w, card }
}

beforeEach(() => {
  setActivePinia(createPinia())
  h.readAll.mockReset()
  h.queue.mockReset().mockResolvedValue({ items: [] })
})

describe('a dispute the two sides ended themselves', () => {
  it.each([['let_go', 'Let go'], ['pay_after_all', 'Paid after all'], ['given_back', 'Work given back'],
    ['signed_split', 'Ended by both sides'], ['left', 'Ended without a ruling']])('%s reads "%s", never Dismissed', async (kind, word) => {
    const { w, card } = await opened(record(kind))
    expect(card).toBe(word)
    expect(w.find('.drc-detail-header .drc-status-pill').text()).toBe(word)
    expect(w.find('.drc-ruling-banner__label').text()).toBe(word)
    expect(w.find('[data-testid="dispute-ended-note"]').text()).toContain('No ruling was made.')
    expect(w.find('[data-testid="dispute-correct"]').exists()).toBe(false)
    await w.find('[data-tab="timeline"]').trigger('click')
    const last = (w.findComponent({ name: 'DisputeTimeline' }).props('activities') as { id: string; title: string }[]).find((a) => a.id === 'ruling')
    expect(last?.title).toBe(word)
    w.unmount()
  })

  it('CONTROL: a dismissal somebody ruled reads Dismissed and can be corrected', async () => {
    const { w, card } = await opened(record('contract_split', 3))
    expect(card).toBe('Dismissed')
    expect(w.find('[data-testid="dispute-ended-note"]').exists()).toBe(false)
    expect(w.find('[data-testid="dispute-correct"]').exists()).toBe(true)
    w.unmount()
  })
})
