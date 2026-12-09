import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import route from '@/services/api/__fixtures__/enforcementPending.route.json'

/**
 * V0682 82-S2 (D30): the pending enforcement queue says what is true. The page called it the "two-man rule", the
 * guided tour said its actions "need a second admin to approve them" and the sidebar hint said "two-man queue"; one
 * admin's approval executes an action, and a level whose review is off executes on the ruling itself (an admin's
 * ruling: the human decision). Nothing here changes who may decide; the words now match the code.
 */
const adm = vi.hoisted(() => ({ listPending: vi.fn(), getPolicy: vi.fn(), getPolicyDefaults: vi.fn(), getResolvedPolicy: vi.fn(), agentStatus: vi.fn() }))
vi.mock('@/services/api/enforcementAdmin', () => ({ enforcementAdmin: adm }))
vi.mock('vue-router', () => ({ useRoute: () => ({ query: {} }) }))

import AdminEnforcement from './AdminEnforcement.vue'
import { enforcementTour } from './Tutorials/guided/tours/enforcement.tour'
import { navItemByPath } from '@/services/nav/navTable'

const opts = { global: { stubs: { Icon: true, ConfirmActionModal: true } } }
const SECOND_PERSON = /two-man|two-person|second admin|four-eyes/i

describe('the pending enforcement queue says one admin decides, after the ruling', () => {
  beforeEach(() => {
    for (const f of Object.values(adm)) f.mockReset()
    adm.getPolicy.mockResolvedValue({})
    adm.getPolicyDefaults.mockResolvedValue({})
    adm.getResolvedPolicy.mockRejectedValue(new Error('not in this test'))
    adm.listPending.mockResolvedValue(route.empty)   // the route's own answer for an empty queue (V0682 82-SM)
  })

  it('the queue is titled with who decides, and the page claims no second person', async () => {
    const w = mount(AdminEnforcement, opts)
    await flushPromises()
    expect(w.find('[data-testid="enf-pending-title"]').text()).toContain('one admin decides, after the ruling')
    expect(w.text()).not.toMatch(SECOND_PERSON)
    w.unmount()
  })

  it('the queue says how an action gets there and what one approval does', async () => {
    const w = mount(AdminEnforcement, opts)
    await flushPromises()
    const rule = w.find('[data-testid="enf-pending-rule"]').text()
    expect(rule).toContain('A dispute ruling places an action here')
    expect(rule).toContain("One admin's approval executes it")
    expect(rule).toContain('executes on the ruling itself')
    w.unmount()
  })

  it("the tour's queue step names one admin, and no second", () => {
    const step = enforcementTour.steps.find((s) => s.id === 'pending')
    expect(step?.title).toBe('One admin decides, after the ruling')
    expect(step?.body).toContain('**One admin** decides')
    expect(`${step?.title} ${step?.body}`).not.toMatch(SECOND_PERSON)
  })

  it("the sidebar's hint for the console claims no second person", () => {
    const hint = navItemByPath('/admin/enforcement')?.authHint ?? ''
    expect(hint).toContain('pending queue (one admin decides)')
    expect(hint).not.toMatch(SECOND_PERSON)
  })
})
