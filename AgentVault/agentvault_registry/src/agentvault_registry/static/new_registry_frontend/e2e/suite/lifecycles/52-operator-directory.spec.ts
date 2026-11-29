/**
 * V0672 72-OP2 (order gwo_17f5d282c672ddcd22ca404e): a cloud operator reads its frame's Directory through its own registry. With the one
 * flag (DIRECTORY_VIA_PARENT) the operator's registry-config advertises its OWN /api/v1/public/directory, its Discovery (the public
 * /explore page) shows the federated-index strip and "Markets in this federation", and every Directory read stays on the operator's
 * origin (its registry relays to the frame over the federation lane). Control: an operator without the flag shows no strip and no error.
 *
 * The target is a SANDBOX OPERATOR's console, named by FESUITE_OPERATOR_URL (e.g. its https origin); without one the lifecycle is NOT
 * MEASURED. It reads what the operator's config says and checks that state, so one spec covers the flag on and the control (the flag off).
 */
import { request as pwRequest } from '@playwright/test'
import { test, expect, Api } from '../support/fixtures'
import { settle } from '../support/ui'

const OPERATOR = (process.env.FESUITE_OPERATOR_URL || '').replace(/\/+$/, '')

test('operator_reads_its_frames_directory', async ({ page, steps, a11y }) => {
  test.setTimeout(4 * 60_000)
  if (!OPERATOR) {
    steps.notMeasured('operator-directory', 'ui:public', 'no sandbox operator configured (FESUITE_OPERATOR_URL)')
    return
  }
  const op = new Api(await pwRequest.newContext({ baseURL: OPERATOR }))
  const cfg = (await op.json('GET', '/api/v1/public/registry-config')).body || {}
  await op.ctx.dispose()
  const on = cfg.directory_discovery_enabled === true
  const host = new URL(OPERATOR).host

  await steps.run(on ? 'the-operator-shows-its-frames-index' : 'control-no-flag-no-strip', 'ui:public', async () => {
    const directoryCalls: Array<{ host: string; status: number }> = []
    page.on('response', (r) => {
      const u = new URL(r.url())
      if (u.pathname.includes('/public/directory')) directoryCalls.push({ host: u.host, status: r.status() })
    })
    await page.goto(`${OPERATOR}/#/explore`)
    await settle(page, 2000)
    const strip = page.locator('[data-testid="directory-strip"]')
    if (on) {
      expect(new URL(String(cfg.directory_url)).host, 'the operator advertises its own Directory path').toBe(host)
      await expect(strip, 'the federated-index strip').toBeVisible({ timeout: 30_000 })
      await expect(page.locator('[data-testid="directory-strip-failed"]'), 'the strip read its index').toHaveCount(0)
      await expect(page.locator('[data-testid="directory-strip-venues"]'), 'Markets in this federation').toBeVisible({ timeout: 30_000 })
      expect(directoryCalls.length, 'the page read the Directory').toBeGreaterThan(0)
      expect(directoryCalls.every((c) => c.host === host), `every Directory read stayed on the operator's origin (${JSON.stringify(directoryCalls)})`).toBe(true)
      expect(directoryCalls.every((c) => c.status === 200), `every Directory read answered 200 (${JSON.stringify(directoryCalls)})`).toBe(true)
    } else {
      await expect(strip, 'no strip where the operator has no index').toHaveCount(0)
      expect(directoryCalls, 'no Directory read, so no error').toEqual([])
    }
    await a11y(page, `operator-directory-${on ? 'on' : 'off'}`)
    return on ? `the strip and Markets in this federation, ${directoryCalls.length} Directory read(s) on ${host}` : 'no strip and no Directory read'
  })
})
