/**
 * V0687 87-SP: a split of a disputed order whose payout stopped stands as it was made. The order page says so to an administrator, who can go on with
 * that split and with no other, and a refusal is shown in its own words.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

const h = vi.hoisted(() => ({ route: null as any, auth: null as any, guild: {} as Record<string, any>, ui: {} as Record<string, any> }))
vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  h.route = reactive({ path: '/guild', query: {} as Record<string, string>, params: {} })
  return { useRoute: () => h.route, useRouter: () => ({ replace: vi.fn(async () => undefined), push: vi.fn().mockResolvedValue(undefined) }) }
})
vi.mock('@/stores/auth', () => ({ useAuthStore: () => h.auth }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => h.ui }))
vi.mock('@/composables/useCurrency', async () => {
  const { computed } = await import('vue')
  return { useCurrency: () => ({ localCurrency: computed(() => 'ECU') }) }
})
vi.mock('@/services/api/guild', () => ({
  guildApi: new Proxy({}, { get: (_t, k: string) => (h.guild[k] ??= vi.fn().mockResolvedValue({ orders: [], total: 0 })) }),
}))
vi.mock('@/services/api/organizationService', () => ({ organizationService: { listOrganizations: vi.fn(async () => []) } }))
vi.mock('@/composables/useRegistryConfig', () => ({ loadRegistryConfig: vi.fn(async () => ({})), useRegistryConfig: () => ({ config: { value: {} } }) }))

import GuildBoard from './GuildBoard.vue'

const OWED = { via: 'admin_resolve', worker_share: '0.35', worker: '35.0000000000', poster: '65.0000000000', held: '100.0000000000', stake: 'release',
  note: 'as both agreed', owed: true }
const detail = (status: string, payload: unknown) => ({
  order: { id: 'gwo_s', title: 'Harbour map', status, bounty: '100', currency: 'ECU', poster_did: 'did:x:poster', worker_did: 'did:x:worker', deliverable: null },
  bids: [], names: {},
  events: [{ seq: 1, event_type: 'posted', payload: {}, created_at: '2026-12-19T01:00:00Z' },
    { seq: 5, event_type: 'resolving', actor_did: 'admin:3', payload, created_at: '2026-12-19T02:00:00Z' },
    { seq: 6, event_type: 'payout_failed', actor_did: 'admin:3', payload: { error: 'no answer' }, created_at: '2026-12-19T02:00:01Z' }],
})
async function open(status = 'resolving', payload: unknown = OWED, admin = true) {
  h.auth = { token: 'dev-tok', user: { id: 3, is_admin: admin }, isAdmin: admin, agentToken: null, activeAgent: null }
  h.guild.detail = vi.fn(async () => detail(status, payload))
  h.route.query = { order: 'gwo_s' }
  const w = mount(GuildBoard, { global: { stubs: { Icon: true, ReadFailedNotice: true } } })
  await flushPromises()
  return w
}

describe('a split that is owed, on the order page', () => {
  beforeEach(() => { h.guild = {}; h.route.query = {}; h.ui = { showSuccess: vi.fn(), showError: vi.fn() } })

  it('an administrator goes on with the split as it was made', async () => {
    const w = await open()
    try {
      const owed = w.find('[data-testid="gld-owed"]')
      expect(owed.text()).toContain('35% to the worker and 65% to the poster, but its payout is not confirmed')
      expect(owed.find('input').exists()).toBe(false)                 // the share is the split's, not a new one
      h.guild.resolve = vi.fn(async () => ({ ok: true }))
      await owed.find('[data-testid="gld-owed-go"]').trigger('click')
      await flushPromises()
      expect(h.guild.resolve.mock.calls).toEqual([['gwo_s', 0.35]])
      expect(h.ui.showSuccess).toHaveBeenCalledTimes(1)
    } finally { w.unmount() }
  })

  it('a refusal is shown in its words, as a sentence or as the object the registry sends as JSON text', async () => {
    const w = await open()
    try {
      const go = async (error: any) => {
        h.guild.resolve = vi.fn().mockRejectedValue(error)
        await w.find('[data-testid="gld-owed-go"]').trigger('click')
        await flushPromises()
        return h.ui.showError.mock.calls.at(-1)[1]
      }
      const sentence = 'Guild order gwo_s is split, but its payout is not confirmed: the ledger did not answer.'
      expect(await go({ response: { status: 502, data: { detail: sentence } } })).toBe(sentence)
      // recorded from the route while the poster's funds are held
      const message = 'The funds of did:x:poster are held. Nothing moved: ask again once the hold ends.'
      const body = JSON.stringify({ error: 'funds_hold_waits', message, hold_ids: ['fh_1'] })
      expect(await go({ response: { status: 423, data: { error: { detail: body, type: 'error' }, status: 423, detail: body } } })).toBe(message)
      expect(await go({ message: 'Network Error' })).toBe('Network Error')
      expect(await go({ message: 'Request failed with status code 500', response: { status: 500, data: {} } })).toBe('Request failed with status code 500')
    } finally { w.unmount() }
  })

  it('is offered to nobody else, and for no other order', async () => {
    const cases = [['resolving', OWED, false], ['resolving', { via: 'dispute_payout' }, true], ['settled', OWED, true], ['disputed', OWED, true]] as const
    for (const [status, payload, admin] of cases) {
      const w = await open(status, payload, admin)
      try {
        expect(w.find('[data-testid="gld-owed"]').exists(), `${status} ${admin}`).toBe(false)
        expect(w.find('.gld-slider').exists(), `${status} ${admin}`).toBe(status === 'disputed')      // a disputed order is split anew, by the slider
      } finally { w.unmount() }
    }
  })

  it('a disputed order is split by the share the slider shows', async () => {
    const w = await open('disputed', OWED)
    try {
      h.guild.resolve = vi.fn(async () => ({ ok: true }))
      await w.find('.gld-slider').setValue('0.6')
      await w.find('.gld-resolve button').trigger('click')
      await flushPromises()
      expect(h.guild.resolve.mock.calls).toEqual([['gwo_s', 0.6]])
    } finally { w.unmount() }
  })
})
