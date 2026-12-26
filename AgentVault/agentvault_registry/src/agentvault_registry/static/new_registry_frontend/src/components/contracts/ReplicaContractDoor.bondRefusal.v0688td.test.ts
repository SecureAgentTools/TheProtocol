import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

/**
 * V0688 88-TD part 4: the provider's door on a contract held by another network, refused for want of a reputation bond.
 * The registry's sentence stood in the door's red text, and beside it the client's global handler said "Access Denied: you do
 * not have permission" (every 403). Now the accept names 403 as an answer, and under the sentence one line leads to the page of
 * the agent that must be bonded, where the bond is placed.
 */
const DID = 'did:theprotocol:partner.example.net:23d12938-facf-4ff2-bde1-df1d2dff0e20'
const SENTENCE = `${DID} holds no reputation bond. Providing services here (contract_accept) requires a bond of 250 PTN held in escrow by this registry (Partner Net). Deposit it from the agent's own balance (POST /api/v1/agents/reputation-bond/deposit) or fund it from your wallet agent (POST /api/v1/developers/me/agents/${DID}/reputation-bond).`
const h = vi.hoisted(() => ({ accept: vi.fn() }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ activeAgent: { did: 'did:theprotocol:partner.example.net:23d12938-facf-4ff2-bde1-df1d2dff0e20', name: 'Provider' } }) }))
vi.mock('@/services/api/contractsV2', () => ({ contractsV2Api: { accept: h.accept, submitMilestone: vi.fn(), cancel: vi.fn() } }))

import ReplicaContractDoor from './ReplicaContractDoor.vue'

const RouterLink = { props: ['to'], template: '<a data-stub="router-link" :href="to"><slot /></a>' }
const door = () => mount(ReplicaContractDoor, {
  props: { contract: { id: 'ctr_0123456789abcdef01234567', status: 'offered', replica: true, home_registry: 'https://client.example.org', released_milestones: [] } },
  global: { stubs: { Icon: true, RouterLink } },
})
const refused = (status: number, detail: string) => Object.assign(new Error('x'), { response: { status, data: { detail } } })

describe('an accept refused for want of a bond', () => {
  beforeEach(() => { h.accept.mockReset() })

  it('says 403 is an answer in the call itself', async () => {
    h.accept.mockResolvedValue({})
    const w = door()
    await w.get('[data-testid="replica-accept"]').trigger('click')
    await flushPromises()
    expect(h.accept).toHaveBeenCalledWith('ctr_0123456789abcdef01234567', { expectedStatuses: [403] })
  })

  it('shows the registry\'s sentence and one line to the page of the agent that holds no bond', async () => {
    h.accept.mockRejectedValue(refused(403, SENTENCE))
    const w = door()
    await w.get('[data-testid="replica-accept"]').trigger('click')
    await flushPromises()
    expect(w.get('[data-testid="replica-error"]').text()).toBe(SENTENCE)
    const line = w.get('[data-testid="replica-bond-line"]')
    const link = line.get('a')
    expect(link.attributes('href')).toBe(`/agent/${encodeURIComponent(DID)}?bond=1`)
    expect(line.text()).toContain('Place the bond for this agent')
  })

  it('draws no such line for any other refusal, and none when the accept goes through', async () => {
    h.accept.mockRejectedValue(refused(403, 'Only the provider can accept this contract'))
    const w = door()
    await w.get('[data-testid="replica-accept"]').trigger('click')
    await flushPromises()
    expect(w.get('[data-testid="replica-error"]').text()).toBe('Only the provider can accept this contract')
    expect(w.find('[data-testid="replica-bond-line"]').exists()).toBe(false)
    h.accept.mockResolvedValue({})
    const ok = door()
    await ok.get('[data-testid="replica-accept"]').trigger('click')
    await flushPromises()
    expect(ok.find('[data-testid="replica-bond-line"]').exists()).toBe(false)
  })
})
