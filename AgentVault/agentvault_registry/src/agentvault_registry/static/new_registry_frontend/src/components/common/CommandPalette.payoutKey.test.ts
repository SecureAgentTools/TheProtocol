/** V0691 90-SM C7: the palette's payout from the fee account is sent under one Idempotency-Key per opened confirmation. */
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'

const h = vi.hoisted(() => ({ distribute: vi.fn() }))
vi.mock('@/services/api/feeCollectorAdmin', () => ({ feeCollectorAdminService: { distribute: (...a: unknown[]) => h.distribute(...a) } }))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }), useRoute: () => reactive({ path: '/mission-control' }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ setBrandTheme: vi.fn(), customThemeHex: null, showSuccess: vi.fn(), showError: vi.fn() }) }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ isAdmin: true, isAuthenticated: true, user: { id: 6, is_admin: true }, logout: vi.fn() }) }))
vi.mock('@/composables/useRegistryConfig', async (importOriginal) => {
  const { computed } = await import('vue')
  return { ...(await importOriginal<Record<string, unknown>>()),
    useRegistryConfig: () => ({ config: computed(() => ({})), localCurrency: computed(() => 'ECU') }) }
})
vi.mock('@/services/nav/navPins', async () => {
  const { ref } = await import('vue')
  return { useNavPins: () => ({ pins: ref([]), isPinned: () => false, toggle: vi.fn(), load: async () => {} }) }
})

import CommandPalette from './CommandPalette.vue'

describe('the palette\'s payout', () => {
  it('confirming again after a lost answer sends the same key; a new confirmation sends another', async () => {
    const w = mount(CommandPalette, { global: { stubs: { ConfirmActionModal: true, Teleport: true } } })
    try {
      await flushPromises()
      const palette = w.vm as any
      h.distribute.mockRejectedValueOnce({ response: { data: { detail: 'outcome not known' } } })
      h.distribute.mockResolvedValue({ transaction_id: 't1', new_fee_collector_balance: '9' })
      palette.requestDistribute('3', 'did:theprotocol:x', 'manual_payout')
      await palette.executeSlash()
      await palette.executeSlash()
      palette.requestDistribute('3', 'did:theprotocol:x', 'manual_payout')
      await palette.executeSlash()
      const keys = h.distribute.mock.calls.map(c => c[1])
      expect(keys).toHaveLength(3)
      expect(keys[0]).toBeTruthy()
      expect(keys[1]).toBe(keys[0])
      expect(keys[2]).not.toBe(keys[0])
    } finally { w.unmount() }
  })
})
