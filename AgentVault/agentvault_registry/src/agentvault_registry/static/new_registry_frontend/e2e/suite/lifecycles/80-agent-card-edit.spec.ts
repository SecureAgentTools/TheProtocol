/**
 * An agent's card edited by its owner, and its discovery listing (§FESUITE, 2026-10-10; his batch: "editing an agent's
 * card"). On the agent's page (CARD tab): EDIT, a new name and description, SAVE. The registry's card carries both
 * (GET /agent-cards/{did}), the page shows them after a reload, and the fleet (My Agents) names the agent so. An empty
 * name never leaves the page: no PUT is sent and the page says a card must carry a name. The listing switch: off hides
 * the agent from discovery (the card reads unlisted, the discover rail does not list it), on lists it again.
 * Read back through the API as the owner and as a visitor (the discover rail). Where the frame gates discovery on the
 * provider bond, the card is bonded first (a second agent of the owner funds it), as 49-discovery does.
 */
import crypto from 'node:crypto'
import { test, expect } from '../support/fixtures'
import { agentBalance, seedSession } from '../support/accounts'
import { bondFrom, partyWith } from '../support/commerce'
import { PREFIX } from '../support/env'
import { openRoute, settle, toast } from '../support/ui'

const enc = encodeURIComponent

test('agent_card_edit_and_listing', async ({ page, context, steps, api }) => {
  test.setTimeout(6 * 60_000)
  // a is the card edited; w holds the frame's grant (a developer's FIRST agent is the one granted) and funds a's bond:
  // discovery lists a bonded card only where the frame gates on the bond (49-discovery's way)
  const owner = await partyWith(api, 'carddev', 2)
  const dev = owner.dev
  const [w, a] = owner.agents
  await seedSession(context, dev.token)
  const card = async () => {
    const r = await api.json('GET', `/api/v1/agent-cards/${enc(a.did)}`, { token: dev.token })
    if (r.status !== 200) throw new Error(`the card read answered ${r.status}`)
    return r.body as { card_data?: Record<string, any>, unlisted?: boolean }
  }
  const listedFor = async (q: string) => {
    const r = await api.json('GET', `/api/v1/agent-cards/discover?${new URLSearchParams({ q, limit: '50' })}`)
    if (r.status !== 200) throw new Error(`discover answered ${r.status}`)
    const items: any[] = Array.isArray(r.body?.items) ? r.body.items : []
    return items.some((x) => String(x.agent_did || x.did || '') === a.did)
  }
  const name = `${PREFIX}-renamed-${crypto.randomBytes(3).toString('hex')}`
  const description = `${PREFIX}: a card edited through its own page`
  let before = ''

  await steps.run('edit-name-and-description', 'ui:developer', async () => {
    before = String((await card()).card_data?.name || '')
    await openRoute(page, `/agent/${enc(a.did)}`)
    await page.locator('.agd-edit-btn').click()
    await page.locator('.edit-input--name').fill(name)
    await page.locator('.edit-textarea').fill(description)
    await page.locator('.agd-save-btn').click()
    await toast(page, 'success', /saved/i)
    await expect.poll(async () => {
      const c = (await card()).card_data || {}
      return [c.name, c.description]
    }, { timeout: 15_000, message: 'the registry\'s card carries the edit' }).toEqual([name, description])
    return `"${before}" renamed "${name}"; the registry's card carries the new name and description`
  })

  await steps.run('the-page-and-the-fleet-say-the-new-name', 'ui:developer', async () => {
    await openRoute(page, `/agent/${enc(a.did)}`)
    await expect(page.getByText(name, { exact: true }).first(), 'the page after a reload').toBeVisible({ timeout: 20_000 })
    await expect(page.getByText(description).first()).toBeVisible()
    await openRoute(page, '/my-agents')
    await expect(page.locator(`[data-testid="agent-card"][data-did="${a.did}"]`), 'the fleet names it so')
      .toContainText(name, { timeout: 30_000 })
    return 'the page (reloaded) and My Agents show the new name'
  })

  await steps.run('an-empty-name-never-leaves-the-page', 'ui:developer', async () => {
    await openRoute(page, `/agent/${enc(a.did)}`)
    let puts = 0
    const count = (r: { method(): string, url(): string }) => {
      if (r.method() === 'PUT' && /\/agent-cards\//.test(r.url())) puts += 1
    }
    page.on('request', count)
    try {
      await page.locator('.agd-edit-btn').click()
      await page.locator('.edit-input--name').fill('   ')
      await page.locator('.agd-save-btn').click()
      await toast(page, 'error', /name/i)
      await settle(page)
    } finally {
      page.off('request', count)
    }
    expect(puts, 'an empty name sent to the registry').toBe(0)
    expect((await card()).card_data?.name, 'the card keeps its name').toBe(name)
    await page.locator('.agd-cancel-btn').click()
    return 'a blank name refused on the page (no PUT); the card keeps its name'
  })

  await steps.run('the-listing-switch-hides-and-shows', 'ui:developer', async () => {
    const bondCfg = (await api.json('GET', '/api/v1/reputation-bond/config')).body || {}
    if (bondCfg.mode && bondCfg.mode !== 'off') {
      await expect.poll(() => agentBalance(api, w.token), { timeout: 45_000, message: 'the funder holds its grant' }).toBeGreaterThan(0)
      await bondFrom(api, dev, a.did, w.did)
    }
    await openRoute(page, `/agent/${enc(a.did)}`)
    const box = page.locator('[data-testid="agd-listing-toggle"]')
    await expect(box, 'the switch reads the card: listed').toBeChecked({ timeout: 20_000 })
    await expect.poll(() => listedFor(name), { timeout: 60_000, message: 'a visitor finds it by its new name' }).toBe(true)
    await box.uncheck()
    await expect.poll(async () => (await card()).unlisted, { timeout: 15_000, message: 'the card reads unlisted' }).toBe(true)
    await expect.poll(() => listedFor(name), { timeout: 60_000, message: 'discovery no longer lists it' }).toBe(false)
    await expect(page.locator('[data-testid="agd-listing-err"]')).toHaveCount(0)
    await box.check()
    await expect.poll(async () => (await card()).unlisted, { timeout: 15_000, message: 'the card reads listed' }).toBe(false)
    await expect.poll(() => listedFor(name), { timeout: 60_000, message: 'discovery lists it again' }).toBe(true)
    return 'unlisted from the page: the card says so and discovery drops it; listed again: back in discovery'
  })
})
