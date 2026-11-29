import { describe, expect, it } from 'vitest'

// V0675 75-RO: in the menu, an official with only the narrow admin_regulator flag sees the Regulator and Certificates entries (their own
// sub-group) and no other administration entry; a platform admin keeps seeing them. RED before: both pages asked for 'platform', so the
// official saw neither.
import router from '@/router'
import { NAV_GROUPS } from './navTable'
import { adminSubgroups, entryAdmin, navItemState, routeRule, type NavCtx } from './navAccess'

const rule = (path: string) => routeRule(router, path)
const items = NAV_GROUPS.flatMap((g) => g.items)
const ctx = (flags: NavCtx['flags']): NavCtx => ({
  signedIn: true, legacyAdmin: false, flags, hasAgent: true, isMainframe: true, fiatEnabled: true,
  registryCfg: { regulator_role_enabled: true }, flareTier: null,
} as NavCtx)

describe("the regulator officials' menu", () => {
  it('shows the two regulator pages, in their own sub-group, and no other admin-gated entry', () => {
    const groups = adminSubgroups(items, rule, ctx(['regulator']))
    const gated = groups.flatMap((g) => g.items.filter((i) => entryAdmin(i, rule(i.path)).admin).map((i) => `${g.flag} ${i.path}`)).sort()
    expect(gated).toEqual(['regulator /admin/certificates', 'regulator /admin/regulator'])   // the member pages listed there (webhooks, CI/CD, ...) show for everyone
  })

  it('keeps them for a platform admin, who holds the regulator permission too', () => {
    const groups = adminSubgroups(items, rule, ctx(['platform', 'regulator']))
    expect(groups.find((g) => g.flag === 'regulator')?.items.map((i) => i.path).sort()).toEqual(['/admin/certificates', '/admin/regulator'])
    const agents = items.find((i) => i.path === '/admin/agents')
    if (agents) expect(navItemState(agents, rule(agents.path), ctx(['regulator']))).toBe('hide')
  })
})
