import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import path from 'node:path'
import { mount, RouterLinkStub } from '@vue/test-utils'
import OurStateCard from './OurStateCard.vue'
import { cardView } from '@/services/chat/cards'

/**
 * V0674 74-RC: an organization's compliance report, posted once per report into its room by the compliance rail (rail-only
 * `compliance.report`): the card names the report's number, what it is, its period, and opens the organization page's report (view and
 * download); it never shows a figure from the report. RED before: the type was unknown (the card read "unknown").
 */
const card = {
  v: 1, type: 'compliance.report',
  data: { report_id: 7, organization: 'org-a', pack: 'supervisor', label: 'Weekly supervisor report', number: 3,
          period_start: '2026-11-15T12:00:00+00:00', period_end: '2026-11-22T12:00:00+00:00' },
  refs: { org_id: 'org-a', report_id: 7 },
}

describe('the compliance report card', () => {
  it('parses to the door\'s fields', () => {
    expect(cardView(card as any)).toEqual({
      type: 'compliance.report', reportId: 7, organization: 'org-a', pack: 'supervisor', label: 'Weekly supervisor report', number: 3,
      periodStart: '2026-11-15T12:00:00+00:00', periodEnd: '2026-11-22T12:00:00+00:00',
    })
  })

  it('names the report and opens it on the organization page, with no figure', () => {
    const w = mount(OurStateCard, { props: { card }, global: { stubs: { Icon: true, RouterLink: RouterLinkStub } } })
    expect(w.find('[data-testid="osc-compliance-report"]').text()).toContain('Compliance report 3')
    expect(w.find('[data-testid="osc-compliance-what"]').text()).toBe('Weekly supervisor report')
    expect(w.find('[data-testid="osc-compliance-period"]').text()).toBe('2026-11-15 to 2026-11-22')
    const link = w.findComponent(RouterLinkStub)
    expect(link.props('to')).toEqual({ name: 'organization', query: { org: 'org-a', tab: 'compliance' } })
    expect(link.text()).toBe('Open the report')
    expect(w.text()).not.toMatch(/\d+\.\d|held|released|treasury/i)
  })

  it('names the pack when the report has no label', () => {
    const bare = { ...card, data: { ...card.data, label: undefined } }
    const w = mount(OurStateCard, { props: { card: bare }, global: { stubs: { Icon: true, RouterLink: RouterLinkStub } } })
    expect(w.find('[data-testid="osc-compliance-what"]').text()).toBe('supervisor')
  })
})

describe("the organization page opens the tab a link names", () => {
  it('reads ?tab=, waits for the page to offer it, and keeps it across the link\'s organization switch', () => {
    const src = readFileSync(path.resolve(__dirname, '../../views/OrganizationDashboard.vue'), 'utf-8')
    expect(src).toMatch(/const routeTab = \(\) => String\(\(router as any\)\?\.currentRoute\?\.value\?\.query\?\.tab \|\| ''\)/)
    expect(src).toMatch(/watch\(\[routeTab, \(\) => tabs\.value\.map\(\(x: any\) => x\.id\)\.join\(','\)\], \(\) => applyRouteTab\(\), \{ immediate: true \}\)/)
    expect(src).toMatch(/await handleOrgSwitch\(\)\n\s+applyRouteTab\(true\)/)
  })
})
