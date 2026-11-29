/**
 * V0671 71-A2F (order gwo_6a0e62bd66eabdee89a78388; session-tester's finding, work room seq 607): Settings asks for audit grants only where the
 * registry serves them. The registry's config states `audit_grants_enabled` (AUDIT_GRANTS_MODE); with it false (production's posture) Settings makes
 * no call to /audit-grants and draws no Audit access tab; with it true the call answers 200 and the tab is there. The page is read clean either way
 * (no failing call). The lifecycle follows whatever the target says, so the two states are two runs: the sandbox's switch off, then on (a sandbox
 * switch is pre-approved). A registry whose config does not state the field (older than V0671's fix) is NOT MEASURED.
 */
import { test, expect } from '../support/fixtures'
import { registerDeveloper, seedSession } from '../support/accounts'
import { openRoute, settle } from '../support/ui'

test('settings_audit_grants_posture', async ({ page, context, steps, api, a11y }) => {
  test.setTimeout(3 * 60_000)
  const cfg = (await api.json('GET', '/api/v1/public/registry-config')).body || {}
  if (typeof cfg.audit_grants_enabled !== 'boolean') {
    steps.notMeasured('settings-audit-posture', 'ui:developer', 'the registry does not state audit_grants_enabled (older than V0671 71-A2F)')
    return
  }
  const on: boolean = cfg.audit_grants_enabled
  const dev = await registerDeveloper(api, 'auditposture')
  await seedSession(context, dev.token)

  await steps.run(on ? 'settings-asks-and-shows-the-tab' : 'settings-asks-nothing-and-hides-the-tab', 'ui:developer', async () => {
    const asked: Array<{ url: string; status: number }> = []
    page.on('response', (r) => { if (new URL(r.url()).pathname === '/api/v1/audit-grants') asked.push({ url: r.url(), status: r.status() }) })
    expect(await openRoute(page, '/settings')).toBe('/settings')
    await expect(page.locator('.st-tab-bar'), 'the Settings tabs').toBeVisible()
    await settle(page, 1500)
    const tab = page.locator('.st-tab-label', { hasText: /^Audit access$/ })
    if (on) {
      await expect(tab, 'the Audit access tab where the registry serves audit grants').toHaveCount(1)
      expect(asked.length, 'Settings asked for the grants list').toBeGreaterThan(0)
      expect(asked.every((a) => a.status === 200), `every grants call answered 200 (${JSON.stringify(asked)})`).toBe(true)
    } else {
      await expect(tab, 'no Audit access tab where the registry does not serve audit grants').toHaveCount(0)
      expect(asked, 'no call to a route the registry says it does not serve').toEqual([])
    }
    await a11y(page, `settings-audit-posture-${on ? 'on' : 'off'}`)
    return `audit_grants_enabled ${on}: ${on ? `the tab, ${asked.length} call(s) answered 200` : 'no tab, no call'}`
  })
})
