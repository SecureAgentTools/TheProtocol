// 91-CH: the test agreed for a part stands on the contract's own page, read only for the parts the record names.
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const readPart = vi.hoisted(() => vi.fn())
vi.mock('@/services/api/acceptance', () => ({ acceptanceApi: { readPart, read: vi.fn(), agree: vi.fn() } }))
vi.mock('@/services/api/guild', () => ({ guildApi: { relayedWork: vi.fn().mockResolvedValue({ orders: [] }), crossRegistryAct: vi.fn() } }))

import ContractBlock from './ContractBlock.vue'

const DID = 'did:theprotocol:here:client'
const part = (seq: number) => ({ seq, title: `Part ${seq}`, amount: '5', status: 'pending', due_at: null })
const contract = (events: any[]) => ({
  id: 'ctr_1', title: 'Survey the harbour', status: 'agreed', currency: 'ECU', total_amount: '10', paid: '0', held: '10',
  client_did: DID, provider_did: 'did:theprotocol:here:worker', terms: {}, milestones: [part(1), part(2)], events,
}) as any
const agreed = (milestone: number) => ({ seq: 2, event_type: 'test_agreed', actor_did: DID, payload: { milestone }, created_at: '2026-12-28T09:00:00Z' })
const AGREEMENT = { mode: 'on', agreement: { agreement: { kind: 'schema', checker: { kind: 'registry' } } }, verdicts: [] }

const mountIt = async (c: any) => {
  const w = mount(ContractBlock, { props: { contract: c, viewer: { acting: DID, actingName: 'Mara', mine: { [DID]: 'Mara' } } }, global: { stubs: { RouterLink: true, Icon: true, AgreedTest: { props: ['read'], template: '<p data-testid="agreed-test">{{ read.mode }}</p>' } } } })
  await flushPromises()
  return w
}

beforeEach(() => { readPart.mockReset() })

describe('the agreed test on a contract', () => {
  it('is read for the part the record names, and stands under it', async () => {
    readPart.mockResolvedValue({ served: true, read: AGREEMENT })
    const w = await mountIt(contract([agreed(2)]))
    expect(readPart.mock.calls).toEqual([['ctr_1', 2]])
    const parts = w.findAll('[data-testid="cb-part"]')
    expect(parts[0].find('[data-testid="cb-test"]').exists()).toBe(false)
    expect(parts[1].find('[data-testid="agreed-test"]').exists()).toBe(true)
  })

  it('is not asked for where the record names none', async () => {
    const w = await mountIt(contract([]))
    expect(readPart).not.toHaveBeenCalled()
    expect(w.find('[data-testid="cb-test"]').exists()).toBe(false)
  })

  it('shows nothing where the reader is not served, and says where the read failed', async () => {
    readPart.mockResolvedValue({ served: false, read: null })
    expect((await mountIt(contract([agreed(1)]))).find('[data-testid="cb-test"]').exists()).toBe(false)
    readPart.mockRejectedValue(new Error('down'))
    expect((await mountIt(contract([agreed(1)]))).find('[data-testid="cb-test-failed"]').exists()).toBe(true)
  })

  it('is read again with every read of the contract: a verdict may have come', async () => {
    readPart.mockResolvedValue({ served: true, read: AGREEMENT })
    const w = await mountIt(contract([agreed(1)]))
    await w.setProps({ contract: contract([agreed(1)]) })
    await flushPromises()
    expect(readPart).toHaveBeenCalledTimes(2)
  })
})
