// V0691 91-PD: a ruled dispute about a payment says what the ruling did with it, in words that stay true later.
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
  user: { id: 1 }, availableAgents: [] }) }))

import Disputes from './Disputes.vue'

const stubs = { Icon: true, DisputeTimeline: true, DisputeAnalytics: true, ReadFailedNotice: true, teleport: true, RouterLink: true }
const Empty = { render: () => null }
const ruled = (money: Record<string, unknown>) => ({ id: 5, status: 'CLOSED', ruling: 'IN_FAVOR_OF_COMPLAINANT', reason: 'other',
  complainant_did: 'did:theprotocol:a', defendant_did: 'did:theprotocol:b', description: 'd', filed_by: 'party',
  created_at: '2026-12-28T10:00:00+00:00', updated_at: '2026-12-29T10:00:00+00:00', evidence: [], outcome: { money } })

async function outcomeOf(money: Record<string, unknown>) {
  h.readAll.mockResolvedValue({ rows: [ruled(money)], stats: { total_disputes: 1, open_disputes: 0, resolved_disputes: 1, resolution_rate: 100,
    average_resolution_time: 1, capped: false } })
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/disputes', component: Empty }] })
  await router.push('/disputes')
  const w = mount(Disputes, { global: { stubs, plugins: [router] } })
  await flushPromises()
  await w.find('.drc-card__cta').trigger('click')
  await flushPromises()
  await w.find('[data-tab="ruling"]').trigger('click')
  const text = w.find('[data-testid="dispute-outcome"]').text()
  w.unmount()
  return text
}

beforeEach(() => {
  setActivePinia(createPinia())
  h.readAll.mockReset()
  h.queue.mockReset().mockResolvedValue({ items: [] })
})

describe('the outcome of a ruling about a payment', () => {
  it('says that the ruling pays it, with no word about when', async () => {
    const text = await outcomeOf({ kind: 'a2a_payment', token_id: 't', moves: true, amount: '2.000000', currency: 'ECU',
      why: 'It is paid once collecting is switched on again.' })
    expect(text).toContain('The ruling orders the payment of 2 ECU.')
    expect(text).toContain('It is paid once collecting is switched on again.')
    expect(text).not.toContain('now')
  })

  it('says why where nothing is paid', async () => {
    const text = await outcomeOf({ kind: 'a2a_payment', token_id: 't', moves: false, why: 'It was paid already.' })
    expect(text).toContain('It was paid already.')
    expect(text).not.toContain('The ruling orders')
  })
})
