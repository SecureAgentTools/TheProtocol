/**
 * §FESUITE (V0577): the org Setup Guide reads five things (settings, members, agents, authority grants, treasury) and
 * marked a step "not done" when its read failed, with the step's action: "Create treasury" over a treasury read that
 * failed asked the person to make an account the org may already hold. A step whose read failed now says it could not
 * be read, offers no action and does not count; one Try again reads the guide again.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import fs from 'node:fs'
import path from 'node:path'

const h = vi.hoisted(() => ({ svc: {} as Record<string, ReturnType<typeof vi.fn>> }))
vi.mock('@/services/api/organizationService', () => ({ organizationService: h.svc }))

import OrgSetupChecklist from './OrgSetupChecklist.vue'

function answers(fail: string[] = [], settings: Record<string, unknown> = {}) {
  const said = (key: string, value: unknown) => vi.fn(() => (fail.includes(key) ? Promise.reject(new Error('502')) : Promise.resolve(value)))
  h.svc.getOrgSettings = said('policy', { settings })
  h.svc.listMembers = said('members', [{ id: 1 }])
  h.svc.listOrganizationAgents = said('agents', [])
  h.svc.getOrgAuthorityGrants = said('authority', { grants: [] })
  h.svc.getOrgTreasuryAccount = said('treasury', { exists: false })
  h.svc.createOrgTreasuryAccount = vi.fn()
}

async function guide() {
  const w = mount(OrgSetupChecklist, { props: { orgId: 'org-1', canManage: true } })
  await flushPromises()
  return w
}

describe('the org Setup Guide', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    try { localStorage.clear() } catch { /* storage blocked */ }
  })

  it('with every read answered, a missing step is to-do with its action', async () => {
    answers()
    const w = await guide()
    expect(w.find('[data-testid="osg-treasury"]').attributes('data-unread')).toBeUndefined()
    expect(w.find('[data-testid="osg-create-treasury"]').exists()).toBe(true)
    expect(w.find('[data-testid="osg-retry"]').exists()).toBe(false)
  })

  it('a step whose read failed says so, offers no action and does not count', async () => {
    answers(['treasury', 'members'])
    const w = await guide()
    const treasury = w.find('[data-testid="osg-treasury"]')
    expect(treasury.attributes('data-unread')).toBe('1')
    expect(treasury.text()).toContain('could not be read')
    expect(w.find('[data-testid="osg-create-treasury"]').exists(), 'no "Create treasury" over a failed treasury read').toBe(false)
    expect(w.find('[data-testid="osg-members"]').attributes('data-unread')).toBe('1')
    expect(w.find('[data-testid="osg-agents"]').attributes('data-unread')).toBeUndefined()
    expect(w.find('.osg-progress-label').text()).toBe('0/5')

    // Try again reads the guide again: the reads answer now
    answers()
    await w.find('[data-testid="osg-retry"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="osg-treasury"]').attributes('data-unread')).toBeUndefined()
    expect(w.find('[data-testid="osg-create-treasury"]').exists()).toBe(true)
    expect(w.find('[data-testid="osg-retry"]').exists()).toBe(false)
  })

  // §DOCSFIX D6-486 (2026-10-16): the guardrails step read `require_approval_above`, a key the organization settings
  // catalog does not define (the settings route refuses it), and its text promised an "approval threshold" no org
  // setting holds. It reads the catalog's own knobs; the threshold it names is the liability step-up threshold.
  it('the guardrails step is done by a catalog setting, never by a key the catalog does not hold', async () => {
    answers([], { require_approval_above: 100 })
    let w = await guide()
    expect(w.find('[data-testid="osg-policy"]').classes()).not.toContain('osg-step--done')
    expect(w.find('[data-testid="osg-policy"]').text()).not.toContain('approval threshold')

    answers([], { liability: { presence_threshold_avt: 50 } })
    w = await guide()
    expect(w.find('[data-testid="osg-policy"]').classes()).toContain('osg-step--done')
  })
})

// V0658 (r), met by its browser load: the guide shows to owners and admins only, but it read its five things on every
// mount, a member's too, and one of them (GET /organizations/{id}/agents/authority) is admin-only: a 403 and a console
// error on every member's visit to the organization's page. It reads for the people it shows to; the role is read after
// the page mounts, so it reads when it learns the person may manage.
describe('the guide reads only for the people it shows to', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    try { localStorage.clear() } catch { /* storage blocked */ }
    answers()
  })
  const reads = () => ['getOrgSettings', 'listMembers', 'listOrganizationAgents', 'getOrgAuthorityGrants', 'getOrgTreasuryAccount']
    .map((k) => h.svc[k].mock.calls.length)

  it('a member\'s guide reads nothing, the admin-only authority read least of all', async () => {
    const w = mount(OrgSetupChecklist, { props: { orgId: 'org-1', canManage: false } })
    await flushPromises()
    expect(reads(), 'no read at all').toEqual([0, 0, 0, 0, 0])
    expect(w.find('[data-testid="org-setup-guide"]').exists()).toBe(false)
  })

  it('it reads once the page learns the person may manage, and again for another organization', async () => {
    const w = mount(OrgSetupChecklist, { props: { orgId: 'org-1', canManage: false } })
    await flushPromises()
    expect(reads(), 'nothing while the role is not known to allow it').toEqual([0, 0, 0, 0, 0])
    await w.setProps({ canManage: true })
    await flushPromises()
    expect(reads(), 'one read of each').toEqual([1, 1, 1, 1, 1])
    expect(h.svc.getOrgAuthorityGrants).toHaveBeenLastCalledWith('org-1')
    expect(w.find('[data-testid="org-setup-guide"]').exists()).toBe(true)
    await w.setProps({ orgId: 'org-2' })
    await flushPromises()
    expect(reads()).toEqual([2, 2, 2, 2, 2])
    expect(h.svc.getOrgAuthorityGrants).toHaveBeenLastCalledWith('org-2')
  })

  it('an owner\'s guide reads on mount, as before', async () => {
    await guide()
    expect(reads()).toEqual([1, 1, 1, 1, 1])
  })
})

// V0678 (the console proof fes-20261128T102442Z-b90d, lifecycle organization_mark_why): axe measured the guide's step text
// at 3.36:1 (#5d6a7a on #0a141d, rgba(148,163,184,0.6) since the guide was written) on the settings tab. Which of its
// steps axe can measure depends on where the page has scrolled (the others read "incomplete" over a gradient), so the
// rule is held here, on every text the guide declares a colour for, over the page backgrounds measured on this page.
describe('its texts read at least 4.5:1 on the organization page (the console proof\'s a11y check)', () => {
  type RGB = [number, number, number]
  type Paint = { rgb: RGB; a: number }
  const css = fs.readFileSync(path.join(__dirname, 'OrgSetupChecklist.vue'), 'utf8')
  function declared(selector: string): Paint | null {
    const at = css.indexOf(`${selector} {`)
    if (at < 0) return null
    const block = css.slice(at, css.indexOf('}', at))
    const m = block.match(/(?:^|[\s;{])color:\s*([^;]+);/)
    if (!m) return null
    const v = m[1].trim()
    const rgba = v.match(/^rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*([\d.]+)\s*)?\)$/)
    if (rgba) return { rgb: [Number(rgba[1]), Number(rgba[2]), Number(rgba[3])], a: rgba[4] === undefined ? 1 : Number(rgba[4]) }
    throw new Error(`a colour this test does not read: ${v}`)
  }
  const hexRgb = (x: string): RGB => [0, 2, 4].map((i) => parseInt(x.slice(1 + i, 3 + i), 16)) as RGB
  const over = (fg: Paint, bg: RGB): RGB => fg.rgb.map((c, i) => Math.round(fg.a * c + (1 - fg.a) * bg[i])) as RGB
  const lum = ([r, g, b]: RGB) => {
    const lin = (c: number) => { const s = c / 255; return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4 }
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)
  }
  const ratio = (a: RGB, b: RGB) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05) }

  // #0a141d is what axe resolved under the guide (its own tint is 3.5 % of the theme's primary); the tab panel is #0d1626 and
  // axe measured #141d2d under the settings' logo controls (OrgMarkWhy.test.ts)
  for (const page of ['#0a141d', '#0d1626', '#141d2d']) {
    it(`each text over ${page}`, () => {
      const under = hexRgb(page)
      for (const sel of ['.osg-title', '.osg-step-title', '.osg-step--done .osg-step-title', '.osg-opt', '.osg-step-text']) {
        const fg = declared(sel)
        expect(fg, `${sel} declares its colour`).not.toBeNull()
        expect(ratio(over(fg!, under), under), sel).toBeGreaterThanOrEqual(4.5)
      }
    })
  }
})
