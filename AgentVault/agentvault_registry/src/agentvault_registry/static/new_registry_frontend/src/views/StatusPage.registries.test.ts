import { describe, it, expect, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { ref } from 'vue'

/**
 * V0679 79-ST (the Commander's screenshot of production's /status, 2026-11-28): one registry appears once, with its components under
 * it, and a component with no measured day says so instead of drawing ninety grey cells (EU OPA has a job nothing scrapes).
 */
const http = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock('@/services/api/client', () => ({ default: { get: http.get } }))
vi.mock('@/composables/useRegistryConfig', () => ({ useRegistryConfig: () => ({ journalEnabled: ref(false) }) }))

import StatusPage from './StatusPage.vue'

const day = (up: number | null) => [{ date: '2026-11-27', up }, { date: '2026-11-28', up }]
const comp = (o: Record<string, unknown>) => ({ status: 'up', latency_ms: 20, public_url: null, availability: 1, days_known: 2, days: day(1), ...o })

describe('V0679 79-ST: the status page', () => {
  it('lists each registry once, its components as sub-rows under it, and says when a component has no history', async () => {
    http.get.mockResolvedValue({ data: { overall: 'operational', checked_at: '2026-11-28T21:00:00Z', incidents: [], measured_dips: [], components: [
      comp({ key: 'eu-registry', name: 'EU Registry', group: 'core', job: 'eu-registry', registry: 'EU' }),
      comp({ key: 'eu-opa', name: 'EU OPA', group: 'core', job: 'eu-opa', registry: 'EU', availability: null, days_known: 0, days: day(null) }),
      comp({ key: 'rosa-regulator-teg', name: 'ROSA REGULATOR TEG', group: 'frame', job: 'rosa-teg', registry: 'ROSA REGULATOR', status: 'unknown',
             days_known: 0, availability: null, days: day(null) }),
      comp({ key: 'rosa-regulator', name: 'Rosa Regulator', group: 'frame', job: 'rosa-registry', registry: 'ROSA REGULATOR' }),
      comp({ key: 'asia', name: 'asia', group: 'frame', job: 'asia-registry', registry: 'ASIA' }),
      comp({ key: 'asia-teg', name: 'ASIA TEG', group: 'frame', job: 'asia-teg', registry: 'ASIA' }),
      comp({ key: 'shenzhen', name: 'shenzhen', group: 'operator', job: 'shenzhen-registry', registry: 'shenzhen' }),
    ] } })
    const w = mount(StatusPage, { global: { stubs: { RouterLink: true, ProtocolMark: true } } })
    await flushPromises()
    const rows = w.findAll('[data-testid="status-group-operator"] .st-row')
    expect(rows.map((r) => [r.attributes('data-testid'), r.attributes('data-sub') ?? ''])).toEqual([
      ['status-comp-rosa-regulator', ''], ['status-comp-rosa-regulator-teg', '1'],
      ['status-comp-asia', ''], ['status-comp-asia-teg', '1'],
      ['status-comp-shenzhen', ''],
    ])
    const heads = rows.filter((r) => !r.attributes('data-sub')).map((r) => r.attributes('data-registry'))
    expect(heads).toEqual(['ROSA REGULATOR', 'ASIA', 'shenzhen'])
    expect(new Set(heads).size).toBe(heads.length)
    expect(w.find('[data-testid="status-nohistory-eu-opa"]').text()).toBe('No history: nothing scrapes this component yet.')
    expect(w.find('[data-testid="status-comp-eu-opa"] .st-cell').exists()).toBe(false)
    expect(w.find('[data-testid="status-nohistory-eu-registry"]').exists()).toBe(false)
    expect(w.findAll('[data-testid="status-comp-eu-registry"] .st-cell').length).toBe(2)
    w.unmount()
  })
})
