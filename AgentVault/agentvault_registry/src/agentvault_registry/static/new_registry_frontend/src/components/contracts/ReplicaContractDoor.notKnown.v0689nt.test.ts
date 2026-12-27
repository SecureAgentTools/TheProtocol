/**
 * V0689 89-NT: a lost answer between two networks says "Not known yet. Press again, it counts once"; an act that the other registry only
 * recorded is not told as done; and a delivery has room for words beside its link.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { AxiosError } from 'axios'

const h = vi.hoisted(() => ({ submit: vi.fn(), accept: vi.fn() }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ activeAgent: { did: 'did:theprotocol:partner.example.net:provider', name: 'Provider' } }) }))
vi.mock('@/services/api/contractsV2', () => ({ contractsV2Api: { accept: h.accept, submitMilestone: h.submit, cancel: vi.fn() } }))

import ReplicaContractDoor from './ReplicaContractDoor.vue'

const door = (status = 'agreed') => mount(ReplicaContractDoor, {
  props: { contract: { id: 'ctr_0123456789abcdef01234567', status, replica: true, home_registry: 'https://client.example.org', released_milestones: [] } },
  global: { stubs: { Icon: true, RouterLink: true } },
})
const answered = (status: number, detail: string) => Object.assign(new AxiosError(detail), { response: { status, data: { detail } } })
async function deliver(w: any, words?: string) {
  await w.get('[data-testid="replica-pr-url"]').setValue('https://example.test/work/1')
  if (words !== undefined) await w.get('[data-testid="replica-words"]').setValue(words)
  await w.get('[data-testid="replica-submit"]').trigger('click')
  await flushPromises()
}

describe('a lost answer on the door to another registry', () => {
  beforeEach(() => { h.submit.mockReset(); h.accept.mockReset() })

  it.each([
    ['no answer at all', new AxiosError('Network Error', 'ERR_NETWORK')],
    ['the registry could not say', answered(502, 'Not known yet (outcome not known): the other registry did not answer.')],
  ])('%s: not known yet, and the same press stays', async (_name, error) => {
    h.submit.mockRejectedValue(error)
    const w = door()
    await deliver(w)
    expect(w.get('[data-testid="replica-error"]').text()).toBe('Not known yet. Press again, it counts once.')
    expect(w.find('[data-testid="replica-submit"]').exists()).toBe(true)
  })

  it('a refusal is shown as the registry says it', async () => {
    h.submit.mockRejectedValue(answered(409, 'Contract is completed'))
    const w = door()
    await deliver(w)
    expect(w.get('[data-testid="replica-error"]').text()).toBe('Contract is completed')
  })

  it('an act the other registry only recorded is not told as done', async () => {
    h.submit.mockResolvedValue({ applied: false, reason: 'shadow_mode' })
    const w = door()
    await deliver(w)
    expect(w.get('[data-testid="replica-not-carried"]').text()).toContain('was not carried out')
    expect(w.find('[data-testid="replica-result"]').exists()).toBe(false)
    expect(w.find('[data-testid="replica-handed-in"]').exists()).toBe(false)
    expect((w.get('[data-testid="replica-pr-url"]').element as HTMLInputElement).value).toBe('https://example.test/work/1')
  })

  it('sends the words beside the link, and only the link without them', async () => {
    h.submit.mockResolvedValue({ status: 'submitted' })
    await deliver(door(), '  The survey, with the three open points.  ')
    expect(h.submit).toHaveBeenLastCalledWith('ctr_0123456789abcdef01234567', 1, { pr_url: 'https://example.test/work/1', text: 'The survey, with the three open points.' })
    await deliver(door())
    expect(h.submit).toHaveBeenLastCalledWith('ctr_0123456789abcdef01234567', 1, { pr_url: 'https://example.test/work/1' })
  })
})
