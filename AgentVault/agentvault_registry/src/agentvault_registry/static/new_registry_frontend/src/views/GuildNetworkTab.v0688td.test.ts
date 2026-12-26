/**
 * V0688 88-TD part 3: with the work desk on, the other networks' open orders have a visible door at every width.
 *
 * The Network tab (other networks' open orders, with the bid form) lived only on the card board, which the Guild's address shows
 * below 1,100 px or for ?post=1; on a desktop window the desk's Board listed this registry's orders and a worker saw no way to the
 * orders of a partner network (the walk of the treaty on the sandbox, 23 December). Now: the desk's tabs carry Network, whose address
 * (?network=1) is the card board at any width, opened on its Network tab.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { nextTick, reactive } from 'vue'

const h = vi.hoisted(() => ({ route: null as any, guild: {} as Record<string, any>, ui: {} as Record<string, any>, signedIn: true }))
vi.mock('vue-router', async (orig) => ({
  ...(await orig() as any),
  useRoute: () => h.route,
  useRouter: () => ({ replace: vi.fn(async () => undefined), push: vi.fn().mockResolvedValue(undefined) }),
}))
vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({ token: h.signedIn ? 'dev-tok' : '', isAuthenticated: h.signedIn, user: h.signedIn ? { id: 6 } : null, isAdmin: false, agentToken: null, activeAgent: null }),
}))
vi.mock('@/stores/ui', () => ({ useUIStore: () => h.ui }))
vi.mock('@/composables/useCurrency', async () => {
  const { computed } = await import('vue')
  return { useCurrency: () => ({ localCurrency: computed(() => 'ECU') }) }
})
vi.mock('@/services/api/guild', () => ({
  guildApi: new Proxy({}, { get: (_t, k: string) => (h.guild[k] ??= vi.fn().mockResolvedValue({ orders: [], total: 0 })) }),
}))
vi.mock('@/services/api/workItems', async (orig) => ({ ...(await orig() as any), listWorkItems: vi.fn(async () => ({ scope: 'board', items: [], next_cursor: null, filters: { applied: {}, not_applied: [] }, served: { tests: false } })) }))
vi.mock('@/services/api/organizationService', () => ({ organizationService: { listOrganizations: vi.fn(async () => []) } }))
vi.mock('@/composables/useRegistryConfig', async (orig) => ({ ...(await orig() as any), loadRegistryConfig: vi.fn(async () => ({})) }))

import GuildHome from './GuildHome.vue'
import GuildDesk from './GuildDesk.vue'
import GuildBoard from './GuildBoard.vue'

const at = (width: number) => Object.defineProperty(window, 'innerWidth', { configurable: true, value: width })
const stubs = { GuildBoard: { template: '<div data-testid="stub-board" />' }, GuildDesk: { template: '<div data-testid="stub-desk" />' } }
const route = (name: string, query: Record<string, any> = {}, tab?: string) => reactive({ name, params: tab ? { tab } : {}, query, hash: '', path: '/guild' })

beforeEach(() => { h.guild = {}; h.ui = { showSuccess: vi.fn(), showError: vi.fn() }; h.signedIn = true })
afterEach(() => at(1024))

describe('the Guild\'s address for the other networks\' orders', () => {
  it('?network=1 is the card board at any width, and the plain address is still the desk from 1,100 px', async () => {
    at(1440)
    h.route = route('guild', { network: '1' })
    const w = mount(GuildHome, { global: { stubs } })
    expect(w.find('[data-testid="stub-board"]').exists(), 'the Network tab has no door on a desktop window').toBe(true)
    expect(w.find('[data-testid="stub-desk"]').exists()).toBe(false)
    h.route.query = {}
    await nextTick()
    expect(w.find('[data-testid="stub-desk"]').exists()).toBe(true)
    expect(w.find('[data-testid="stub-board"]').exists()).toBe(false)
  })

  it('the other tabs of the desk stay the desk whatever else the address says', () => {
    at(1440)
    h.route = route('guild-tab', { network: '1' }, 'my-work')
    expect(mount(GuildHome, { global: { stubs } }).find('[data-testid="stub-desk"]').exists()).toBe(true)
  })
})

describe('the desk\'s tabs', () => {
  const desk = async (signedIn: boolean) => {
    h.signedIn = signedIn
    h.route = route('guild', {})
    const w = mount(GuildDesk, { global: { stubs: { Icon: true, WorkDetail: true, TemplatesTab: true, RouterLink: { props: ['to'], template: '<a :data-to="JSON.stringify(to)"><slot /></a>' } } } })
    await flushPromises()
    return w
  }

  it('carry Network right after the Board, for a visitor too, leading to ?network=1', async () => {
    for (const signedIn of [true, false]) {
      const w = await desk(signedIn)
      const keys = w.findAll('.wd-tab').map((a) => a.attributes('data-testid'))
      expect(keys.slice(0, 2), `signed in: ${signedIn}`).toEqual(['wd-tab-board', 'wd-tab-network'])
      const net = w.get('[data-testid="wd-tab-network"]')
      expect(JSON.parse(net.attributes('data-to')!)).toEqual({ name: 'guild', query: { network: '1' } })
      expect(net.text()).toBe('Network')
    }
  })
})

describe('the card board arriving from that address', () => {
  it('opens on the Network tab and reads the other networks\' board once; arriving plainly opens on the Board', async () => {
    h.guild.networkBoard = vi.fn(async () => ({ orders: [], total: 0, peers_polled: 1 }))
    h.route = route('guild', { network: '1' })
    const w = mount(GuildBoard, { global: { stubs: { Icon: true, ReadFailedNotice: true } } })
    await flushPromises()
    expect(w.get('[data-testid="gld-tab-network"]').attributes('aria-pressed')).toBe('true')
    expect(h.guild.networkBoard).toHaveBeenCalledTimes(1)
    h.guild = {}
    h.route = route('guild', {})
    const plain = mount(GuildBoard, { global: { stubs: { Icon: true, ReadFailedNotice: true } } })
    await flushPromises()
    expect(plain.get('[data-testid="gld-tab-open"]').attributes('aria-pressed')).toBe('true')
    expect(h.guild.networkBoard).toBeUndefined()
  })
})
