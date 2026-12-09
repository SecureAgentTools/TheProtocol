// V0680 80-TG: the organizations tour walks what an organization does today: its room and door permits, the orders it posts from its
// treasury, its workflow runs and its Backlog, beside the teams, members, agents and treasury it walked before. Every anchor a step names
// (each of its fallbacks) is a data-tour the organization's page renders; a step that opens a tab is followed by a step on what that tab
// shows; the tabs a registry serves only with a switch (runs, the Backlog) are optional steps, so a frame without them skips them.
import { describe, expect, it } from 'vitest'
import { organizationsTour } from './organizations.tour'
import dash from '@/views/OrganizationDashboard.vue?raw'
import sidebar from '@/components/DashboardSidebar.vue?raw'
import authority from '@/components/organizations/AgentAuthorityPanel.vue?raw'
import room from '@/components/organizations/OrgRoomCard.vue?raw'
import work from '@/components/organizations/OrgWorkOrders.vue?raw'
import runs from '@/components/organizations/OrgRunsPanel.vue?raw'

const sources = dash + authority + room + work + runs
const steps = organizationsTour.steps
const at = (id: string) => steps.findIndex((s) => s.id === id)
const step = (id: string) => steps[at(id)]
const tabIds = [...dash.matchAll(/\{ id: '([a-z]+)',\s*label:/g)].map((m) => m[1])

describe('the organizations tour, extended (80-TG)', () => {
  it('every anchor is a data-tour the organization page renders: a literal one, a tab button, or the sidebar entry', () => {
    const all = steps.flatMap((s) => (s.anchor || '').split(',').filter(Boolean))
    expect(all.length).toBeGreaterThan(20)                                           // a loop over nothing passes
    expect(tabIds).toEqual(expect.arrayContaining(['room', 'runs', 'backlog', 'treasury', 'authority', 'audit']))
    for (const a of all) {
      if (a.startsWith('org-tab-')) expect(tabIds, a).toContain(a.slice('org-tab-'.length))
      else if (a.startsWith('nav-')) expect(sidebar, a).toContain(`:data-tour="'nav-' +`)
      else expect(sources, a).toContain(`data-tour="${a}"`)
    }
  })

  it('walks the room, door permits, orders as the organization, runs and the Backlog', () => {
    for (const id of ['permits', 'tabs-room', 'room', 'work-orders', 'tabs-runs', 'runs', 'backlog']) expect(at(id), id).toBeGreaterThan(0)
    expect(at('permits')).toBeGreaterThan(at('tabs-authority'))
    expect(at('work-orders')).toBeGreaterThan(at('treasury-fund'))
    expect(at('runs')).toBe(at('tabs-runs') + 1)
    expect(at('room')).toBe(at('tabs-room') + 1)
    expect(step('permits').body).toMatch(/door permit/i)
    expect(step('work-orders').body).toMatch(/treasury/i)
  })

  it('a step that opens a tab presses its button, and the next step anchors what the tab shows first', () => {
    const opens: [string, string, string][] = [
      ['tabs-authority', 'org-tab-authority', 'org-authority-agents'],
      ['tabs-room', 'org-tab-room', 'org-room-card'],
      ['tabs-treasury', 'org-tab-treasury', 'org-treasury-account'],
      ['tabs-runs', 'org-tab-runs', 'org-runs-row'],
    ]
    for (const [id, button, first] of opens) {
      const s = step(id)
      expect(s.cta?.do, id).toBe('click-anchor')
      expect((s.anchor || '').split(',')[0], id).toBe(button)
      expect((steps[at(id) + 1].anchor || '').split(',')[0], id).toBe(first)
    }
  })

  it('the runs and the Backlog are optional: a registry serves those tabs only with its switch', () => {
    for (const id of ['tabs-runs', 'runs', 'backlog']) expect(step(id).optional, id).toBe(true)
    expect(step('backlog').anchor).toBe('org-tab-backlog')
    expect(dash).toContain("org_workflows_enabled === true ? [{ id: 'runs'")
  })
})
