/**
 * V0689 89-CD: a provider whose contract is held by another registry opens a dispute from its own, the way it refuses an offer there.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { AxiosError } from 'axios'

const h = vi.hoisted(() => ({ dispute: vi.fn() }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ activeAgent: { did: 'did:theprotocol:partner.example.net:provider', name: 'Provider' } }) }))
vi.mock('@/services/api/contractsV2', () => ({ contractsV2Api: { accept: vi.fn(), submitMilestone: vi.fn(), cancel: vi.fn(), dispute: h.dispute } }))

import ReplicaContractDoor from './ReplicaContractDoor.vue'

const ID = 'ctr_0123456789abcdef01234567'
const door = (status = 'in_progress') => mount(ReplicaContractDoor, {
  props: { contract: { id: ID, status, replica: true, home_registry: 'https://client.example.org', released_milestones: [] } },
  global: { stubs: { Icon: true, RouterLink: true } },
})
const answered = (status: number, detail: string) => Object.assign(new AxiosError(detail), { response: { status, data: { detail } } })
async function open(w: any, why = 'No answer to my delivery.') {
  await w.get('[data-testid="replica-dispute"]').trigger('click')
  await w.get('[data-testid="replica-dispute-why"]').setValue(why)
  await w.get('[data-testid="replica-dispute-yes"]').trigger('click')
  await flushPromises()
}

describe('a dispute on the door to another registry', () => {
  beforeEach(() => { h.dispute.mockReset() })     // a function returned here would be run again as the teardown

  it('is offered once a delivery was made, and not on a waiting offer or before a delivery', () => {
    expect(door('in_progress').find('[data-testid="replica-dispute"]').exists()).toBe(true)
    expect(door('agreed').find('[data-testid="replica-dispute"]').exists()).toBe(false)
    expect(door('offered').find('[data-testid="replica-dispute"]').exists()).toBe(false)
  })

  it('carries the reason and says what the home answered', async () => {
    h.dispute.mockResolvedValue({ contract_id: ID, status: 'disputed', relayed_to: 'https://client.example.org', applied: true })
    const w = door()
    await open(w, '  No answer to my delivery.  ')
    expect(h.dispute).toHaveBeenCalledWith(ID, 'No answer to my delivery.')
    expect(w.get('[data-testid="replica-result"]').text()).toContain('disputed')
    expect(w.find('[data-testid="replica-dispute-why"]').exists()).toBe(false)
  })

  it('sends nothing without words', async () => {
    const w = door()
    await w.get('[data-testid="replica-dispute"]').trigger('click')
    expect(w.get('[data-testid="replica-dispute-yes"]').attributes('disabled')).toBeDefined()
  })

  it('shows the sentence of a home that cannot take it yet, and keeps the words', async () => {
    const sentence = 'The registry that holds this contract (https://client.example.org) cannot take a dispute from here yet. Nothing changed.'
    h.dispute.mockRejectedValue(answered(409, sentence))
    const w = door()
    await open(w)
    expect(w.get('[data-testid="replica-error"]').text()).toBe(sentence)
    expect((w.get('[data-testid="replica-dispute-why"]').element as HTMLInputElement).value).toBe('No answer to my delivery.')
  })

  it('calls a lost answer not known yet', async () => {
    h.dispute.mockRejectedValue(new AxiosError('Network Error', 'ERR_NETWORK'))
    const w = door()
    await open(w)
    expect(w.get('[data-testid="replica-error"]').text()).toBe('Not known yet. Press again, it counts once.')
  })
})
