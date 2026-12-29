// 90-HA: a contract part's earlier deliveries on its page, and the second hand-in through a replica's door.
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ submit: vi.fn(), release: vi.fn(), relay: vi.fn() }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ activeAgent: { did: 'did:theprotocol:partner.example.net:provider', name: 'Provider' } }) }))
vi.mock('@/services/api/contractsV2', () => ({ contractsV2Api: { accept: vi.fn(), submitMilestone: h.submit, releaseMilestone: h.release, cancel: vi.fn() } }))

vi.mock('@/services/api/guild', async (orig) => ({ ...(await orig() as any), guildApi: { crossRegistryAct: h.relay } }))

import ContractBlock from './ContractBlock.vue'
import RelayedHandIn from '../guild/RelayedHandIn.vue'
import ReplicaContractDoor from './ReplicaContractDoor.vue'

const ID = 'ctr_0123456789abcdef01234567'
const AHEAD = '2099-01-02T18:00:00Z'

describe('the contract page', () => {
  const block = (more: Record<string, any>) => mount(ContractBlock, {
    props: { contract: { id: ID, title: 'Survey', status: 'in_progress', currency: 'ECU', total_amount: '10', client_did: 'did:a:payer', provider_did: 'did:a:worker',
      milestones: [{ seq: 1, title: 'Part 1', amount: '10', status: 'submitted', due_at: AHEAD, submitted_at: '2026-12-28T09:00:00Z', deliverable: { uri: 'https://example.test/2' }, ...more }],
      parties: { payer: { did: 'did:a:payer', name: 'Mara' }, provider: { did: 'did:a:worker', name: 'Harbor' } }, events: [] },
      viewer: { acting: 'did:a:payer', actingName: 'Mara', mine: { 'did:a:payer': 'Mara' } } } as any,
    global: { stubs: { Icon: true, RouterLink: true } },
  })

  it('lists what an earlier delivery held, under the one that stands', () => {
    const w = block({ delivery: 2, earlier_deliveries: [{ number: 1, deliverable: { pr_url: 'https://example.test/1' } }] })
    const earlier = w.get('[data-testid="cb-earlier"]')
    expect(earlier.get('summary').text()).toBe('Earlier deliveries: 1')
    expect(earlier.text()).toContain('Delivery 1')
    expect(earlier.get('a').attributes('href')).toBe('https://example.test/1')
    expect(w.get('[data-testid="cb-delivery"] a').attributes('href')).toBe('https://example.test/2')
  })

  it('has no such list for a part delivered once', () => {
    expect(block({ delivery: 1 }).find('[data-testid="cb-earlier"]').exists()).toBe(false)
  })
})

describe("a replica's door", () => {
  beforeEach(() => { h.submit.mockReset().mockResolvedValue({ status: 'submitted' }) })
  const door = (parts: any[]) => mount(ReplicaContractDoor, {
    props: { contract: { id: ID, status: 'in_progress', replica: true, home_registry: 'https://client.example.org', released_milestones: [1], parts } },
    global: { stubs: { Icon: true, RouterLink: true } },
  })

  it('offers the delivered milestone a failed test leaves open, and sends it for that one', async () => {
    const w = door([{ seq: 1, status: 'released' }, { seq: 2, status: 'submitted', delivery: 1, again_until: AHEAD }])
    expect(w.get('[data-testid="replica-again"]').text()).toContain('The test failed on milestone 2.')
    await w.get('[data-testid="replica-pr-url"]').setValue('https://example.test/work/2b')
    await w.get('[data-testid="replica-submit"]').trigger('click')
    await flushPromises()
    expect(h.submit).toHaveBeenCalledWith(ID, 2, { pr_url: 'https://example.test/work/2b' }, 2)      // the next number: an unchanged one is refused
    expect(w.find('[data-testid="replica-again"]').exists(), 'still asking after the second hand-in went out').toBe(false)
  })

  it('asks for nothing again once the time is over', () => {
    expect(door([{ seq: 2, status: 'submitted', delivery: 1, again_until: '2020-01-01T00:00:00Z' }]).find('[data-testid="replica-again"]').exists()).toBe(false)
  })
})

describe('the buttons of a contract after a 409 (90-HA)', () => {
  const newer = () => Object.assign(new Error('409'), { response: { status: 409, data: { detail: 'A newer delivery came at 10:00 UTC. Look at it first. It is delivery 2.' } } })
  const contract = (delivery: number) => ({ id: ID, title: 'Survey', status: 'in_progress', currency: 'ECU', total_amount: '10', client_did: 'did:a:payer', provider_did: 'did:a:worker',
    milestones: [{ seq: 1, title: 'Part 1', amount: '10', status: 'submitted', due_at: AHEAD, submitted_at: '2026-12-28T09:00:00Z', delivery }],
    parties: { payer: { did: 'did:a:payer', name: 'Mara' }, provider: { did: 'did:a:worker', name: 'Harbor' } }, events: [] })
  const block = () => mount(ContractBlock, { props: { contract: contract(1), viewer: { acting: 'did:a:payer', actingName: 'Mara', mine: { 'did:a:payer': 'Mara' } } } as any,
    global: { stubs: { Icon: true, RouterLink: true } } })

  it('closes the question so that nothing is paid unseen, keeps the sentence and asks for the contract anew', async () => {
    h.release.mockReset().mockRejectedValue(newer())
    const w = block()
    await w.get('[data-testid="cn-release"]').trigger('click')
    await w.get('[data-testid="cn-confirm"]').trigger('submit')
    await flushPromises()
    expect(h.release).toHaveBeenCalledTimes(1)
    expect(w.find('[data-testid="cn-ask"]').exists()).toBe(false)
    expect(w.get('[data-testid="cn-problem"]').text()).toContain('A newer delivery came at 10:00 UTC.')
    expect(w.emitted('changed')).toBeTruthy()
  })

  it('keeps a hand-in open with what was typed, and sends it under the number the newest read offers', async () => {
    h.submit.mockReset().mockRejectedValueOnce(newer()).mockResolvedValue({ status: 'submitted' })
    const open = (delivery: number) => ({ ...contract(delivery), milestones: [{ ...contract(delivery).milestones[0], again_until: AHEAD }] })
    const w = mount(ContractBlock, { props: { contract: open(1), viewer: { acting: 'did:a:worker', actingName: 'Harbor', mine: { 'did:a:worker': 'Harbor' } } } as any,
      global: { stubs: { Icon: true, RouterLink: true } } })
    await w.get('[data-testid="cn-hand_in"]').trigger('click')
    await w.get('[data-testid="cn-work-text"]').setValue('the fixed one')
    await w.get('[data-testid="cn-ask"]').trigger('submit')
    await flushPromises()
    expect(h.submit.mock.calls[0][3]).toBe(2)
    await w.setProps({ contract: open(2) as any })                     // the page read the contract again
    expect((w.get('[data-testid="cn-work-text"]').element as HTMLTextAreaElement).value).toBe('the fixed one')
    await w.get('[data-testid="cn-ask"]').trigger('submit')
    await flushPromises()
    expect(h.submit.mock.calls[1][3]).toBe(3)
  })
})

describe('a hand-in through this registry for an order held elsewhere (90-HA)', () => {
  const row = { order_id: 'gwo_far', host_registry: 'https://there.example.org', host_key: 'there.example.org', host_name: 'There', bidder_did: 'did:a:worker' }
  const send = async (answer: Record<string, any>) => {
    h.relay.mockReset().mockResolvedValue(answer)
    const w = mount(RelayedHandIn, { props: { row: row as any, actingDid: 'did:a:worker' } })
    await w.get('[data-testid="relayed-hand-text"]').setValue('the report')
    await w.get('[data-testid="relayed-hand-submit"]').trigger('click')
    await flushPromises()
    return w
  }

  it('says what the registry said of a repeat, not that it was handed in, and keeps the text', async () => {
    const w = await send({ ok: true, repeat: true, note: 'This delivery was already taken; nothing changed.' })
    expect(w.find('[data-testid="relayed-hand-done"]').exists()).toBe(false)
    expect(w.get('[data-testid="relayed-hand-note"]').text()).toBe('This delivery was already taken; nothing changed.')
    expect((w.get('[data-testid="relayed-hand-text"]').element as HTMLTextAreaElement).value).toBe('the report')
  })

  it('says it was handed in when the delivery was taken', async () => {
    const w = await send({ ok: true, status: 'submitted' })
    expect(w.find('[data-testid="relayed-hand-done"]').exists()).toBe(true)
    expect(w.find('[data-testid="relayed-hand-note"]').exists()).toBe(false)
  })
})
