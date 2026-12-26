/**
 * V0688 88-TD part 5 (the walk's F15): after the provider's delivery is relayed, the door kept offering "Deliver milestone 1" until the
 * mirror refreshed, though its own text said so. The delivered milestone now reads as handed in, and the next one is offered when the home pays this one.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ submit: vi.fn() }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ activeAgent: { did: 'did:theprotocol:partner.example.net:provider', name: 'Provider' } }) }))
vi.mock('@/services/api/contractsV2', () => ({ contractsV2Api: { accept: vi.fn(), submitMilestone: h.submit, cancel: vi.fn() } }))

import ReplicaContractDoor from './ReplicaContractDoor.vue'

const door = (released: number[] = []) => mount(ReplicaContractDoor, {
  props: { contract: { id: 'ctr_0123456789abcdef01234567', status: 'agreed', replica: true, home_registry: 'https://client.example.org', released_milestones: released } },
  global: { stubs: { Icon: true, RouterLink: true } },
})

describe('the door after a delivery was relayed', () => {
  beforeEach(() => { h.submit.mockReset().mockResolvedValue({ status: 'submitted' }) })

  it('says the milestone is handed in, and no longer offers to deliver it again', async () => {
    const w = door()
    await w.get('[data-testid="replica-pr-url"]').setValue('https://example.test/work/1')
    await w.get('[data-testid="replica-submit"]').trigger('click')
    await flushPromises()
    expect(h.submit).toHaveBeenCalledTimes(1)
    expect(w.find('[data-testid="replica-submit"]').exists(), 'the old action stayed on the door').toBe(false)
    expect(w.get('[data-testid="replica-handed-in"]').text()).toContain('1')
  })

  it('offers the next milestone once the home has paid the one that was handed in', async () => {
    const w = door()
    await w.get('[data-testid="replica-pr-url"]').setValue('https://example.test/work/1')
    await w.get('[data-testid="replica-submit"]').trigger('click')
    await flushPromises()
    await w.setProps({ contract: { id: 'ctr_0123456789abcdef01234567', status: 'in_progress', replica: true, home_registry: 'https://client.example.org', released_milestones: [1] } })
    expect(w.find('[data-testid="replica-handed-in"]').exists()).toBe(false)
    expect(w.get('[data-testid="replica-submit"]').text()).toContain('milestone 2')
  })

  it('lets the provider deliver the milestone again when the client rejected it, and says it is handed in once that is sent', async () => {
    const w = door()
    await w.get('[data-testid="replica-pr-url"]').setValue('https://example.test/work/1')
    await w.get('[data-testid="replica-submit"]').trigger('click')
    await flushPromises()
    await w.get('[data-testid="replica-deliver-again"]').trigger('click')
    expect(w.get('[data-testid="replica-submit"]').text()).toContain('milestone 1')
    await w.get('[data-testid="replica-pr-url"]').setValue('https://example.test/work/1b')
    await w.get('[data-testid="replica-submit"]').trigger('click')
    await flushPromises()
    expect(h.submit).toHaveBeenLastCalledWith('ctr_0123456789abcdef01234567', 1, { pr_url: 'https://example.test/work/1b' })
    expect(w.find('[data-testid="replica-handed-in"]').exists()).toBe(true)
  })

  it('keeps the Deliver button when the delivery was refused', async () => {
    h.submit.mockRejectedValue(Object.assign(new Error('x'), { response: { status: 409, data: { detail: 'next submittable is 2' } } }))
    const w = door()
    await w.get('[data-testid="replica-pr-url"]').setValue('https://example.test/work/1')
    await w.get('[data-testid="replica-submit"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="replica-submit"]').exists()).toBe(true)
    expect(w.find('[data-testid="replica-handed-in"]').exists()).toBe(false)
    expect(w.get('[data-testid="replica-error"]').text()).toBe('next submittable is 2')
  })
})
