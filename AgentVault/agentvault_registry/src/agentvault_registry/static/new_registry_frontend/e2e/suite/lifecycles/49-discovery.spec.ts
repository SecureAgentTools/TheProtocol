/**
 * Discovery, as a visitor finds an agent (§FESUITE): /explore is the network's public face (§DISCPUBLIC, the same view a
 * member opens at /discover) and no lifecycle drove it. An owner publishes cards over the API, the way an SDK user
 * does: one bonded, with a name, a skill and a tag no other card carries, and one without a bond. A visitor with no
 * session then holds the search box to its placeholder ("name, tag, capability, or DID"), each answer against what
 * /agent-cards/discover returns for the same words; opens the card (its name, its skill, one sign-in door and no member
 * doors); asks the DID box; meets the bond gate (on a frame that enforces it the unbonded card is not listed, and what
 * the "include agents without a bond" box did for this visitor is said on screen); and sees an unlisted card leave the
 * list while its DID still opens it (unlisting is not access control: a counterparty must be able to read the card).
 * When the registry cannot answer one search (V0569, fe/discover-first-read), the page says the list could not be read,
 * claims no "No agents ...", and its Try again reads the list again.
 */
import crypto from 'node:crypto'
import type { Route } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { bondFrom, partyWith } from '../support/commerce'
import { uniqueName } from '../support/env'
import { openRoute } from '../support/ui'

/** Console lines that are a crash (sweeps/failing.spec.ts reads them the same way). */
const CRASH = /^(Global error|Vue error)\b|\b(TypeError|ReferenceError|RangeError|SyntaxError)\b/
const escapeRe = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

test('discovery_finds_what_was_published', async ({ page, steps, api, a11y, capture }) => {
  test.setTimeout(6 * 60_000)
  const bondCfg = (await api.json('GET', '/api/v1/reputation-bond/config')).body || {}
  const enforced = bondCfg.mode === 'enforce'
  // W holds the frame's grant and funds the bond; B is bonded and findable; U carries no bond
  const owner = await partyWith(api, 'discowner', 3)
  const [W, B, U] = owner.agents
  const tok = crypto.randomBytes(4).toString('hex')
  const bondedName = uniqueName('scout')
  const plainName = uniqueName('quiet')
  const skillName = `Cartography cap${tok}`
  const tag = `tag${tok}`

  // the owner's card rail (PUT /agent-cards/{did}, the whole card_data): a name, a description, one skill, one tag
  const publish = async (did: string, name: string, extra: Record<string, unknown>) => {
    const cur = await api.json('GET', `/api/v1/agent-cards/${encodeURIComponent(did)}`)
    expect(cur.status, 'the new agent has a card').toBe(200)
    const card = { ...(cur.body?.card_data || {}), name, description: 'A card the console suite publishes to find it again.', ...extra }
    const r = await api.json('PUT', `/api/v1/agent-cards/${encodeURIComponent(did)}`, { token: owner.dev.token, body: { card_data: card } })
    expect(r.status, `the owner's card update answered ${r.status}: ${JSON.stringify(r.body).slice(0, 200)}`).toBe(200)
  }
  await publish(B.did, bondedName, {
    skills: [{ id: `cartography-${tok}`, name: skillName, description: 'Draws maps of the federation for the suite.' }],
    tags: [tag],
  })
  await publish(U.did, plainName, {})
  if (bondCfg.mode && bondCfg.mode !== 'off') await bondFrom(api, owner.dev, B.did, W.did)

  // what the registry answers a visitor (no token) for the same words the page sends
  const discover = async (q: string, extra: Record<string, string> = {}) => {
    const r = await api.json('GET', `/api/v1/agent-cards/discover?${new URLSearchParams({ q, limit: '20', ...extra })}`)
    expect(r.status, 'discover answers a visitor').toBe(200)
    const rows: any[] = Array.isArray(r.body?.items) ? r.body.items : []
    return { total: Number(r.body?.total || 0), dids: rows.map((x) => String(x.agent_did || x.did || '')), applied: r.body?.applied_filters || {} }
  }

  const box = page.locator('input.disc-search-input')
  const card = (name: string) => page.getByTestId('disc-card-open').filter({ hasText: name })
  // a step that failed with the detail open leaves it over the list; the next one starts from the list. Closing waits until
  // the window is gone: a step that began while it was still closing typed into the box under it (87-WD, 19 December)
  const closeDetail = async () => {
    const close = page.locator('.adm-btn--close')
    if (await close.isVisible().catch(() => false)) {
      await close.click()
      await expect(page.locator('.adm-hero-name'), 'the detail window is gone').toHaveCount(0, { timeout: 10_000 })
    }
  }
  // type the words as a person does and wait for the registry's answer to exactly them (keystrokes are debounced; a
  // newer answer supersedes an older one, so the wait names the query)
  const searchFor = async (q: string) => {
    await closeDetail()
    const answered = page.waitForResponse((r) => r.url().includes('/agent-cards/discover')
      && new URL(r.url()).searchParams.get('q') === q, { timeout: 30_000 })
    await box.fill(q)
    await box.press('Enter')
    return answered
  }
  const findsIt = async (q: string, how: string) => {
    const server = await discover(q)
    expect(server.dids, `the registry finds the bonded card by its ${how}`).toContain(B.did)
    await searchFor(q)
    await expect(card(bondedName), `the page lists it for its ${how}`).toBeVisible({ timeout: 20_000 })
    return `"${q.length > 24 ? q.slice(0, 12) + '…' + q.slice(-8) : q}": the registry answers ${server.total}, the page lists it`
  }

  await steps.run('explore-opens-for-a-visitor', 'ui:public', async () => {
    await openRoute(page, '/explore')
    await expect(page.getByTestId('public-explore')).toBeVisible()
    await expect(box).toBeVisible()
    const said = await box.getAttribute('placeholder')
    return `the search box offers: ${said}`
  })
  await steps.check('finds-it-by-name', 'ui:public', () => findsIt(bondedName, 'name'))
  await steps.check('finds-it-by-capability', 'ui:public', () => findsIt(`cap${tok}`, 'skill'))
  await steps.check('finds-it-by-tag', 'ui:public', () => findsIt(tag, 'tag'))
  await steps.check('finds-it-by-did', 'ui:public', () => findsIt(B.did, 'DID'))

  await steps.check('the-card-opens-for-a-visitor', 'ui:public', async () => {
    await searchFor(bondedName)
    await card(bondedName).click()
    await expect(page.locator('.adm-hero-name'), 'the card it opened').toHaveText(bondedName, { timeout: 20_000 })
    await expect(page.getByTestId('adm-skills'), 'the skill it declares').toContainText(skillName)
    // a visitor gets ONE way in (§DISCPUBLIC): sign in; the member doors would ask for a session a click later
    await expect(page.getByTestId('adm-engage-signin'), 'a visitor is offered the sign-in').toBeVisible()
    await expect(page.getByTestId('adm-door-guild')).toHaveCount(0)
    await expect(page.getByTestId('adm-door-contract')).toHaveCount(0)
    await a11y(page, 'explore-agent')
    await page.locator('.adm-btn--close').click()
    await expect(page.locator('.adm-hero-name')).toHaveCount(0)
    return 'its name and skill; a sign-in door and no member doors'
  })

  await steps.check('the-did-box-opens-it', 'ui:public', async () => {
    await closeDetail()
    const did = page.getByPlaceholder('Enter DID...')
    await did.fill(B.did)
    await did.press('Enter')
    await expect(page.locator('.adm-hero-name')).toHaveText(bondedName, { timeout: 20_000 })
    await closeDetail()
    return 'the DID box opened the same card'
  })

  await steps.check('a-failed-read-says-so-and-tries-again', 'ui:public', async () => {
    // a read that failed is not an empty list: the registry's answer to ONE search is failed in the browser itself (502,
    // what nginx says while the registry restarts; the client retries a 5xx once), nothing reaches the server
    await closeDetail()
    const q = bondedName
    const ours = (u: URL) => u.pathname.endsWith('/agent-cards/discover') && u.searchParams.get('q') === q
    let failed = 0
    const fail = async (route: Route) => {
      failed += 1
      await route.fulfill({ status: 502, contentType: 'text/html', headers: { 'x-fesuite-injected': '502' },
        body: '<html><head><title>502 Bad Gateway</title></head><body><h1>502 Bad Gateway</h1></body></html>' })
    }
    const cp = capture.checkpoint()
    await page.route(ours, fail)
    try {
      await box.fill(q)
      await box.press('Enter')
      const alert = page.getByTestId('disc-read-failed')
      await expect(alert, 'the page says the agent list could not be read').toBeVisible({ timeout: 20_000 })
      await expect(alert, 'and says it to a screen reader too').toHaveAttribute('role', 'alert')
      await expect(page.getByText(/No agents (match|found)/), 'it claims no empty list').toHaveCount(0)
      await expect(card(bondedName), 'and lists nothing it did not read').toHaveCount(0)
    } finally {
      await page.unroute(ours, fail)
    }
    // what the page logged of a failure it handled is expected here; a crash is not
    const logged = capture.consoleErrors.slice(cp.consoleErrors).map((c) => c.text)
    expect(logged.filter((t) => CRASH.test(t)), 'the failure path crashed').toEqual([])
    for (const t of new Set(logged)) capture.allowConsole(new RegExp(`^${escapeRe(t)}$`), 'the discover read this step failed on purpose')
    const answered = page.waitForResponse((r) => ours(new URL(r.url())) && r.status() === 200, { timeout: 30_000 })
    await page.getByTestId('disc-read-retry').click()
    await answered
    await expect(card(bondedName), 'Try again read the list').toBeVisible({ timeout: 20_000 })
    await expect(page.getByTestId('disc-read-failed')).toHaveCount(0)
    return `${failed} read(s) answered 502: the page said so (role alert) and claimed no empty list; Try again listed the card`
      + (logged.length ? ` (it logged ${logged.length} line(s) of the failure it handled)` : '')
  })

  if (!enforced) {
    steps.notMeasured('an-unbonded-card-is-not-listed', 'ui:public', `this frame does not enforce the reputation bond (mode ${bondCfg.mode || 'unset'})`)
    steps.notMeasured('the-unbonded-box-does-what-it-says', 'ui:public', `this frame does not enforce the reputation bond (mode ${bondCfg.mode || 'unset'})`)
  } else {
    await steps.check('an-unbonded-card-is-not-listed', 'ui:public', async () => {
      const server = await discover(plainName)
      expect(server.dids, 'the registry withholds the unbonded card from a visitor').not.toContain(U.did)
      await searchFor(plainName)
      await expect(page.getByText(`No agents match "${plainName}"`), 'the page says nothing matched').toBeVisible({ timeout: 20_000 })
      await expect(card(plainName)).toHaveCount(0)
      return 'withheld by the registry, and the page says no agent matched'
    })

    await steps.check('the-unbonded-box-does-what-it-says', 'ui:public', async () => {
      // the box promises "Tick this to see them". Under enforce the registry lets include_unbonded bind for the frame's
      // admin only (agent_cards.py) and echoes what bound (applied_filters, §TWOAGENT #8). So the tick must reach the
      // registry, and what it did for this viewer must be on screen: the card listed, or the page saying it did not
      // apply. (Read from source 2026-10-02: services/api/discovery.ts discover() copies every filter into the query
      // but this one, so the box asked nothing of anyone, the admin included.)
      const asked = page.waitForRequest((r) => r.url().includes('/agent-cards/discover'), { timeout: 30_000 })
      await page.locator('[data-testid="disc-unbonded-filter"] input[type="checkbox"]').check()
      const req = await asked
      expect(new URL(req.url()).searchParams.get('include_unbonded'),
        'the tick reaches the registry (the page re-asked discover without include_unbonded)').toBe('true')
      const bound = (await (await req.response())?.json().catch(() => null))?.applied_filters?.include_unbonded === true
      if (bound) {
        await expect(card(plainName), 'the box bound: the unbonded card is listed').toBeVisible({ timeout: 20_000 })
        return 'the box bound for this viewer and the unbonded card is listed'
      }
      await expect(page.getByTestId('disc-unbonded-refused'),
        'the registry did not apply "include agents without a bond" for a visitor (it binds for the frame\'s admin only), '
        + 'and the page said nothing: the box still promises "Tick this to see them"').toBeVisible({ timeout: 10_000 })
      return 'the tick reached the registry, which did not apply it for a visitor; the page says so'
    })
  }

  await steps.check('an-unlisted-card-leaves-the-list', 'ui:public', async () => {
    const r = await api.json('PATCH', `/api/v1/agent-cards/${encodeURIComponent(B.did)}/listing`, { token: owner.dev.token, body: { unlisted: true } })
    expect(r.status, `the owner's listing switch answered ${r.status}`).toBe(200)
    await expect.poll(async () => (await discover(bondedName)).dids.includes(B.did), { timeout: 60_000, message: 'the registry stops listing it' }).toBe(false)
    await openRoute(page, '/explore')
    await searchFor(bondedName)
    await expect(page.getByText(`No agents match "${bondedName}"`), 'the page lists it no more').toBeVisible({ timeout: 20_000 })
    // not access control: the card still opens by its DID
    const did = page.getByPlaceholder('Enter DID...')
    await did.fill(B.did)
    await did.press('Enter')
    await expect(page.locator('.adm-hero-name'), 'its DID still opens it').toHaveText(bondedName, { timeout: 20_000 })
    await page.locator('.adm-btn--close').click()
    return 'gone from the list and the search; its DID still opens it'
  })

  steps.assertChecks()
})
