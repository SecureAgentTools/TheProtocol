/**
 * V0684 84-PB (B3): Pocket's My agents cut each agent's address twice (shortened, then ellipsis) and hid the end, which is
 * the part that tells agents apart: every row read "did:theprotocol:sand……". The row now shows the end, and the line wraps
 * rather than cutting it.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { computed, reactive, ref } from 'vue'
import fs from 'node:fs'
import path from 'node:path'

const h = vi.hoisted(() => ({ getMyAgents: vi.fn() }))
vi.mock('@/services/api/agents', () => ({ agentApi: { getMyAgents: (...a: unknown[]) => h.getMyAgents(...a) } }))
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

const A = 'did:theprotocol:sandbox-a-3f2e1d0c-9b8a-4766-8554-43322110a1b2'
const B = 'did:theprotocol:sandbox-a-3f2e1d0c-9b8a-4766-8554-43322110c3d4'

async function page(agents: Array<Record<string, unknown>>) {
  h.getMyAgents.mockResolvedValue(agents)
  const w = mount(PocketAgents, { global: { stubs: { Icon: true } } })
  for (let i = 0; i < 4; i++) await flushPromises()
  return w
}

describe("Pocket's My agents tells agents apart by their address", () => {
  beforeEach(() => { h.getMyAgents.mockReset() })

  it('shows the end of each long address, with the whole one on hover', async () => {
    const w = await page([{ did: A, name: 'One' }, { did: B, name: 'Two' }, { did: 'did:theprotocol:guild-poster', name: 'Three' }])
    const lines = w.findAll('.pg-did')
    expect(lines.map((l) => l.text())).toEqual(['did:…43322110a1b2', 'did:…43322110c3d4', 'did:theprotocol:guild-poster'])
    expect(lines[0].attributes('title')).toBe(A)
  })

  it('never cuts that line again (the rule is read from the style: jsdom lays nothing out)', () => {
    const sfc = fs.readFileSync(path.resolve(__dirname, 'PocketAgents.vue'), 'utf8')
    const rule = sfc.slice(sfc.indexOf('\n.pg-did {'), sfc.indexOf('}', sfc.indexOf('\n.pg-did {')))
    expect(rule).toContain('overflow-wrap: anywhere')
    expect(rule).not.toContain('ellipsis')
    expect(rule).not.toContain('nowrap')
  })
})
