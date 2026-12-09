import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import route from '@/services/api/__fixtures__/enforcementPending.route.json'
import blog from './BlogView.vue?raw'
import { civitas } from '@/data/blueprints/civitas'
import { deep as civitasDeep } from '@/data/blueprints/arch/civitas'
import { RAIL_BY_ID } from '@/data/blueprints'
import { enforcementTour } from './Tutorials/guided/tours/enforcement.tour'

/**
 * V0682 82-SM: the texts about the pending enforcement queue say what the console says since 82-S2 (D30): one admin
 * decides each held action, after the ruling, and the approval is the execution (routers/enforcement_admin.py approves
 * for any administrator holding admin_enforcement). The enforcement-tour journal post, the CIVITAS blueprint and its
 * architecture page, the safety catalogue's rail S17 and the console's approval prompt spoke of a second administrator,
 * a two-man queue, or an action no single identity can execute.
 */
const SECOND_PERSON = /two-man|two-person|four-eyes|second[- ](admin|approv|identity|officer)|different people|no single identity|no officer alone|one officer.s word/i

const adm = vi.hoisted(() => ({ listPending: vi.fn(), getPolicy: vi.fn(), getPolicyDefaults: vi.fn(), getResolvedPolicy: vi.fn(), agentStatus: vi.fn(), approvePending: vi.fn() }))
vi.mock('@/services/api/enforcementAdmin', () => ({ enforcementAdmin: adm }))
vi.mock('vue-router', () => ({ useRoute: () => ({ query: {} }) }))

import AdminEnforcement from './AdminEnforcement.vue'

function strings(x: unknown, out: string[] = []): string[] {
  if (typeof x === 'string') out.push(x)
  else if (Array.isArray(x)) x.forEach((v) => strings(v, out))
  else if (x && typeof x === 'object') Object.values(x).forEach((v) => strings(v, out))
  return out
}

const sector = blog.slice(blog.indexOf('<h2>Sector 6 &middot; The enforcement console</h2>'), blog.indexOf('<h2>Sector 7'))
const queueTitle = enforcementTour.steps.find((s) => s.id === 'pending')!.title

describe('the texts about the pending enforcement queue say one admin decides, after the ruling', () => {
  it("the journal post's enforcement sector names one administrator, and no second", () => {
    expect(sector.length).toBeGreaterThan(0)
    expect(sector).not.toMatch(SECOND_PERSON)
    expect(sector).toContain('one administrator decides each of them, after the ruling')
  })

  it("the post's frame of the queue step carries the tour step's title", () => {
    const alt = sector.match(/<img src="\/static\/blog\/tour-enforcement-02\.png" alt="([^"]+)"/)![1]
    expect(alt).toContain(`'${queueTitle}'`)
  })

  it('the CIVITAS blueprint and its architecture page claim no second person', () => {
    expect(strings(civitas).filter((s) => SECOND_PERSON.test(s))).toEqual([])
    expect(strings(civitasDeep).filter((s) => SECOND_PERSON.test(s))).toEqual([])
    const attack = civitas.attacks.find((a) => a.rail === 'S17')!
    expect(attack.mechanism).toContain('One admin decides it after the ruling')
  })

  it("the safety catalogue's S17 says what holds: no run on the ruling, one admin's decision", () => {
    const s17 = RAIL_BY_ID.S17
    expect(`${s17.name} ${s17.refusal}`).not.toMatch(SECOND_PERSON)
    expect(s17.refusal).toContain('does not run on the ruling')
    expect(s17.refusal).toContain('One admin decides it')
  })
})

describe("the console's approval prompt", () => {
  beforeEach(() => {
    for (const f of Object.values(adm)) f.mockReset()
    adm.getPolicy.mockResolvedValue({})
    adm.getPolicyDefaults.mockResolvedValue({})
    adm.getResolvedPolicy.mockRejectedValue(new Error('not in this test'))
    adm.listPending.mockResolvedValue(route.page1)   // the route's own answer (V0682 82-SM)
  })

  it('asks to approve, not to second-approve', async () => {
    const w = mount(AdminEnforcement, { global: { stubs: { Icon: true, ConfirmActionModal: true } } })
    await flushPromises()
    const approve = w.findAll('button').find((b) => b.text() === 'Approve…')!
    await approve.trigger('click')
    await flushPromises()
    const message = String(w.findComponent({ name: 'ConfirmActionModal' }).props('message') ?? '')
    const [first] = route.page1.items
    expect(message.startsWith(`Approve pending <strong>${first.action_type}</strong> #${first.id}`)).toBe(true)
    expect(message).not.toMatch(SECOND_PERSON)
    w.unmount()
  })
})
