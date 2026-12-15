/**
 * V0685 85-PM2 (design 84-PM section 5, voice): the page says the word its tab and its Menu row say (Agents), and the way to the desktop is
 * "the full console", the Menu's word, not "Advanced mode". BASE (85-PM tip): the title read "My agents" and the footer link "Advanced mode".
 */
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { computed, reactive, ref } from 'vue'

vi.mock('@/composables/useRegistryConfig', async (orig) => ({
  ...(await orig<typeof import('@/composables/useRegistryConfig')>()), useRegistryConfig: () => ({ config: { value: {} } }),
}))
vi.mock('@/services/api/agents', () => ({ agentApi: { getMyAgents: async () => ({ items: [], total: 0 }) } }))
vi.mock('@/services/api/developers', () => ({ developerApi: { getAgentBalancesBatch: async () => ({ balances: {} }) } }))
vi.mock('@/services/pocketMarks', () => ({ marksForMany: () => {} }))
vi.mock('vue-router', () => ({ useRoute: () => reactive({ query: {} }), useRouter: () => ({ replace: vi.fn(async () => {}), push: vi.fn(async () => {}) }) }))
vi.mock('@/composables/usePullToRefresh', () => ({
  usePullToRefresh: () => ({ ptrH: ref(0), ptrArmed: ref(false), onTouchStart() {}, onTouchMove() {}, onTouchEnd() {} }),
}))
vi.mock('@/composables/useCurrency', () => ({ useCurrency: () => ({ amount: (v: unknown) => String(v), localCurrency: computed(() => 'ECU') }) }))
vi.mock('@/composables/useActingContext', () => ({ useActingContext: () => ({ actingCurrencyLabel: computed(() => 'ECU') }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => reactive({ agentCreatedTick: 0, openQuickAgentModal: () => {} }) }))

import PocketAgents from './PocketAgents.vue'
import { CAPABILITIES } from '@/services/pocket/pocketHomes'

describe("the Agents page's own words", () => {
  it('the title is the tab\'s word and the footer door is the full console', async () => {
    const w = mount(PocketAgents, { global: { stubs: { Icon: true } } })
    for (let i = 0; i < 4; i++) await flushPromises()
    expect(w.find('.pg-title').text()).toBe('Agents')
    const door = w.find('[data-testid="pg-adv"]')
    expect(door.text()).toBe('the full console')
    expect(w.find('.pg-hint').text()).not.toMatch(/advanced/i)
  })

  it('the Menu names the same place with the same word', () => {
    expect(CAPABILITIES.find((c) => c.id === 'agents')!.where).toBe('Agents')
  })
})
