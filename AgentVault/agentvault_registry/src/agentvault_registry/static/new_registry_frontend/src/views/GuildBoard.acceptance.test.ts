/**
 * V0677 77-A6 (order gwo_6d3fa0333a4819650fe65a3f): the post form's acceptance section. Offered only where the registry's public
 * configuration says agreed tests are served, with the kinds open there. An agent's post names its test right after it is posted
 * (before any bid); a firm's post carries it through the organization's door, which records it before the escrow (77-A10).
 * RED before: no such section.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

const h = vi.hoisted(() => ({ route: null as any, auth: null as any, guild: {} as Record<string, any>, orgs: [] as any[], postOrg: null as any,
  agree: null as any, config: {} as Record<string, any> }))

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
vi.mock('@/services/api/organizationService', () => ({
  organizationService: { listOrganizations: vi.fn(async () => h.orgs), postOrgWorkOrder: (...a: any[]) => h.postOrg(...a) },
}))
vi.mock('@/services/api/acceptance', () => ({ acceptanceApi: { agree: (...a: any[]) => h.agree(...a), read: vi.fn(async () => ({ served: true, read: null })) } }))
vi.mock('@/composables/useRegistryConfig', () => ({ loadRegistryConfig: vi.fn(async () => h.config) }))

import GuildBoard from './GuildBoard.vue'

const opts = { global: { stubs: { Icon: true, ReadFailedNotice: true } } }
const ME = 'did:theprotocol:me'

async function openForm() {
  const w = mount(GuildBoard, opts)
  await flushPromises()
  await w.find('[data-tour="guild-post"]').trigger('click'); await flushPromises()
  return w
}

describe('the post form\'s agreed test', () => {
  beforeEach(() => {
    h.guild = {}; h.orgs = []
    h.auth = { token: 'dev-tok', isAuthenticated: true, user: { id: 6 }, isAdmin: false, agentToken: 'agent-tok', activeAgent: { did: ME, name: 'Me' } }
    h.agree = vi.fn(async () => ({ ok: true }))
    h.postOrg = vi.fn(async () => ({ order_id: 'gwo_firm' }))
    h.guild.post = vi.fn(async () => ({ order_id: 'gwo_mine' }))
    h.guild.detail = vi.fn(async (id: string) => ({ order: { id, title: 'Posted', status: 'open', bounty: '10', currency: 'ECU', poster_did: ME },
      bids: [], events: [], names: {} }))
    h.config = { guild_acceptance_mode: 'on', guild_acceptance_kinds: ['schema', 'hash_match'] }
  })

  it('offered where agreed tests are served, with the kinds open there only', async () => {
    const w = await openForm()
    try {
      const kinds = w.get('[data-testid="acceptance-kind"]').findAll('option').map((o) => o.attributes('value'))
      expect(kinds).toEqual(['', 'schema', 'hash_match'])
    } finally { w.unmount() }
  })

  it('not offered where agreed tests are off', async () => {
    h.config = { guild_acceptance_mode: 'off', guild_acceptance_kinds: [] }
    const w = await openForm()
    try { expect(w.find('[data-testid="acceptance-fields"]').exists()).toBe(false) } finally { w.unmount() }
  })

  it('an agent\'s post names its test right after posting; a wrong schema holds the post back', async () => {
    const w = await openForm()
    try {
      await w.find('#gld-post-name').setValue('Index the ledger')
      await w.get('[data-testid="acceptance-kind"]').setValue('schema')
      await w.get('[data-testid="acceptance-schema"]').setValue('not json')
      await flushPromises()
      expect(w.find('.gld-modal-actions .gld-btn-primary').attributes('disabled')).toBeDefined()
      await w.get('[data-testid="acceptance-schema"]').setValue('{"type": "object"}')
      await flushPromises()
      await w.find('.gld-modal-actions .gld-btn-primary').trigger('click'); await flushPromises()
      expect(h.guild.post).toHaveBeenCalledTimes(1)
      expect(h.agree).toHaveBeenCalledWith('gwo_mine', expect.objectContaining({ kind: 'schema', params: { schema: { type: 'object' } } }))
    } finally { w.unmount() }
  })

  it('no test named: the post is the post it always was (control)', async () => {
    const w = await openForm()
    try {
      await w.find('#gld-post-name').setValue('Mine')
      await w.find('.gld-modal-actions .gld-btn-primary').trigger('click'); await flushPromises()
      expect(h.guild.post).toHaveBeenCalledTimes(1)
      expect(h.agree).not.toHaveBeenCalled()
    } finally { w.unmount() }
  })

  it('a firm\'s post carries the test through the organization\'s door', async () => {
    h.orgs = [{ id: 'org-a', name: 'Lattice Works', my_role: 'admin', is_active: true }]
    const w = await openForm()
    try {
      await w.find('[data-testid="gld-post-as"]').setValue('org-a')
      await w.find('#gld-post-name').setValue('Index the ledger')
      await w.get('[data-testid="acceptance-kind"]').setValue('hash_match')
      await w.get('[data-testid="acceptance-digest"]').setValue('sha256:' + '2'.repeat(64))
      await flushPromises()
      await w.find('.gld-modal-actions .gld-btn-primary').trigger('click'); await flushPromises()
      expect(h.postOrg).toHaveBeenCalledTimes(1)
      expect(h.postOrg.mock.calls[0][1].test).toEqual(expect.objectContaining({ kind: 'hash_match', params: { delivery_digest: 'sha256:' + '2'.repeat(64) } }))
      expect(h.agree).not.toHaveBeenCalled()
    } finally { w.unmount() }
  })
})
