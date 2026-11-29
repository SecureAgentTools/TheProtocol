/**
 * V0672 72-OP1 (the desk was missing on the operators; a pane the deployment cannot serve is missing on the whole desk): the desk on any registry, an operator above all.
 *   offered  - the desk opens; the panes it offers (the board plus what Arrange can add) are the panes whose needs THIS registry's own config
 *              meets: a pane that reads the AGORA venue, the FX lane, the Guild or liability mandates is absent where the registry says it
 *              does not serve them, and present where it does;
 *   nothing says "not available" - no pane on any board is an unavailable tile;
 *   every pane  - every pane offered, put on one board and saved, leaves "Reading…" and none says its read failed.
 * NOT MEASURED where the registry does not serve the desk (the router lands elsewhere). The lifecycle holds its own copy of the needs table (a
 * second copy is what lets it catch the console's table drifting from the config).
 */
import { test, expect } from '../support/fixtures'
import type { Page } from '@playwright/test'
import { NotMeasuredHere } from '../support/steps'
import { createAgentApi, registerDeveloper, seedActiveAgent, seedSession } from '../support/accounts'
import { RUN_ID } from '../support/env'
import { openRoute, settle } from '../support/ui'
import { rawKeys } from '../support/pages'

const BOARD = '[data-testid="ckd-board"]'
/** pane -> the config key it reads and the rule that says "served" (an older registry that says nothing counts as served) */
const NEEDS: Record<string, { pane: string[]; served: (c: Record<string, any>) => boolean; why: string }> = {
  liability: { pane: ['decisions', 'receipts', 'latency', 'telemetry'], served: (c) => c.liability_mode !== 'off', why: 'liability_mode is off' },
  exchange: { pane: ['market', 'bookmini', 'book', 'holdings'], served: (c) => c.exchange_enabled !== false, why: 'the AGORA venue is not served' },
  fx: { pane: ['forex'], served: (c) => c.fx_enabled !== false, why: 'the FX lane is not served' },
  guild: { pane: ['guildboard'], served: (c) => c.guild_enabled !== false, why: 'the Guild is not served' },
}

async function boardIds(page: Page): Promise<string[]> {
  return page.locator(`${BOARD} [data-pane-id]`).evaluateAll((els) => els.map((e) => e.getAttribute('data-pane-id') || ''))
}

test('desk_leaves_out_what_the_registry_cannot_serve', async ({ page, context, steps, api }) => {
  test.setTimeout(8 * 60_000)
  const dev = await registerDeveloper(api, 'deskneeds')
  const agent = await createAgentApi(api, dev, 'desk-needs')
  await seedSession(context, dev.token)
  await seedActiveAgent(context, agent.did)
  let config: Record<string, any> = {}
  let offered: string[] = []

  const off = await steps.run('the-desk-opens-and-offers-what-the-registry-serves', 'ui:developer', async () => {
    const at = await openRoute(page, '/desk')
    if (at !== '/desk') return new NotMeasuredHere(`this registry does not open the desk (landed on ${at}; cockpit_desk_enabled off)`)
    await expect(page.locator('[data-testid="ckd-root"]'), 'the desk draws').toBeVisible({ timeout: 30_000 })
    const r = await api.json('GET', '/api/v1/public/registry-config', { token: dev.token })
    expect(r.status, 'the registry states its config').toBe(200)
    config = r.body || {}
    await page.locator('[data-testid="ckd-edit-toggle"]').click()
    await expect(page.locator('[data-testid="ckd-edit-bar"]'), 'Arrange is open').toBeVisible({ timeout: 15_000 })
    const onBoard = await boardIds(page)
    const addable = await page.locator('[data-testid="ckd-add-pane"]').evaluateAll((els) => els.map((e) => e.getAttribute('data-pane-id') || ''))
    offered = [...new Set([...onBoard, ...addable])]
    const lines: string[] = []
    for (const [need, row] of Object.entries(NEEDS)) {
      const served = row.served(config)
      for (const id of row.pane) {
        if (served) expect(offered, `${id} is offered where ${need} is served`).toContain(id)
        else expect(offered, `${id} is offered although ${row.why}`).not.toContain(id)
      }
      lines.push(`${need} ${served ? 'served: ' + row.pane.join('+') + ' shown' : 'not served (' + row.why + '): ' + row.pane.join('+') + ' left out'}`)
    }
    expect(await page.locator('[data-testid="ckd-unavailable"]').count(), 'no pane is a "not available" tile').toBe(0)
    return `${offered.length} panes offered [${offered.slice().sort().join(' ')}]; ${lines.join('; ')}`
  })
  if (off instanceof NotMeasuredHere) return

  await steps.run('every-offered-pane-on-one-board-reads', 'ui:developer', async () => {
    // Arrange is open: add every pane it offers, name the board, save
    const addable = await page.locator('[data-testid="ckd-add-pane"]').evaluateAll((els) => els.map((e) => e.getAttribute('data-pane-id') || ''))
    for (const id of addable) await page.locator(`[data-testid="ckd-add-pane"][data-pane-id="${id}"]`).click()
    const name = `Every ${RUN_ID.slice(-6)}`
    await page.locator('[data-testid="ckd-edit-bar"] input.ckd-input').fill(name)
    await page.locator('[data-testid="ckd-save-layout"]').click()
    await expect(page.locator('[data-testid="ckd-save-msg"]'), 'the desk says it saved').toHaveText(/saved/i, { timeout: 20_000 })
    await expect.poll(async () => (await boardIds(page)).length, { timeout: 30_000, message: 'the board draws every pane' }).toBe(offered.length)
    await expect.poll(() => page.locator(`${BOARD} [data-pane-id]`).evaluateAll((els) => els.filter((e) => {
      const body = e.querySelector('.ckd-pane-body')
      if (!body) return true
      const kids = [...body.children]
      return kids.length === 0 || kids.every((c) => c.getAttribute('data-testid') === 'ckd-loading')
    }).map((e) => e.getAttribute('data-pane-id'))), { timeout: 90_000, message: 'every pane leaves "Reading…"' }).toEqual([])
    const facts = await page.locator(`${BOARD} [data-pane-id]`).evaluateAll((els) => els.map((e) => ({
      id: e.getAttribute('data-pane-id') || '', failed: !!e.querySelector('[data-testid="ckd-error"]'),
      why: (e.querySelector('[data-testid="ckd-error"]')?.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 120),
      unavailable: !!e.querySelector('[data-testid="ckd-unavailable"]'),
    })))
    expect(facts.filter((f) => f.failed).map((f) => `${f.id}: ${f.why}`), 'panes that say their read failed').toEqual([])
    expect(facts.filter((f) => f.unavailable).map((f) => f.id), 'panes that say they are not available').toEqual([])
    expect(await rawKeys(page), 'raw i18n keys on the board').toEqual([])
    return `${facts.length} panes on one board, every one settled, none failed, none unavailable`
  })

  // Every registry the suite can reach serves all four rails, so the "left out" half is measured by making the registry SAY it serves none:
  // the console's one read of the config is answered with the real body plus the four refusals (a real response with four fields changed,
  // never an invented one). The desk must then offer none of the panes that read them, and every other pane stays.
  await steps.run('a-registry-that-serves-none-of-the-four-rails-shows-none-of-their-panes', 'ui:developer', async () => {
    // the real body read in the first step (the suite's own API helper reaches the registry; the browser's route cannot resolve its host), four fields changed
    await page.route('**/api/v1/public/registry-config', (route) => route.fulfill({
      status: 200, contentType: 'application/json',
      body: JSON.stringify({ ...config, liability_mode: 'off', exchange_enabled: false, fx_enabled: false, guild_enabled: false }),
    }))
    const at = await openRoute(page, '/desk')
    expect(at, 'the desk still opens').toBe('/desk')
    await expect(page.locator('[data-testid="ckd-root"]'), 'the desk draws').toBeVisible({ timeout: 30_000 })
    await page.locator('[data-testid="ckd-edit-toggle"]').click()
    await expect(page.locator('[data-testid="ckd-edit-bar"]'), 'Arrange is open').toBeVisible({ timeout: 15_000 })
    const onBoard = await boardIds(page)
    const addable = await page.locator('[data-testid="ckd-add-pane"]').evaluateAll((els) => els.map((e) => e.getAttribute('data-pane-id') || ''))
    const some = [...new Set([...onBoard, ...addable])]
    const gone = Object.values(NEEDS).flatMap((r) => r.pane)
    expect(some.filter((id) => gone.includes(id)), 'panes that read an unserved rail are still offered').toEqual([])
    expect(offered.filter((id) => !gone.includes(id)).sort(), 'every other pane stays').toEqual(some.slice().sort())
    expect(await page.locator('[data-testid="ckd-unavailable"]').count(), 'no pane is a "not available" tile').toBe(0)
    await page.unroute('**/api/v1/public/registry-config')
    return `${gone.length} panes left out (${gone.join(', ')}); the other ${some.length} stay`
  })
  steps.assertChecks()
  await settle(page)
})
