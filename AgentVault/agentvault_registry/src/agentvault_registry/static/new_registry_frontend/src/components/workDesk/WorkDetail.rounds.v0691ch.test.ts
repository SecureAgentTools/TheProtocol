// 91-CH: the desk's pane shows the one who does the work what is asked on a part, with no buttons; the client gets the acts instead.
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const CLIENT = 'did:theprotocol:eu.test:halden'
const PROVIDER = 'did:theprotocol:eu.test:clerk'
const h = vi.hoisted(() => ({ acting: null as any, contract: null as any }))
vi.mock('@/services/api/guild', async (orig) => ({ ...(await orig() as any), guildApi: { relayedWork: vi.fn().mockResolvedValue({ orders: [] }) } }))
vi.mock('@/services/api/contractsV2', async (orig) => ({ ...(await orig() as any), contractsV2Api: { get: vi.fn(async () => h.contract) } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ isAuthenticated: true, user: { id: 7 }, activeAgent: h.acting }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn() }) }))

import WorkDetail from './WorkDetail.vue'

const part = { seq: 1, title: 'Depth report', amount: '25', status: 'submitted', again_by: 'payer', again_until: '2099-01-02T18:00:00Z',
  changes: [{ part: 1, round: 1, words: 'Berth 4 is missing.', until: '2099-01-02T18:00:00Z', answer: null }] }
const item = (my_role: string) => ({ key: 'ctr_1', kind: 'contract', order_id: null, contract_id: 'ctr_1', replica: false, origin: null, title: 'Survey', amount: '25',
  currency: 'ECU', state: { status: 'in_progress', phase: 'in_work' }, deadline: null, created_at: null,
  parties: { payer: { did: CLIENT, name: 'Halden' }, provider: { did: PROVIDER, name: 'Clerk' } }, my_role, my_parties: [], test: null, relation: null,
  dispute: null, hold: { state: 'none' } })
async function pane(my_role: string) {
  const w = mount(WorkDetail, { props: { item: item(my_role) as any }, global: { stubs: { Icon: true, RouterLink: { props: ['to'], template: '<a><slot /></a>' } } } })
  await flushPromises()
  return w
}

beforeEach(() => {
  h.contract = { id: 'ctr_1', title: 'Survey', status: 'in_progress', currency: 'ECU', total_amount: '25', paid: '0', held: '25', client_did: CLIENT,
    provider_did: PROVIDER, terms: {}, milestones: [part], events: [] }
})

describe("a running round in the desk's pane", () => {
  it('tells the one who does the work what is asked and until when, with no button', async () => {
    h.acting = { did: PROVIDER, name: 'Clerk' }
    const w = await pane('provider')
    const said = w.get('[data-testid="wdp-asked-1"]')
    expect(said.text()).toContain('asks for changes on Depth report')
    expect(said.text()).toContain('Berth 4 is missing.')
    expect(said.findAll('button')).toHaveLength(0)
    expect(w.find('[data-testid="part-round"]').exists()).toBe(false)
  })

  it('gives the client the acts and not that line', async () => {
    h.acting = { did: CLIENT, name: 'Halden' }
    const w = await pane('payer')
    expect(w.find('[data-testid="part-round"]').exists()).toBe(true)
    expect(w.find('[data-testid="wdp-asked-1"]').exists()).toBe(false)
  })
})
