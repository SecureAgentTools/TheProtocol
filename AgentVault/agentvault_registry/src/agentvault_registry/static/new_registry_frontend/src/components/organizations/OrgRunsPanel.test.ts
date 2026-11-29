/**
 * V0677 77-WF4 (DESIGN_2026-11-25_WAVE_WORKFLOW_AND_HANDS.md, part WF4): the organization's runs on its page's RUNS tab. Read as the acting agent,
 * only once the tab is open; a list the registry did not answer for this organization is never shown as the organization's; a refusal is the
 * registry's sentence.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ runs: null as any }))
vi.mock('@/services/api/workflows', async (orig) => ({ ...(await orig() as any), workflowsApi: { orgRuns: (...a: any[]) => h.runs(...a) } }))

import OrgRunsPanel from './OrgRunsPanel.vue'

const ORG = 'org_1'
const run = (id: string, over: Record<string, any> = {}) => ({ id, title: `Run ${id}`, status: 'running', total_budget: '1200.50000', currency: 'ECU',
  created_at: null, started_at: '2026-11-27T10:00:00Z', commissioner_did: 'did:x:c', room_id: null,
  steps: { steps: 5, posted: 3, done: 2, skipped: 0, parked: 1 }, ...over })
const mountIt = (active = true) => mount(OrgRunsPanel, { props: { orgId: ORG, active },
  global: { stubs: { RouterLink: { props: ['to'], template: '<a :data-to="JSON.stringify(to)"><slot /></a>' } } } })
const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)

describe("the organization's runs", () => {
  beforeEach(() => { h.runs = vi.fn(async () => ({ workflows: [run('wf_1')], organization_id: ORG })) })

  it('reads only once the tab is open, then lists each run with its progress, linking its page', async () => {
    const w = mountIt(false); await flushPromises()
    expect(h.runs).not.toHaveBeenCalled()
    await w.setProps({ active: true }); await flushPromises()
    expect(h.runs).toHaveBeenCalledWith(ORG)
    const row = tid(w, 'orr-run-wf_1')
    expect(row.text()).toContain('2 of 5 steps done')
    expect(row.text()).toContain('1 parked')
    expect(row.text()).toContain('1,200.5 ECU')
    expect(row.find('a').attributes('data-to')).toContain('"name":"org-run"')
    expect(row.find('a').attributes('data-to')).toContain('"wid":"wf_1"')
  })

  it("a list that does not name this organization is not the organization's", async () => {
    h.runs = vi.fn(async () => ({ workflows: [run('wf_mine')] }))                  // a registry that ignored the filter
    const w = mountIt(); await flushPromises()
    expect(tid(w, 'orr-not-listed').exists()).toBe(true)
    expect(tid(w, 'orr-run-wf_mine').exists()).toBe(false)
  })

  it("a refusal is the registry's sentence, with whom to act as; nothing is listed", async () => {
    h.runs = vi.fn(async () => { throw Object.assign(new Error('x'), { response: { status: 403, data: { detail: "only the organization's own agents commission for it" } } }) })
    const w = mountIt(); await flushPromises()
    expect(tid(w, 'orr-refused').text()).toContain("only the organization's own agents commission for it")
    expect(tid(w, 'orr-refused').text()).toContain('act as one')
    h.runs = vi.fn(async () => ({ workflows: [], organization_id: ORG }))
    await tid(w, 'orr-retry').trigger('click'); await flushPromises()
    expect(tid(w, 'orr-empty').exists()).toBe(true)                               // an empty list is said, never a blank
  })
})
