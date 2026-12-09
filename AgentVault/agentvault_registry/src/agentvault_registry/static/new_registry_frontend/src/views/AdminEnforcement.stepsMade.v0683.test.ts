import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises, type VueWrapper } from '@vue/test-utils'
import { AxiosError } from 'axios'
import route from '@/services/api/__fixtures__/enforcementPending.route.json'

/**
 * V0683 83-FF: an action whose decision stopped after making steps shows them in the pending queue (`steps_made` on
 * each item), with what follows: approving it again makes only the rest, a rejection is refused. A rejection the
 * registry refuses is shown in its words (`message`), and the queue is read again.
 */
const adm = vi.hoisted(() => ({
  listPending: vi.fn(), getPolicy: vi.fn(), getPolicyDefaults: vi.fn(), getResolvedPolicy: vi.fn(), agentStatus: vi.fn(),
  approvePending: vi.fn(), rejectPending: vi.fn(),
}))
vi.mock('@/services/api/enforcementAdmin', () => ({ enforcementAdmin: adm }))
vi.mock('vue-router', () => ({ useRoute: () => ({ query: {} }) }))

import AdminEnforcement from './AdminEnforcement.vue'

const opts = { global: { stubs: { Icon: true, ConfirmActionModal: true } } }
const [first] = route.page2.items
const AGENT = first.agent_did
const made = (steps: unknown) => ({ ...route.page2, items: [{ ...first, steps_made: steps }] })
const BOND = { source: 'bond', agent_did: AGENT, amount: '40', unlocked: '0', penalty: '0', penalty_moved: '0', done: true,
  tx_id: null, at: '2026-12-07T23:00:00+00:00' }

async function open(...answers: unknown[]) {
  for (const a of answers) adm.listPending.mockResolvedValueOnce(a)
  const w = mount(AdminEnforcement, opts)
  await flushPromises()
  return w
}
const steps = (w: VueWrapper) => w.find('[data-testid="enf-pending-steps"]')

describe('a pending action whose decision stopped after making steps', () => {
  beforeEach(() => {
    for (const f of Object.values(adm)) f.mockReset()
    adm.getPolicy.mockResolvedValue({})
    adm.getPolicyDefaults.mockResolvedValue({})
    adm.getResolvedPolicy.mockRejectedValue(new Error('not in this test'))
  })

  it('shows what the steps took and what follows', async () => {
    const w = await open(made([BOND]))
    expect(steps(w).text()).toContain('stopped after taking 40 of the reputation bond, forfeited')
    expect(steps(w).text()).toContain('a rejection is refused')
    w.unmount()
  })

  it('says when the steps could not be read', async () => {
    const w = await open(made(null))
    expect(steps(w).text()).toContain('could not be read')
    w.unmount()
  })

  it('shows nothing for an action with no step that took something', async () => {
    const w = await open(made([{ ...BOND, amount: '0' }]), route.page2)
    expect(steps(w).exists()).toBe(false)
    w.unmount()
  })

  it("shows a refused rejection in the registry's words and reads the queue again", async () => {
    const w = await open(made([BOND]), made([BOND]))
    const message = 'This slash already took 40 in a decision that stopped before it ended.'
    adm.rejectPending.mockRejectedValueOnce(new AxiosError('Request failed with status code 409', 'ERR_BAD_REQUEST',
      undefined, undefined, { status: 409, statusText: '', headers: {}, config: {},
        data: { error: 'slash_steps_made', message, status: 'pending_approval', steps_made: [BOND] } } as any))
    await w.find('.enf-pending-row').findAll('button').find((b) => b.text() === 'Reject…')!.trigger('click')
    await flushPromises()
    w.findComponent({ name: 'ConfirmActionModal' }).vm.$emit('confirm', 'not this one')
    await flushPromises()
    expect(adm.rejectPending).toHaveBeenCalledWith(first.id, 'not this one')
    expect(w.text()).toContain(message)
    expect(adm.listPending).toHaveBeenCalledTimes(2)
    w.unmount()
  })
})
