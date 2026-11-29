/**
 * The writes only an everything-on frame offers (§FESUITE, 2026-10-10; his batch: "sandbox ... you can set any flag
 * enabled"; sbx-alpha carries FLARE_LOCAL_PURCHASE_ENABLED and COCKPIT_DESK_ENABLED, scratchpad/fesuite/sbx_flags.py).
 * NOT MEASURED where the frame keeps the lane closed (sbx-beta and production's set):
 *   - a flare tier bought in the shop with an agent's own money (the cheapest tier, the sandbox's currency; lifecycle 35
 *     only reads the shop): the paying agent's balance falls by the price, the registry names the developer's tier, the
 *     receipt lists it as completed under the transaction the shop showed;
 *   - a desk layout saved in Arrange (a pane added, a name given): the registry holds it under the developer's own
 *     prefs, a reload shows its chip, and deleting it (asked twice) removes it from the registry too.
 */
import { test, expect } from '../support/fixtures'
import { NotMeasuredHere } from '../support/steps'
import { agentBalance, agentToken, createAgentApi, registerDeveloper, seedSession } from '../support/accounts'
import { PREFIX } from '../support/env'
import { openRoute, settle } from '../support/ui'

test('a_flare_tier_bought_with_an_agents_money', async ({ page, context, steps, api }) => {
  test.setTimeout(5 * 60_000)
  const cat = (await api.json('GET', '/api/v1/flare-shop/catalog')).body || {}
  const dev = await registerDeveloper(api, 'flarebuy')
  const agent = await createAgentApi(api, dev, 'flare-buyer')
  await seedSession(context, dev.token)
  const tiers: any[] = Array.isArray(cat.tiers) ? cat.tiers : []
  const cheapest = [...tiers].sort((a, b) => Number(a.price) - Number(b.price))[0]
  let tx = ''

  await steps.run('the-cheapest-tier-is-bought', 'ui:developer', async () => {
    if (cat.enabled !== true) return new NotMeasuredHere('this frame keeps the flare purchase lane closed (FLARE_LOCAL_PURCHASE_ENABLED)')
    if (!cheapest) return new NotMeasuredHere('the catalog lists no tier')
    const token = await agentToken(api, agent)
    const before = await agentBalance(api, token)
    if (before < Number(cheapest.price)) return new NotMeasuredHere(`the agent holds ${before} ${cat.currency}, the cheapest tier costs ${cheapest.price}`)
    expect(await openRoute(page, '/flare-shop')).toBe('/flare-shop')
    await page.locator(`[data-testid="fsh-buy-${cheapest.tier}"]`).click()
    const modal = page.locator('[data-testid="fsh-buy-modal"]')
    await expect(modal, 'the confirmation names the tier and the price').toContainText(String(cheapest.price), { timeout: 15_000 })
    await page.locator('[data-testid="fsh-buyer-select"]').selectOption(agent.did)
    await page.locator('[data-testid="fsh-confirm-buy"]').click()
    const ok = page.locator('[data-testid="fsh-buy-ok"]')
    await expect(ok, 'the shop says it was granted').toBeVisible({ timeout: 30_000 })
    tx = ((await ok.innerText()).match(/transaction\s+(\S+)/i) || [])[1] || ''
    expect(tx, 'the shop names the transaction').not.toBe('')
    await expect.poll(async () => before - (await agentBalance(api, token)), { timeout: 30_000, message: 'the agent paid the price' })
      .toBeGreaterThanOrEqual(Number(cheapest.price) - 1e-9)
    const paid = before - (await agentBalance(api, token))
    return `${cheapest.tier} for ${cheapest.price} ${cat.currency}: granted, transaction ${tx.slice(0, 12)}…; the agent paid ${paid}`
  })

  await steps.run('the-registry-names-the-tier-and-the-receipt-lists-it', 'ui:developer', async () => {
    if (!tx) return new NotMeasuredHere('nothing was bought (the step before)')
    const mine = (await api.json('GET', '/api/v1/flare-shop/my-purchases', { token: dev.token })).body || {}
    expect(mine.current_flare_tier, 'the developer\'s tier').toBe(cheapest.tier)
    const row = (mine.purchases || []).find((p: any) => String(p.transaction_id || '') === tx || p.tier === cheapest.tier)
    expect(row?.status, 'the purchase is completed').toMatch(/complete/i)
    await page.reload({ waitUntil: 'domcontentloaded' })
    await expect(page.locator('[data-testid="fsh-receipts"]'), 'the shop lists the receipt').toContainText(new RegExp(String(cheapest.price)))
    await expect(page.locator('[data-testid="fsh-current-tier"]')).not.toContainText(/none yet/i)
    return `the registry names ${mine.current_flare_tier}; the receipt reads ${row?.status}`
  })
  await settle(page)
})

test('a_desk_layout_saved_and_deleted', async ({ page, context, steps, api }) => {
  test.setTimeout(4 * 60_000)
  const cfg = (await api.json('GET', '/api/v1/public/registry-config')).body || {}
  const dev = await registerDeveloper(api, 'deskmake')
  await createAgentApi(api, dev, 'desk-agent')
  await seedSession(context, dev.token)
  const name = `${PREFIX.slice(-12)} desk`.slice(0, 40)
  const stored = async () => {
    const r = await api.json('GET', '/api/v1/developers/me/prefs/cockpit.layouts', { token: dev.token })
    const v = r.body?.value
    return (Array.isArray(v) ? v : v?.layouts || []) as any[]
  }
  let saved = false

  await steps.run('a-layout-is-saved-in-arrange', 'ui:developer', async () => {
    const at = await openRoute(page, '/desk')
    if (at !== '/desk') return new NotMeasuredHere(`this frame does not open the desk (landed on ${at}; COCKPIT_DESK_ENABLED ${cfg.cockpit_desk_enabled ?? 'unknown'})`)
    await page.locator('[data-testid="ckd-edit-toggle"]').click()
    await expect(page.locator('[data-testid="ckd-edit-bar"]'), 'Arrange is open').toBeVisible({ timeout: 15_000 })
    const add = page.locator('[data-testid="ckd-add-pane"]')
    if (await add.count()) await add.first().click()
    await page.locator('[data-testid="ckd-edit-bar"] input.ckd-input').fill(name)
    await page.locator('[data-testid="ckd-save-layout"]').click()
    await expect(page.locator('[data-testid="ckd-save-msg"]'), 'the desk says it saved').toHaveText(/saved/i, { timeout: 20_000 })
    const row = (await stored()).find((l) => l.name === name)
    expect(row, 'the registry holds the layout').toBeTruthy()
    saved = true
    return `saved "${name}" with ${row.panes?.length ?? '?'} pane(s): the registry holds it`
  })

  await steps.run('a-reload-shows-it-and-deleting-it-removes-it', 'ui:developer', async () => {
    if (!saved) return new NotMeasuredHere('no layout was saved (the step before)')
    await page.reload({ waitUntil: 'domcontentloaded' })
    const chip = page.locator('[data-testid="ckd-layout-chip"]').filter({ hasText: name })
    await expect(chip, 'its chip after a reload').toBeVisible({ timeout: 20_000 })
    await chip.click()
    await page.locator('[data-testid="ckd-edit-toggle"]').click()
    const del = page.locator('[data-testid="ckd-delete-layout"]')
    await del.click()                   // the first press asks
    await del.click()                   // the second deletes
    await expect(page.locator('[data-testid="ckd-save-msg"]'), 'the desk says it deleted').toHaveText(/deleted/i, { timeout: 20_000 })
    await expect.poll(async () => (await stored()).some((l) => l.name === name), { timeout: 15_000, message: 'gone from the registry' }).toBe(false)
    return 'shown after a reload; deleted (asked twice): gone from the page and the registry'
  })
  await settle(page)
})
