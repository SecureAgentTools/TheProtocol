/**
 * V0682 82-S2: each peer's automatic slashing has a cap for any 24 hours. The panel says so in its lead, shows the cap
 * (an empty box: the amount per request, shown as the placeholder) and what the peer's requests took automatically in
 * the last 24 hours, and saves a new cap with the peer's other settings. An empty box sets the cap back to the amount
 * per request (null); the switch and the amount per request send no cap, so they never reset it.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

vi.mock('@/services/api/settlements', () => ({
  settlementsApi: { listPeerConfigs: vi.fn(), updatePeerConfig: vi.fn(), list: vi.fn() },
}))

import { settlementsApi } from '@/services/api/settlements'
import PeerAutoSlashPanel from './PeerAutoSlashPanel.vue'

const api = settlementsApi as unknown as { listPeerConfigs: ReturnType<typeof vi.fn>; updatePeerConfig: ReturnType<typeof vi.fn> }

function peers(cap: number | null) {
  return { peers: [{ id: 4, name: 'asia', base_url: 'https://asia.example', status: 'ACTIVE', auto_slash_enabled: true,
    auto_slash_max_avt: 10000, auto_slash_daily_cap: cap, auto_slash_daily_cap_in_force: cap ?? 10000,
    auto_slashed_last_24h: 600 }] }
}

async function panel() {
  const w = mount(PeerAutoSlashPanel)
  await flushPromises()
  return w
}

describe('the peers panel: automatic slashing within a cap for any 24 hours', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    api.listPeerConfigs.mockReset()
    api.updatePeerConfig.mockReset()
    api.updatePeerConfig.mockResolvedValue({})
  })

  it('says a request is taken only within the cap, and shows the cap and what was taken', async () => {
    api.listPeerConfigs.mockResolvedValue(peers(null))
    const w = await panel()
    expect(w.find('.pa-lead').text()).toContain('within its cap for any 24 hours')
    const box = w.find('[data-testid="peer-auto-slash-cap-4"]').element as HTMLInputElement
    expect(box.value).toBe('')
    expect(box.placeholder).toBe('10000')
    expect(w.find('[data-testid="peer-auto-slash-taken-4"]').text()).toBe('taken automatically in the last 24 hours: 600 of 10000')
  })

  it('saves a new cap with the peer\'s other settings, and an empty box sets it back to the amount per request', async () => {
    api.listPeerConfigs.mockResolvedValue(peers(2500))
    const w = await panel()
    const box = w.find('[data-testid="peer-auto-slash-cap-4"]')
    expect((box.element as HTMLInputElement).value).toBe('2500')
    await box.setValue('4000')
    await flushPromises()
    expect(api.updatePeerConfig).toHaveBeenLastCalledWith(4, { auto_slash_enabled: true, auto_slash_max_avt: 10000, auto_slash_daily_cap: 4000 })
    expect(w.find('[data-testid="peer-auto-slash-taken-4"]').text()).toContain('of 4000')
    await box.setValue('')
    await flushPromises()
    expect(api.updatePeerConfig).toHaveBeenLastCalledWith(4, { auto_slash_enabled: true, auto_slash_max_avt: 10000, auto_slash_daily_cap: null })
    expect(w.find('[data-testid="peer-auto-slash-taken-4"]').text()).toContain('of 10000')
  })

  it('the switch and the amount per request send no cap, so they keep it', async () => {
    api.listPeerConfigs.mockResolvedValue(peers(2500))
    const w = await panel()
    await w.find('[data-testid="peer-auto-slash-max-4"]').setValue('8000')
    await flushPromises()
    const calls = api.updatePeerConfig.mock.calls
    expect(calls.length).toBeGreaterThan(0)
    expect(calls[calls.length - 1][1]).not.toHaveProperty('auto_slash_daily_cap')
  })
})
