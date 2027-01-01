/**
 * V0692 92-FN: the phone's sheet asks who posts, as the desk's page does. An organization posts through its own door, with the person's own
 * sign-in and under the sheet's key; the own limit is said before the press; and the skills the words name are offered.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { ref } from 'vue'

const h = vi.hoisted(() => ({ orgs: [] as any[], skills: [] as string[], agentPost: vi.fn(), orgPost: vi.fn() }))
vi.mock('@/services/api/guild', () => ({ guildApi: { post: (...a: any[]) => h.agentPost(...a), skills: vi.fn(async () => h.skills) } }))
vi.mock('@/services/api/client', () => ({ apiClient: { post: (...a: any[]) => h.orgPost(...a), get: vi.fn(async () => ({ data: {} })) } }))
vi.mock('@/services/api/organizationService', () => ({ organizationService: { listOrganizations: vi.fn(async () => h.orgs) } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ user: { id: 6 }, activeAgent: { did: 'did:theprotocol:here:me', name: 'Mine' } }) }))
vi.mock('@/composables/usePocketLock', () => ({ usePocketLock: () => ({ enabled: ref(false), verify: vi.fn(async () => true) }) }))
vi.mock('@/composables/useRegistryConfig', async (orig) => ({ ...(await orig() as object), loadRegistryConfig: vi.fn(async () => ({})) }))
vi.mock('@/components/common/ActingContextNotice.vue', () => ({ default: { name: 'ActingContextNotice', render: () => null } }))

import PocketPostSheet from './PocketPostSheet.vue'

const ensure = vi.fn(async () => true)
async function sheet() {
  const w = mount(PocketPostSheet, { props: { prefill: {}, did: 'did:theprotocol:here:me', ensureAgent: ensure, noAgentReason: null, unit: 'ECU' },
    global: { stubs: { Icon: true } } })
  await flushPromises()
  const get = (id: string) => w.get(`[data-testid="${id}"]`)
  const has = (id: string) => w.find(`[data-testid="${id}"]`).exists()
  const send = async () => { await w.get('form').trigger('submit'); await flushPromises() }
  return { w, get, has, send }
}

beforeEach(() => {
  window.localStorage.clear()
  h.orgs = [
    { id: 'org-a', name: 'Lattice Works', my_role: 'admin', is_active: true, settings: { procurement_limit_default: '40' } },
    { id: 'org-m', name: 'Member Only', my_role: 'member', is_active: true },
  ]
  h.skills = ['translation']
  h.agentPost = vi.fn(async () => ({ order_id: 'gwo_1' }))
  h.orgPost = vi.fn(async () => ({ data: { order_id: 'gwo_2' } }))
  ensure.mockClear()
})

describe('"Posted by" on the phone', () => {
  it('the acting agent posts unless an organization is chosen, and only organizations it may post for are offered', async () => {
    const { w, get, has, send } = await sheet()
    expect(w.findAll('[data-testid="pe-post-as"] option').map((o) => o.text())).toEqual(['Mine', 'Lattice Works'])
    expect(has('pe-post-cap')).toBe(false)
    await get('pe-post-title').setValue('Translation of the manual')
    await get('pe-post-bounty').setValue('5')
    await get('so-translation').trigger('click')
    await send()
    expect(ensure).toHaveBeenCalledTimes(1)
    expect(h.orgPost).not.toHaveBeenCalled()
    expect(h.agentPost.mock.calls[0][0]).toMatchObject({ title: 'Translation of the manual', required_skills: ['translation'] })
  })

  it('an organization posts through its own door, under a key, without the agent\'s token, and its limit is said first', async () => {
    const { w, get, send } = await sheet()
    await get('pe-post-as').setValue('org-a')
    expect(get('pe-post-cap').text()).toContain('Your procurement limit is 40')
    expect(w.text()).toContain('escrowed from the organization\'s treasury')
    await get('pe-post-title').setValue('Index the ledger')
    await get('pe-post-bounty').setValue('5')
    await send()
    expect(ensure).not.toHaveBeenCalled()
    expect(h.agentPost).not.toHaveBeenCalled()
    const [url, body, opts] = h.orgPost.mock.calls[0]
    expect([url, body.title]).toEqual(['/organizations/org-a/work-orders', 'Index the ledger'])
    expect(String(opts.headers['Idempotency-Key']).length).toBeGreaterThan(8)
    expect(get('pe-post-result').text()).toContain('Posted')
  })

  it('without an organization to post for, nothing is asked', async () => {
    h.orgs = []
    const { has } = await sheet()
    expect(has('pe-post-as')).toBe(false)
  })
})
