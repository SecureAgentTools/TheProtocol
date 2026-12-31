// 91-CH: the order page while changes are asked: the status word says whose turn it is, and the date is written short.
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

const h = vi.hoisted(() => ({ route: null as any, auth: null as any, guild: {} as Record<string, any> }))

vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  h.route = reactive({ path: '/guild/orders/gwo_1', query: {} as Record<string, string>, params: { id: 'gwo_1' } as Record<string, string> })
  return { useRoute: () => h.route, useRouter: () => ({ push: vi.fn(), replace: vi.fn() }), RouterLink: { template: '<a><slot /></a>', props: ['to'] } }
})
vi.mock('@/stores/auth', () => ({ useAuthStore: () => h.auth }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: vi.fn().mockResolvedValue({ data: {} }), post: vi.fn().mockResolvedValue({ data: {} }) } }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn(), showError: vi.fn() }) }))
vi.mock('@/services/api/chat', () => ({ chatApi: { listConversations: vi.fn(async () => ({ conversations: [] })) } }))
vi.mock('@/services/api/guild', () => ({
  guildApi: new Proxy({}, { get: (_t, k: string) => (h.guild[k] ??= vi.fn().mockResolvedValue({})) }),
}))

import GuildOrderPage from './GuildOrderPage.vue'

const POSTER = 'did:theprotocol:eu.theprotocol.cloud:poster'
const WORKER = 'did:theprotocol:eu.theprotocol.cloud:worker'
const base = { id: 'gwo_1', title: 'Ship it', spec: 'what done is', bounty: '10', currency: 'ECU', poster_did: POSTER, worker_did: WORKER, status: 'submitted',
  created_at: '2026-11-20T09:00:00Z', required_skills: [], deliverable: { text: 'done' }, delivery_no: 1 }
const ASKED = { hand_in_again: { by: 'payer', until: '2099-01-02T18:00:00Z', number: 2 },
  changes: [{ part: 1, round: 1, words: 'Name the sources.', until: '2099-01-02T18:00:00Z', answer: null }] }

async function page(order: Record<string, any>, me: string) {
  h.guild.detail = vi.fn(async () => ({ order: { ...base, ...order }, bids: [], events: [], names: {} }))
  h.auth = { token: 'tok', isAuthenticated: true, user: { id: 6 }, isAdmin: false, agentToken: 'agent-tok', activeAgent: { did: me, name: 'Me' } }
  const w = mount(GuildOrderPage, { global: { stubs: { Icon: true, ReadFailedNotice: true, CopyButton: true, DeliveryFields: true } } })
  await flushPromises()
  return w
}

describe('the order page while changes are asked', () => {
  beforeEach(() => { h.guild = {}; h.route.params = { id: 'gwo_1' } })

  it('says whose turn it is where the status stands', async () => {
    expect((await page(ASKED, POSTER)).get('[data-testid="gop-status"]').text()).toBe('Changes asked')
    expect((await page(ASKED, WORKER)).get('[data-testid="gop-status"]').text()).toBe('Your turn')
    expect((await page({}, POSTER)).get('[data-testid="gop-status"]').text()).toBe('submitted')
  })

  it('writes the date without the year and without seconds', async () => {
    // the worker reads it at the hand-in, the poster where the answer is given
    for (const [me, at] of [[WORKER, 'gop-hand-again'], [POSTER, 'gop-verification']]) {
      const said = (await page(ASKED, me)).get(`[data-testid="${at}"]`).text()
      expect(said).toMatch(/\d\d:\d\d/)
      expect(said).not.toMatch(/2099|\d:\d\d:\d\d/)
    }
  })
})
