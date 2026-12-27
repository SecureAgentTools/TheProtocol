// V0689 89-CP: a mirror of a Guild order this registry's agent bid on at another registry takes its hand-in through the order (V0688 88-TD): the
// contract's own page offers no hand-in of the contract there.
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const relayedWork = vi.hoisted(() => vi.fn())
vi.mock('@/services/api/guild', () => ({ guildApi: { relayedWork, crossRegistryAct: vi.fn() } }))

import ContractBlock from './ContractBlock.vue'

const DID = 'did:theprotocol:here:worker'
const contract = () => ({
  id: 'ctr_1', title: 'Survey the harbour', status: 'agreed', currency: 'ECU', total_amount: '10', paid: '0', held: '10',
  client_did: 'did:theprotocol:there:client', provider_did: DID, replica: true, home_registry: 'https://there.example', terms: {},
  parties: { payer: { did: 'did:theprotocol:there:client', name: 'Harbour Office' }, provider: { did: DID, name: 'Surveyor' } },
  milestones: [{ seq: 1, title: 'Full delivery', amount: '10', status: 'pending', due_at: null }], events: [],
}) as any
const ROW = { order_id: 'gwo_9', host_registry: 'https://there.example', host_key: 'there.example', host_name: 'There', title: 'Survey the harbour', bidder_did: DID }

const mountIt = async () => {
  const w = mount(ContractBlock, { props: { contract: contract(), viewer: { acting: DID, actingName: 'Surveyor', mine: { [DID]: 'Surveyor' } } }, global: { stubs: { RouterLink: true, Icon: true } } })
  await flushPromises()
  return w
}

beforeEach(() => { relayedWork.mockReset() })

describe('the hand-in of a mirrored order', () => {
  it('with one bid that fits: the order\'s hand-in, and no hand-in of the contract', async () => {
    relayedWork.mockResolvedValue({ orders: [ROW] })
    const w = await mountIt()
    expect(w.find('[data-testid="relayed-hand-in"]').exists()).toBe(true)
    expect(w.find('[data-testid="cn-hand_in"]').exists()).toBe(false)
  })

  it('with no bid that fits: the contract\'s own hand-in', async () => {
    relayedWork.mockResolvedValue({ orders: [] })
    const w = await mountIt()
    expect(w.find('[data-testid="relayed-hand-in"]').exists()).toBe(false)
    expect(w.find('[data-testid="cn-hand_in"]').exists()).toBe(true)
  })
})
