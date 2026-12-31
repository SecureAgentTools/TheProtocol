/**
 * V0689 89-NT: the form that sends from an organization's treasury to one of its agents uses one key per filled form. After a lost answer the
 * same press comes again under the same key and counts once; a changed form, or a form the server refused, gets a new key.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h as render, reactive, ref } from 'vue'
import { flushPromises, shallowMount } from '@vue/test-utils'
import { AxiosError } from 'axios'

const h = vi.hoisted(() => ({ fund: vi.fn(), svc: {} as Record<string, any> }))
const ORG = { id: 'o1', name: 'Halden Analytics', slug: 'halden', description: '', website: '' }
const AGENT = 'did:theprotocol:here:worker'
vi.mock('@/stores/organizations', () => ({
  useOrganizationStore: () => reactive({
    currentOrganization: ORG, organizations: [ORG], teams: [], members: [], isLoading: false, isLoadingTeams: false,
    isLoadingMembers: false, currentUserRole: 'owner', currentUserId: 7, canManageOrganization: true, canManageTeams: true,
    canInviteMembers: true, listRead: true, listFailed: false,
    fetchOrganizations: async () => {}, selectOrganization: async () => {}, fetchMembers: async () => {},
  }),
}))
vi.mock('@/services/api/client', () => ({ apiClient: { get: async () => ({ data: { agents: [{ did: AGENT, name: 'Worker' }] } }), post: vi.fn() } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ user: { id: 7 }, token: 'dev.jwt', isAuthenticated: true }) }))
vi.mock('@/stores/agents', () => ({ useAgentStore: () => ({ agents: [{ did: AGENT }], fetchMyAgents: async () => {} }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn(), showError: vi.fn(), showWarning: vi.fn(), showInfo: vi.fn() }) }))
vi.mock('@/services/api/organizationService', () => ({
  organizationService: new Proxy({}, {
    get: (_t, k: string) => (k === 'fundOrgAgent' ? h.fund
      : k === 'getOrgTreasuryAccount' ? async () => ({ treasury_agent_did: 'did:theprotocol:here:treasury', source: 'org', balance: '100', exists: true })
        : (h.svc[k] ??= vi.fn(async () => ({ items: [], agents: [], events: [], proposals: [] })))),
  }),
}))
vi.mock('@/services/api/exchangeService', () => ({
  exchangeService: new Proxy({}, { get: (_t, k: string) => (k === 'orgTreasury' ? async () => ({ listing_count: 0, listings: [], currency: 'ECU' }) : vi.fn(async () => null)) }),
}))
vi.mock('@/services/api/forge', () => ({ getForgeStatus: async () => ({ enabled: false }) }))
vi.mock('@/composables/useRegistryConfig', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useRegistryConfig: () => ({ config: ref({}) }),
}))
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: vi.fn(async () => {}) }),
  RouterLink: defineComponent({ name: 'RouterLink', setup: (_p, { slots }) => () => render('a', slots.default?.()) }),
}))

import OrganizationDashboard from './OrganizationDashboard.vue'

const lost = () => new AxiosError('Network Error', 'ERR_NETWORK')
const refused = (status: number, detail: string) => Object.assign(new AxiosError(detail), { response: { status, data: { detail } } })

async function fundForm() {
  const w = shallowMount(OrganizationDashboard, { global: { stubs: { ReadFailedNotice: false, Icon: true } } })
  await flushPromises()
  await w.find('[data-tour="org-tab-treasury"]').trigger('click')
  await flushPromises()
  const row = w.find('.oa-fund-row')
  expect(row.exists(), 'the fund form').toBe(true)
  return w
}
async function fill(w: any, amount: string) {
  const select = w.find('.oa-fund-row select')
  // the option list comes from the organization's agents; a value the list does not hold cannot be chosen
  expect(select.findAll('option').map((o: any) => o.attributes('value'))).toContain(AGENT)
  await select.setValue(AGENT)
  await w.find('.oa-fund-row input[type="number"]').setValue(amount)
}
const press = async (w: any) => { await w.find('.oa-fund-row button').trigger('click'); await flushPromises() }
const keys = () => h.fund.mock.calls.map((c: any[]) => c[3])

describe('one key per filled form: sending from the treasury', () => {
  beforeEach(() => { h.fund.mockReset() })

  it('after a lost answer the same press comes again under the same key, and the page says it is not known', async () => {
    h.fund.mockRejectedValueOnce(lost()).mockResolvedValue({ ok: true })
    const w = await fundForm()
    await fill(w, '2.5')
    await press(w)
    expect(w.find('.oa-msg').text()).toContain('Not known yet. Do not send it again another way.')
    await press(w)
    expect(h.fund.mock.calls.map((c: any[]) => c.slice(0, 3))).toEqual([['o1', AGENT, '2.5'], ['o1', AGENT, '2.5']])
    expect(keys()[1]).toBe(keys()[0])
    // answered: the same amount sent again is a new transfer
    await fill(w, '2.5')
    await press(w)
    expect(keys()[2]).not.toBe(keys()[1])
  })

  it('a changed form, and a form the server refused, get a new key', async () => {
    h.fund.mockRejectedValueOnce(lost()).mockRejectedValueOnce(refused(400, 'Insufficient balance')).mockRejectedValue(lost())
    const w = await fundForm()
    await fill(w, '2')
    await press(w)
    await fill(w, '3')
    await press(w)
    expect(keys()[1]).not.toBe(keys()[0])
    expect(w.find('.oa-msg').text()).toBe('Insufficient balance')
    await press(w)
    expect(keys()[2]).not.toBe(keys()[1])
  })
})

describe('the books after a send from the treasury', () => {
  beforeEach(() => { h.fund.mockReset() })

  it('are told after a send and after a lost answer, not after a refusal', async () => {
    h.fund.mockRejectedValueOnce(refused(400, 'Insufficient balance')).mockRejectedValueOnce(lost()).mockResolvedValue({ ok: true })
    const BOOKS = defineComponent({ name: 'OrgBooks', props: ['orgId', 'moved'], template: '<i />' })
    const w = shallowMount(OrganizationDashboard, { global: { stubs: { ReadFailedNotice: false, Icon: true, OrgBooks: BOOKS } } })
    await flushPromises()
    await w.find('[data-tour="org-tab-treasury"]').trigger('click')
    await flushPromises()
    const moved = () => w.findComponent(BOOKS).props('moved') as number
    const at = moved()
    await fill(w, '7.25')   // no other test's amount: a kept key would make the refusal "not known"
    await press(w)
    expect(w.find('.oa-msg').text()).toBe('Insufficient balance')
    expect(moved(), 'refused: nothing moved').toBe(at)
    await press(w)
    expect(moved(), 'lost answer: it may have moved').toBe(at + 1)
    await press(w)
    expect(moved()).toBe(at + 2)
  })
})
