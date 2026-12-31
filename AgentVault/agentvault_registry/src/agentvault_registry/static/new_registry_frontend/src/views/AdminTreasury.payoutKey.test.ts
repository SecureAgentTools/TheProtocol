/**
 * V0691 90-SM C7: a payout from the fee account goes out under one Idempotency-Key per opened form, so pressing again after a
 * lost answer is the same payment; opening the form again is another one.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { computed, ref } from 'vue'

const h = vi.hoisted(() => ({ distribute: vi.fn(), post: vi.fn() }))
vi.mock('@/services/api/treasuryAdmin', () => ({ treasuryAdminService: { aggregate: vi.fn(async () => ({})) } }))
vi.mock('@/services/api/feeCollectorAdmin', () => ({
  feeCollectorAdminService: { info: vi.fn(async () => ({})), getPolicy: vi.fn(async () => ({})), distribute: (...a: unknown[]) => h.distribute(...a) },
}))
vi.mock('@/services/api/peer', () => ({ peerGet: vi.fn(async () => ({})) }))
vi.mock('@/composables/usePolledData', () => ({ usePolledData: () => ({ pause() {}, resume() {} }) }))
vi.mock('@/composables/useCurrency', () => ({ useCurrency: () => ({ localCurrency: ref('ECU') }) }))
vi.mock('@/composables/useFrames', () => ({ useFrames: () => ({ frames: ref([]) }) }))
vi.mock('@/composables/usePermissions', () => ({ usePermissions: () => ({ canMintAvt: computed(() => false) }) }))
vi.mock('@/stores/multiFrameSession', () => ({ useMultiFrameSession: () => ({ adminTokenFor: () => null }) }))
vi.mock('@/composables/useAdminFrames', () => {
  const local = { key: 'local', label: 'EU', sub: '', accentHex: '#0ff', isLocal: true, frameParam: 'local' }
  return { useAdminFrames: () => ({ selectableFrames: computed(() => [local]), resolveOption: () => local }) }
})
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ isAdmin: true, user: { is_admin: true } }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showError: vi.fn(), showSuccess: vi.fn(), setActiveFrame: vi.fn() }) }))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }))

import AdminTreasury from './AdminTreasury.vue'

let w: VueWrapper | null = null

describe('a payout from the fee account is sent under one key per opened form', () => {
  beforeEach(() => { h.distribute.mockReset() })
  afterEach(() => { w?.unmount(); w = null })

  it('pressing again after a lost answer sends the same key; a newly opened form sends another', async () => {
    w = mount(AdminTreasury, { global: { stubs: { Icon: true, ConfirmActionModal: true } } })
    await flushPromises()
    const desk = w.vm as any
    h.distribute.mockRejectedValueOnce({ response: { data: { detail: 'outcome not known' } } })
    h.distribute.mockResolvedValue({ transaction_id: 't1' })
    const fill = () => Object.assign(desk.distributeForm, { targetDid: 'did:theprotocol:x', amount: '3' })
    desk.openDistributeModal()
    fill()
    await desk.executeDistribute()
    await desk.executeDistribute()
    desk.openDistributeModal()
    fill()
    await desk.executeDistribute()
    const keys = h.distribute.mock.calls.map(c => c[1])
    expect(keys[0]).toBeTruthy()
    expect(keys[1]).toBe(keys[0])
    expect(keys[2]).not.toBe(keys[0])
  })
})
