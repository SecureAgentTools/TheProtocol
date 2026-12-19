/**
 * V0686 86-TR: the treasury desk carries a Tutorial Rewards tab. It is this registry's own catalog, so it is drawn for the
 * frame that serves the console and, for another frame selected above, says where the rewards are set instead of showing or
 * sending anything for the wrong frame. RED on V0684's tree: the tab does not exist.
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { computed, ref } from 'vue'

const h = vi.hoisted(() => ({ aggregate: vi.fn(), peerGet: vi.fn() }))
vi.mock('@/services/api/treasuryAdmin', () => ({ treasuryAdminService: { aggregate: (...a: unknown[]) => h.aggregate(...a) } }))
vi.mock('@/services/api/feeCollectorAdmin', () => ({
  feeCollectorAdminService: { info: vi.fn(async () => ({})), getPolicy: vi.fn(async () => ({})) },
}))
vi.mock('@/services/api/peer', () => ({ peerGet: (...a: unknown[]) => h.peerGet(...a) }))
vi.mock('@/composables/usePolledData', () => ({ usePolledData: (fn: () => unknown) => { fn(); return { pause() {}, resume() {} } } }))
vi.mock('@/composables/useCurrency', () => ({ useCurrency: () => ({ localCurrency: ref('ECU') }) }))
vi.mock('@/composables/useFrames', () => ({ useFrames: () => ({ frames: ref([{ key: 'asia', currency: 'ACU' }]) }) }))
vi.mock('@/composables/usePermissions', () => ({ usePermissions: () => ({ canMintAvt: computed(() => false) }) }))
vi.mock('@/stores/multiFrameSession', () => ({ useMultiFrameSession: () => ({ adminTokenFor: (k: string) => (k === 'asia' ? 'tok-asia' : null) }) }))
vi.mock('@/composables/useAdminFrames', () => {
  const local = { key: 'local', label: 'EU', sub: '', accentHex: '#0ff', isLocal: true, frameParam: 'local' }
  const asia = { key: 'asia', label: 'ASIA', sub: '', accentHex: '#f00', isLocal: false, frameParam: 'local' }
  return { useAdminFrames: () => ({ selectableFrames: computed(() => [local, asia]), resolveOption: (k: string) => (k === 'asia' ? asia : local) }) }
})
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ isAdmin: true, user: { is_admin: true } }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showError: vi.fn(), showSuccess: vi.fn(), setActiveFrame: vi.fn() }) }))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }))

import AdminTreasury from './AdminTreasury.vue'
import TutorialRewardsPanel from '@/components/admin/TutorialRewardsPanel.vue'

const aggregate = (did: string) => ({
  frame: 'local', period: '7d', as_of: '2026-12-13T08:00:00Z',
  supply_audit: { delta: 0, status: 'OK', agent_count: 3 },
  treasury: { balance: '1', treasury_did: did, error: null },
  totals_in_window: { minted: '0', fees_collected: '0', mint_count: 0, fee_count: 0, mint_truncated: false, fee_truncated: false },
  mints_by_reason: {}, top_fee_payers: [], recent_mints: [], sparkline: [],
})

let w: VueWrapper | null = null
async function desk() {
  h.aggregate.mockResolvedValue(aggregate('did:theprotocol:eu-treasury'))
  h.peerGet.mockResolvedValue(aggregate('did:theprotocol:asia-treasury'))
  w = mount(AdminTreasury, { global: { stubs: { Icon: true, ConfirmActionModal: true, TutorialRewardsPanel: true } } })
  for (let i = 0; i < 4; i++) await flushPromises()
}
async function openTab() {
  await w!.find('[data-testid="at-tab-tutorial-rewards"]').trigger('click')
  for (let i = 0; i < 4; i++) await flushPromises()
}

describe('the treasury desk\'s Tutorial Rewards tab', () => {
  afterEach(() => { w?.unmount(); w = null })

  it('has a tab, and it is not the tab that opens first', async () => {
    await desk()
    expect(w!.find('[data-testid="at-tab-tutorial-rewards"]').exists()).toBe(true)
    expect(w!.findComponent(TutorialRewardsPanel).exists()).toBe(false)
  })

  it('draws the page for the registry that serves the console', async () => {
    await desk()
    await openTab()
    expect(w!.findComponent(TutorialRewardsPanel).exists()).toBe(true)
    expect(w!.find('[data-testid="at-tab-tutorial-rewards"]').classes()).toContain('at-tab--active')
  })

  it('for another frame selected above, draws no page and says where the rewards are set', async () => {
    await desk()
    const asia = w!.findAll('.at-frame-btn').find((b) => b.text().trim() === 'asia')
    expect(asia, 'no asia button').toBeTruthy()
    await asia!.trigger('click')
    for (let i = 0; i < 4; i++) await flushPromises()
    await openTab()
    expect(w!.findComponent(TutorialRewardsPanel).exists()).toBe(false)
    expect(w!.find('[data-testid="at-tutorial-rewards-local"]').text()).toMatch(/set on the registry that serves this console/)
  })
})
