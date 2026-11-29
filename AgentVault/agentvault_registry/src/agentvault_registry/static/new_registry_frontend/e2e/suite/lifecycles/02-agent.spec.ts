/**
 * An agent's life through the console (§FESUITE; the MCP tester's createAgent + agent_self_delete, through the page):
 * an empty fleet that says so, the quick-create sheet (credentials shown once, the genesis grant, the bond door), the
 * agent on My Agents, its own page, and its decommission. Every screen claim is read back from the API: the sheet names
 * Staking among what it unlocked only where this registry's config says staking is on, and its credentials note sends a
 * lost secret to Reset credentials, never to Rotate signing key (which rotates the DID signing key; V0587, 390a123e).
 */
import { test, expect } from '../support/fixtures'
import { ledger, registerDeveloper, seedSession } from '../support/accounts'
import { uniqueName } from '../support/env'
import { currentRoute, openRoute, settle, toast } from '../support/ui'
import { publicConfig } from '../support/pages'

test('agent_create_view_decommission', async ({ page, context, steps, api, a11y }) => {
  const dev = await registerDeveloper(api, 'agentdev')
  await seedSession(context, dev.token)
  const agentName = uniqueName('agent')
  let did = ''

  await steps.run('empty-fleet-says-so', 'ui:developer', async () => {
    const landed = await openRoute(page, '/my-agents')
    expect(landed).toBe('/my-agents')
    // A fresh account owns no agent: the page must offer the way to make one, not an empty grid.
    await expect(page.locator('.fleet-deploy-btn').first()).toBeVisible()
    await expect(page.locator('.agent-card')).toHaveCount(0)
    await a11y(page, 'my-agents-empty')
    return 'no agent, a deploy door on screen'
  })

  await steps.run('quick-create', 'ui:developer', async () => {
    await page.locator('.fleet-deploy-btn').first().click()
    const nameInput = page.locator('input[placeholder="e.g., Pricing Oracle"]')
    await expect(nameInput).toBeVisible()
    await a11y(page, 'quick-agent-form')
    await nameInput.fill(agentName)
    await page.locator('.qa-btn--primary').click()
    await expect(page.locator('.qa-success-hero')).toBeVisible({ timeout: 60_000 })
    const r = await api.json('GET', '/api/v1/developers/me/agents', { token: dev.token })
    expect(r.status).toBe(200)
    const list: any[] = Array.isArray(r.body) ? r.body : r.body?.agents || r.body?.items || []
    const mine = list.find((a) => (a.name || a.human_readable_id || '') === agentName)
    expect(mine, 'the created agent is listed by the API').toBeTruthy()
    did = mine.did
    ledger('agent', { did, name: agentName, owner: dev.email })
    return `${did.slice(0, 28)}… listed by the API`
  })

  await steps.run('credentials-shown-once', 'ui:developer', async () => {
    // The sheet shows the client secret once; the suite looks for its presence and never records it.
    const sheet = page.locator('.qa-success-summary')
    await expect(sheet).toBeVisible()
    const text = await sheet.innerText()
    expect(text).toContain(agentName)
    await a11y(page, 'quick-agent-success')
    return 'name and identifier on the success sheet'
  })

  await steps.run('genesis-grant-reaches-the-sheet', 'ui:developer', async () => {
    const sub = page.locator('[data-testid="qa-success-sub"]')
    await expect(sub).toBeVisible()
    // 'unread' while the balance read is in flight; it must settle to some or zero, never stay unread.
    await expect(sub).not.toHaveAttribute('data-held', 'unread', { timeout: 30_000 })
    return `held: ${await sub.getAttribute('data-held')}`
  })

  await steps.run('sheet-names-what-this-registry-unlocks', 'ui:developer', async () => {
    // the registry's own answer, read in the page (the sheet reads the same config through useRegistryConfig)
    const cfg = await publicConfig(page)
    expect('staking_enabled' in cfg, 'the registry config was read').toBe(true)
    const stakingOn = cfg.staking_enabled === true
    const sub = ((await page.locator('[data-testid="qa-success-sub"]').textContent()) || '').replace(/\s+/g, ' ')
    expect(sub, 'the sheet says what just unlocked').toMatch(/just unlocked|yours to use now/)
    // V0643 names the page Locks (agentvault2-69's W1 wording; quickAgent.unlocked): either word, by the switch
    if (stakingOn) expect(sub, 'staking is on here: the sheet names its page').toMatch(/Stak|Lock/)
    else expect(sub, 'staking is off on this registry: the sheet must not name its page').not.toMatch(/Stak|Lock/)
    // the note sits in the closed credentials block: read as text, never opened (the block shows the secret)
    const note = ((await page.locator('[data-testid="qa-creds-note"]').textContent()) || '').replace(/\s+/g, ' ')
    expect(note, 'a lost secret goes to Reset credentials').toContain('Reset credentials')
    expect(note, 'Rotate signing key rotates the DID signing key, never the client secret').not.toContain('Rotate signing key')
    return `staking_enabled ${stakingOn}: "${sub.trim().slice(-90)}"; the note names Reset credentials`
  })

  await steps.run('close-sheet-agent-on-fleet', 'ui:developer', async () => {
    await page.locator('.qa-close').click()
    await expect(page.locator('.qa-success-hero')).toHaveCount(0)
    const card = page.locator('.agent-card').filter({ has: page.locator('.card-name', { hasText: agentName }) })
    await expect(card).toHaveCount(1)
    await a11y(page, 'my-agents-one')
    return 'one card with the agent\'s name'
  })

  await steps.run('agent-page', 'ui:developer', async () => {
    const card = page.locator('.agent-card').filter({ has: page.locator('.card-name', { hasText: agentName }) })
    await card.locator('[data-tour="mya-card"]').click()
    await page.waitForFunction((d) => decodeURIComponent(location.hash).includes(d), did)
    await settle(page)
    await expect(page.getByText(agentName).first()).toBeVisible()
    await a11y(page, 'agent-page')
    return await currentRoute(page)
  })

  await steps.run('decommission', 'ui:developer', async () => {
    await openRoute(page, '/my-agents')
    const card = page.locator('.agent-card').filter({ has: page.locator('.card-name', { hasText: agentName }) })
    await card.locator('.card-btn--danger').click()
    const dialog = page.locator('.modal-box').filter({ hasText: agentName })
    await expect(dialog).toBeVisible()
    await a11y(page, 'decommission-dialog')
    await dialog.locator('.modal-btn--danger').click()
    await toast(page, 'success', /deleted|removed/i)
    await expect(card).toHaveCount(0)
    const r = await api.json('GET', '/api/v1/developers/me/agents', { token: dev.token })
    const list: any[] = Array.isArray(r.body) ? r.body : r.body?.agents || r.body?.items || []
    const still = list.find((a) => a.did === did && a.is_active !== false && a.status !== 'revoked')
    expect(still, 'the API no longer lists the agent as active').toBeFalsy()
    return 'gone from the fleet and from the API\'s active list'
  })
})
