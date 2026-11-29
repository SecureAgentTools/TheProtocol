/**
 * The agents you own and the console acting as one (§FESUITE, 2026-10-10; found on the way in his batches). A member whose
 * agents were made elsewhere (over the API here: no secret saved in this browser):
 *   - with ONE such agent, the console acts as it on its own (it signs in through the session) and a page that needs an
 *     agent simply opens (fe/batch-v0591 (2): it signed in acting as nobody and met the picker);
 *   - with TWO, the console chooses none; a page that acts as an agent opens the picker, each card says it signs in
 *     through your session and offers no "Add Credentials", no create sheet opens; pressing a card acts as that agent
 *     (the store's own answer, no secret asked) and the page opens.
 * The first is red on V0590 by design (no agent was picked); the second red on V0589 (the guard opened the create sheet,
 * the picker asked for a secret, the switcher's overlay took the press), green from V0590.
 *   - with one of the two DELETED (the registry lists it as revoked) and this browser's saved choice pointing at it, the
 *     console acts as the one that can act, on its own, and never asks the owner rail for the deleted one; a page that
 *     needs an agent opens (V0640, agentvault2-66's fix/act-as-status; agentvault2-5b, 2026-10-25). Red on V0639,
 *     measured (fes-20261025T094338Z-296f, sbx-beta, 2026-10-25 09:44Z): the console asked the owner rail for the
 *     deleted agent (POST .../session-token answered 403) and acted as nobody, where the kept one was expected.
 *   - with two that can act and one DELETED, both pickers say the server's word for the deleted one (the picker's
 *     agent-selector-cannot-act, the header switcher's as-row-cannot-act: "Deleted on its registry") and offer it no
 *     "Add Credentials"; pressing it says "Agent deleted" and acts as nothing; the picker still acts as one that can
 *     (V0640, agentvault2-66's fix/act-as-status 4629192f, after agentvault2-5b's code read: before it, both rows said
 *     the secret was missing and a press opened Add Credentials). Red on V0639, measured in the same run: the picker's
 *     card for the deleted agent carries no agent-selector-cannot-act. The first two stayed green in that run.
 */
import type { Page } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { NotMeasuredHere } from '../support/steps'
import { createAgentApi, registerDeveloper, seedActiveAgent, seedSession } from '../support/accounts'
import { actingAgent } from '../support/pages'
import { hashTo, openRoute, pinia, settle, toast } from '../support/ui'

// A page that asks for an acting agent. V0657 (a) item 21 made /disputes readable as a developer (a ruler rules signed in),
// so it no longer opens the picker; the Senate floor still needs an agent (governance is agent-only)
const AGENT_PAGE = '/senate'

/** the member's home, refusing to go on from anywhere else (a route that does not exist is the 404 page: no picker) */
async function home(page: Page): Promise<void> {
  const at = await openRoute(page, '/mission-control')
  if (at !== '/mission-control') throw new Error(`the console showed ${at} for the member's home /mission-control`)
  await expect.poll(() => pinia<number>(page, 'auth', (s) => (s.availableAgents || []).length),
    { timeout: 30_000, message: 'the console read the member\'s agents' }).toBeGreaterThan(0)
}

test('the_only_agent_you_own_is_acted_as', async ({ page, context, steps, api }) => {
  test.setTimeout(5 * 60_000)
  const dev = await registerDeveloper(api, 'onlyowned')
  const a = await createAgentApi(api, dev, 'only-owned')
  await seedSession(context, dev.token)
  const picker = page.getByRole('dialog', { name: 'Select an Agent' })

  await steps.run('the-console-acts-as-your-only-agent-on-its-own', 'ui:developer', async () => {
    await home(page)
    await expect.poll(() => actingAgent(page), { timeout: 30_000, message: 'the console acts as the member\'s only agent' }).toBe(a.did)
    expect(await pinia<boolean>(page, 'auth', (s) => !!s.agentToken), 'the store holds the agent\'s token').toBe(true)
    return `acting as ${a.did} with no secret saved and no choice made (it signs in through the session)`
  })

  await steps.run('a-page-that-needs-an-agent-simply-opens', 'ui:developer', async () => {
    if (!(await actingAgent(page))) return new NotMeasuredHere('the console acts as no agent (the step before)')
    const at = await hashTo(page, AGENT_PAGE, 20_000)
    expect(at, 'the page that needs an agent opens').toBe(AGENT_PAGE)
    expect(await picker.count(), 'no picker asked for').toBe(0)
    return `${AGENT_PAGE} opened with no picker`
  })
  await settle(page)
})

test('agent_picker_acts_as_an_owned_agent', async ({ page, context, steps, api }) => {
  test.setTimeout(5 * 60_000)
  const dev = await registerDeveloper(api, 'pickerowned')
  const a = await createAgentApi(api, dev, 'picker-owned')
  const b = await createAgentApi(api, dev, 'picker-owned-b')
  await seedSession(context, dev.token)
  const picker = page.getByRole('dialog', { name: 'Select an Agent' })
  // a card's own press (the name, the DID and the note sit inside it); its "Add Credentials" door sits beside it
  const press = (did: string) => picker.locator('button', { has: page.locator('p.font-mono', { hasText: did }) })
  const card = (did: string) => press(did).locator('xpath=ancestor::div[contains(concat(" ", @class, " "), " rounded-lg ")][1]')
  let opened = false

  await steps.run('an-agent-page-opens-the-picker-at-the-agents-you-own', 'ui:developer', async () => {
    await home(page)
    expect(await actingAgent(page), 'with two agents of yours, none is chosen for you').toBe('')
    await hashTo(page, AGENT_PAGE, 8_000)
    await expect(picker, 'the page that acts as an agent opened the picker').toBeVisible({ timeout: 20_000 })
    for (const did of [a.did, b.did]) {
      const note = press(did).locator('[data-testid="agent-selector-owned"]')
      await expect(note, 'the card says the agent signs in through your session').toBeVisible({ timeout: 15_000 })
      await expect(note).toHaveText(/signs in through your session/i)
      expect(await card(did).locator('[data-testid="agent-selector-add-secret"]').count(), 'no "Add Credentials" door for an agent you own').toBe(0)
    }
    expect(await page.locator('.qa-scrim[role="dialog"]').count(), 'no create sheet over the page').toBe(0)
    opened = true
    return 'the guard opened the picker; both cards of agents you own say they sign in through your session, no secret asked'
  })

  await steps.run('pressing-an-agent-you-own-acts-as-it', 'ui:developer', async () => {
    if (!opened) return new NotMeasuredHere('the picker did not open at the agents you own (the step before)')
    await press(b.did).click()
    await expect.poll(() => actingAgent(page), { timeout: 30_000, message: 'the console acts as the agent pressed' }).toBe(b.did)
    expect(await pinia<boolean>(page, 'auth', (s) => !!s.agentToken), 'the store holds the agent\'s token').toBe(true)
    await expect(picker, 'the picker closed').toBeHidden({ timeout: 10_000 })
    expect(await page.getByRole('dialog', { name: /Add Agent Credentials/ }).count(), 'no "Add Credentials" asked').toBe(0)
    expect(await page.locator('.qa-scrim[role="dialog"]').count(), 'no create sheet').toBe(0)
    const at = await hashTo(page, AGENT_PAGE, 20_000)
    expect(at, 'the page that needed an agent opens').toBe(AGENT_PAGE)
    return `pressed: the console acts as ${b.did} (no secret asked) and ${AGENT_PAGE} opened`
  })
  await settle(page)
})

test('a_deleted_agent_is_never_the_one_acted_as', async ({ page, context, steps, api }) => {
  test.setTimeout(5 * 60_000)
  const dev = await registerDeveloper(api, 'pickergone')
  const kept = await createAgentApi(api, dev, 'picker-kept')
  const gone = await createAgentApi(api, dev, 'picker-gone')
  const del = await api.json('DELETE', `/api/v1/developers/me/agents/${encodeURIComponent(gone.did)}`, { token: dev.token })
  if (del.status >= 300) throw new Error(`the owner's delete of ${gone.did} answered ${del.status}: ${JSON.stringify(del.body).slice(0, 160)}`)
  // the console's rule reads the row's status: a registry that lists no deleted agent leaves nothing to measure
  const mine = await api.json('GET', '/api/v1/developers/me/agents', { token: dev.token })
  const rows: any[] = Array.isArray(mine.body) ? mine.body : (mine.body?.agents || mine.body?.items || [])
  const goneStatus = String(rows.find((x) => x?.did === gone.did)?.status ?? '')
  // the owner rail's mints this page asks for, by agent (POST /developers/me/agents/{did}/session-token)
  const minted: string[] = []
  page.on('request', (r) => {
    const m = new URL(r.url()).pathname.match(/\/developers\/me\/agents\/([^/]+)\/session-token$/)
    if (r.method() === 'POST' && m) minted.push(decodeURIComponent(m[1]))
  })
  await seedSession(context, dev.token)
  await seedActiveAgent(context, gone.did)   // this browser last acted as the agent that is now deleted
  const picker = page.getByRole('dialog', { name: 'Select an Agent' })
  let acting = false

  await steps.run('the-console-acts-as-the-agent-that-can-act-not-the-deleted-one', 'ui:developer', async () => {
    if (goneStatus !== 'revoked') {
      return new NotMeasuredHere(`the registry lists the deleted agent as ${goneStatus ? `"${goneStatus}"` : 'nothing'} (agents read ${mine.status}), not "revoked": the console has no status to read`)
    }
    await home(page)
    await expect.poll(() => actingAgent(page), { timeout: 30_000, message: 'the console acts as the one agent that can act' }).toBe(kept.did)
    expect(await pinia<boolean>(page, 'auth', (s) => !!s.agentToken), 'the store holds the agent\'s token').toBe(true)
    expect(minted.filter((d) => d === gone.did), 'the owner rail is never asked for the deleted agent').toEqual([])
    acting = true
    return `the saved choice named the deleted ${gone.did} (listed revoked): the console acts as ${kept.did} on its own; owner-rail mints asked: ${minted.length} (${[...new Set(minted)].join(', ')})`
  })

  await steps.run('a-page-that-needs-an-agent-opens-acting-as-it', 'ui:developer', async () => {
    if (!acting) return new NotMeasuredHere('the console acts as no agent that can act (the step before)')
    const at = await hashTo(page, AGENT_PAGE, 20_000)
    expect(at, 'the page that needs an agent opens').toBe(AGENT_PAGE)
    expect(await picker.count(), 'no picker asked for').toBe(0)
    expect(await actingAgent(page), 'still acting as the agent that can act').toBe(kept.did)
    return `${AGENT_PAGE} opened with no picker, acting as the agent that can act`
  })
  await settle(page)
})

test('the_pickers_say_a_deleted_agent_is_deleted', async ({ page, context, steps, api }) => {
  test.setTimeout(5 * 60_000)
  const dev = await registerDeveloper(api, 'pickersay')
  const a = await createAgentApi(api, dev, 'picker-say-a')
  await createAgentApi(api, dev, 'picker-say-b')   // a second that can act: the console chooses none for you
  const gone = await createAgentApi(api, dev, 'picker-say-gone')
  const del = await api.json('DELETE', `/api/v1/developers/me/agents/${encodeURIComponent(gone.did)}`, { token: dev.token })
  if (del.status >= 300) throw new Error(`the owner's delete of ${gone.did} answered ${del.status}: ${JSON.stringify(del.body).slice(0, 160)}`)
  const mine = await api.json('GET', '/api/v1/developers/me/agents', { token: dev.token })
  const rows: any[] = Array.isArray(mine.body) ? mine.body : (mine.body?.agents || mine.body?.items || [])
  const goneStatus = String(rows.find((x) => x?.did === gone.did)?.status ?? '')
  const minted: string[] = []
  page.on('request', (r) => {
    const m = new URL(r.url()).pathname.match(/\/developers\/me\/agents\/([^/]+)\/session-token$/)
    if (r.method() === 'POST' && m) minted.push(decodeURIComponent(m[1]))
  })
  await seedSession(context, dev.token)
  const picker = page.getByRole('dialog', { name: 'Select an Agent' })
  const press = (did: string) => picker.locator('button', { has: page.locator('p.font-mono', { hasText: did }) })
  const card = (did: string) => press(did).locator('xpath=ancestor::div[contains(concat(" ", @class, " "), " rounded-lg ")][1]')
  const addCredentials = page.getByRole('dialog', { name: /Add Agent Credentials/ })
  let opened = false
  let acting = false

  await steps.run('the-picker-says-the-deleted-agent-is-deleted', 'ui:developer', async () => {
    if (goneStatus !== 'revoked') {
      return new NotMeasuredHere(`the registry lists the deleted agent as ${goneStatus ? `"${goneStatus}"` : 'nothing'} (agents read ${mine.status}), not "revoked": the console has no status to read`)
    }
    await home(page)
    expect(await actingAgent(page), 'with two agents of yours that can act, none is chosen for you').toBe('')
    await hashTo(page, AGENT_PAGE, 8_000)
    await expect(picker, 'the page that acts as an agent opened the picker').toBeVisible({ timeout: 20_000 })
    const said = card(gone.did).locator('[data-testid="agent-selector-cannot-act"]')
    await expect(said, 'the deleted agent\'s card says the server\'s word').toBeVisible({ timeout: 15_000 })
    await expect(said).toHaveText(/Deleted on its registry/i)
    expect(await card(gone.did).locator('[data-testid="agent-selector-add-secret"]').count(), 'no "Add Credentials" door for it').toBe(0)
    expect(await card(gone.did).getByText(/No secret saved in this browser/i).count(), 'never "No secret saved" for it').toBe(0)
    opened = true
    return `the picker's card for ${gone.did} says "${(await said.innerText()).trim()}", with no "Add Credentials"`
  })

  await steps.run('pressing-the-deleted-agent-says-so-and-acts-as-nothing', 'ui:developer', async () => {
    if (!opened) return new NotMeasuredHere('the picker did not show the deleted agent\'s card (the step before)')
    await press(gone.did).click()
    const words = await toast(page, 'error', /Agent deleted/)
    expect(await actingAgent(page), 'the console acts as nothing').toBe('')
    expect(await addCredentials.count(), 'no "Add Credentials" asked').toBe(0)
    expect(minted.filter((d) => d === gone.did), 'the owner rail is never asked for the deleted agent').toEqual([])
    return `pressed: "${words.slice(0, 120)}", acting as nothing, the owner rail not asked`
  })

  await steps.run('the-picker-still-acts-as-an-agent-that-can', 'ui:developer', async () => {
    if (!opened) return new NotMeasuredHere('the picker did not show the deleted agent\'s card (the first step)')
    await press(a.did).click()
    await expect.poll(() => actingAgent(page), { timeout: 30_000, message: 'the console acts as the agent pressed' }).toBe(a.did)
    await expect(picker, 'the picker closed').toBeHidden({ timeout: 10_000 })
    acting = true
    return `pressed ${a.did}: the console acts as it`
  })

  await steps.run('the-header-switcher-says-the-deleted-agent-is-deleted', 'ui:developer', async () => {
    if (!acting) return new NotMeasuredHere('the console acts as no agent (the step before)')
    // the switcher's row prints a DID's first 32 characters, which every agent of a frame shares
    // ("did:theprotocol:sandbox-b.thepro": three rows matched in V0640's proof, fes-20261025T114254Z-416d): its row is
    // the one carrying the deleted agent's own name, as the registry lists it
    const goneName = String(rows.find((x) => x?.did === gone.did)?.name || '').trim()
    if (!goneName) return new NotMeasuredHere('the registry lists no name for the deleted agent: its switcher row cannot be told apart')
    await page.locator('.as-trigger').click()
    const row = page.locator('.as-agent-row').filter({ has: page.locator('.as-row-name').getByText(goneName, { exact: true }) })
    await expect(row, `one switcher row carries the deleted agent's name "${goneName}"`).toHaveCount(1, { timeout: 15_000 })
    // and only that row says it cannot act: the two that can act carry no such word (a marker on the wrong row is a red)
    await expect(page.locator('.as-agent-row [data-testid="as-row-cannot-act"]'), 'only the deleted agent\'s row says it cannot act').toHaveCount(1)
    const said = row.locator('[data-testid="as-row-cannot-act"]')
    await expect(said, 'the switcher\'s row for the deleted agent says the server\'s word').toBeVisible({ timeout: 15_000 })
    await expect(said).toHaveText(/Deleted on its registry/i)
    const rowSays = (await said.innerText()).trim()   // read before the press: the switcher closes on it
    await row.click()
    const words = await toast(page, 'error', /Agent deleted/)
    expect(await actingAgent(page), 'still acting as the agent pressed before').toBe(a.did)
    expect(await addCredentials.count(), 'no "Add Credentials" asked').toBe(0)
    await expect(page.locator('.as-agent-row').first(), 'the switcher closed').toBeHidden({ timeout: 10_000 })
    expect(minted.filter((d) => d === gone.did), 'the owner rail is never asked for the deleted agent').toEqual([])
    return `the switcher's row says "${rowSays}"; pressed: "${words.slice(0, 80)}", still acting as ${a.did}`
  })
  await settle(page)
})
