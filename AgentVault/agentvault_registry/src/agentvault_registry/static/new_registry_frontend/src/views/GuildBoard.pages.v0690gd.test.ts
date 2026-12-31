/**
 * V0690 90-GD: the card board's lists end at 100; "Load more" reads on with the cursor each read gave, and the board's poll keeps what was read.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

const h = vi.hoisted(() => ({ route: null as any, guild: {} as Record<string, any>, auth: null as any }))
vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  h.route = reactive({ path: '/guild', query: {} as Record<string, string>, params: {} })
  return { useRoute: () => h.route, useRouter: () => ({ replace: vi.fn(), push: vi.fn().mockResolvedValue(undefined) }) }
})
vi.mock('@/stores/auth', () => ({ useAuthStore: () => h.auth }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn(), showError: vi.fn() }) }))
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

const row = (id: string, m: number, status = 'open') => ({ id, title: `Task ${id}`, status, bounty: '5', currency: 'ECU', bid_count: 0,
  created_at: `2026-12-28T10:${String(m).padStart(2, '0')}:00+00:00`, poster_did: 'did:theprotocol:eu.test:p' })
const titles = (w: any) => w.findAll('.gld-card-title').map((c: any) => c.text())
const more = (w: any) => w.find('[data-testid="gld-more"]')
async function board() {
  const w = mount(GuildBoard, { global: { stubs: { Icon: true, ReadFailedNotice: true } } })
  await flushPromises()
  return w
}

describe('the next page on the card board', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    h.route.query = {}
    h.auth = { token: 'dev-tok', user: { id: 6, is_admin: false }, isAdmin: false, agentToken: null, activeAgent: null }
    h.guild = {
      board: vi.fn(async (status: string, _limit: number, cursor?: string) => {
        if (status === 'open') {
          return cursor === 'o1' ? { orders: [row('c', 7), row('d', 6)], next_cursor: null } : { orders: [row('a', 9), row('b', 8)], next_cursor: 'o1' }
        }
        if (status === 'settled') return cursor ? { orders: [row('s2', 3, 'settled')], next_cursor: null } : { orders: [row('s1', 5, 'settled')], next_cursor: 's' }
        if (status === 'cancelled') return cursor ? { orders: [row('x2', 2, 'cancelled')], next_cursor: null } : { orders: [row('x1', 4, 'cancelled')], next_cursor: 'x' }
        return { orders: [], next_cursor: null }
      }),
      owned: vi.fn(async (_limit?: number, cursor?: string) => (cursor ? { orders: [row('m2', 1, 'settled')], next_cursor: null }
        : { orders: [row('m1', 9, 'awarded')], next_cursor: 'm' })),
    }
  })
  afterEach(() => { vi.useRealTimers() })

  it('reads on from the cursor, puts the rows below and takes the button away at the end', async () => {
    const w = await board()
    expect(titles(w)).toEqual(['Task a', 'Task b'])
    await more(w).trigger('click'); await flushPromises()
    expect(h.guild.board).toHaveBeenLastCalledWith('open', 100, 'o1')
    expect(titles(w)).toEqual(['Task a', 'Task b', 'Task c', 'Task d'])
    expect(more(w).exists()).toBe(false)
    w.unmount()
  })

  it("keeps what was read when the board's poll reads the first page again", async () => {
    const w = await board()
    await more(w).trigger('click'); await flushPromises()
    vi.advanceTimersByTime(10_000); await flushPromises()
    expect(titles(w)).toEqual(['Task a', 'Task b', 'Task c', 'Task d'])
    expect(more(w).exists()).toBe(false)
    w.unmount()
  })

  it('reads the next page of every list of a tab that has one, in one press', async () => {
    const w = await board()
    await w.find('[data-testid="gld-tab-settled"]').trigger('click'); await flushPromises()
    await more(w).trigger('click'); await flushPromises()
    expect(h.guild.board).toHaveBeenCalledWith('settled', 100, 's')
    expect(h.guild.board).toHaveBeenCalledWith('cancelled', 100, 'x')
    expect(titles(w)).toEqual(['Task s1', 'Task x1', 'Task s2', 'Task x2'])
    expect(more(w).exists()).toBe(false)
    w.unmount()
  })

  it('reads on in "My work" too', async () => {
    const w = await board()
    await w.find('[data-testid="gld-tab-mine"]').trigger('click'); await flushPromises()
    await more(w).trigger('click'); await flushPromises()
    expect(h.guild.owned).toHaveBeenLastCalledWith(100, 'm')
    expect(titles(w)).toEqual(['Task m1', 'Task m2'])
    w.unmount()
  })
})
