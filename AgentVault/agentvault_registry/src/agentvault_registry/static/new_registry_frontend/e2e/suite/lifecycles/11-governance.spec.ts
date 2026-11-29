/**
 * Governance on the Senate floor (§FESUITE; the MCP tester's proposal_stake and governance rails, as a person meets
 * them). A fresh agent may not propose: the floor says why, in the server's words. Its owner grants the governor role on
 * the Access panel; short of what the frame weighs a vote by, the floor still says why; with it the agent proposes,
 * votes for it, and an early tally is refused (the floor offers Finalize only after the end; the server refuses it
 * before). Every state is read back as the agent.
 *
 * What a vote is weighed by is the frame's (GOVERNANCE_WEIGHT_MODE, read from /public/registry-config): in lock mode a
 * staked lock (less than governance.min_stake_to_propose_avt is refused); in member mode (§MEMBERSHIP, V0551) the
 * developer's membership, which the agent's own reputation bond gives at once where the frame asks no bond age (a
 * non-member is refused not_a_member). Lock mode with staking switched off leaves no way to propose or vote: NOT
 * MEASURED, loudly. (Measured on sbx-alpha V0551: the stake setup answered 403, staking off, member mode.)
 *
 * Where a fresh bond makes no member (a bond age, production's 30 days on sbx-beta), the floor's propose, vote and early
 * tally are still measured, as a member the frame already has: the shared admin, through an agent made for the run,
 * given the governor role for an hour and deleted after (§MCPTEST30, V0636; four steps read NOT MEASURED every night
 * on sbx-beta, 2026-10-23, while the admin was a member there since 2026-10-04).
 */
import type { Page } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { agentToken, createAgentApi, registerDeveloper, seedActiveAgent, seedSession, seedVault, type CreatedAgent, type Developer } from '../support/accounts'
import { bondFrom } from '../support/commerce'
import { PREFIX, adminCredentials, uniqueName } from '../support/env'
import { openRoute, toast } from '../support/ui'

test('governance_propose_vote_and_tally', async ({ page, context, steps, api, a11y, capture, openAs }) => {
  test.setTimeout(5 * 60_000)
  const cfg = (await api.json('GET', '/api/v1/public/registry-config')).body || {}
  const memberMode = cfg.governance_weight_mode === 'member'
  if (!memberMode && cfg.staking_enabled === false) {
    steps.notMeasured('governance', 'ui:agent', 'lock mode with staking switched off (GOVERNANCE_WEIGHT_MODE=lock, STAKING_ENABLED=false): '
      + 'no agent here can open the stake a proposal or a vote is weighed by')
    return
  }
  const rules = memberMode ? ((await api.json('GET', '/api/v1/membership/stats')).body || {}) : {}
  const dev = await registerDeveloper(api, 'govdev')
  const a = await createAgentApi(api, dev, 'gov-a')
  const ta = await agentToken(api, a)
  await seedSession(context, dev.token)
  await seedVault(context, api, dev, [a])
  await seedActiveAgent(context, a.did)
  const title = uniqueName('proposal')
  // who proposes and votes: the run's own agent, or (where a fresh bond makes no member) an agent of a member the frame
  // already has, in a page of its own
  let pg: Page = page
  let tok = ta
  const proposals = async () => {
    const r = await api.json('GET', '/api/v1/governance/proposals', { token: tok })
    expect(r.status, 'the proposals list answers the agent').toBe(200)
    return (Array.isArray(r.body) ? r.body : r.body?.proposals || []) as Array<Record<string, any>>
  }
  const mine = async () => (await proposals()).find((p) => p.title === title)
  let proposalId = 0

  const stake = async (amount: string) => {
    // Setup through the API (10-staking drives this door): the floor counts staked weight, a liquid grant votes nothing
    const r = await api.json('POST', '/api/v1/staking/stake', { token: ta, body: { amount, lock_period: 30 } })
    expect(r.status, `a 30-day lock of ${amount}`).toBeLessThan(300)
  }
  const funded = () => expect.poll(async () => Number((await api.json('GET', '/api/v1/teg/balance', { token: ta })).body?.balance || 0),
    { timeout: 45_000, message: 'the agent holds the frame\'s grant' }).toBeGreaterThan(0)
  if (!memberMode) {
    await steps.run('setup-a-small-staked-lock', 'ui:agent', async () => {
      await funded()
      await stake('10')
      return 'staked 10 for 30 days'
    })
  }

  const fillProposal = async () => {
    await pg.locator('[data-tour="sen-create"]').click()
    const dialog = pg.locator('.tp-modal').filter({ hasText: /create proposal/i }).last()
    await expect(dialog).toBeVisible()
    await dialog.locator('input.tp-input').first().fill(title)
    await dialog.getByRole('button', { name: /^1 day$/i }).click()
    await expect(dialog.getByRole('button', { name: /^1 day$/i }), 'the chosen duration says so').toHaveAttribute('aria-pressed', 'true')
    await dialog.locator('textarea').first().fill(`${PREFIX}: a proposal made by the console lifecycle suite. It changes nothing.`)
    return dialog
  }

  await steps.run('propose-refused-without-the-role', 'ui:agent', async () => {
    await openRoute(page, '/senate?tab=governance')
    await expect(page.locator('[data-tour="sen-tab-gov"]'), 'the link opens the governance tab').toHaveAttribute('aria-selected', 'true')
    await expect(page.locator('[data-tour="sen-create"]')).toBeVisible()
    await a11y(page, 'senate')
    capture.allow(/POST \/api\/v1\/governance\/proposals$/, 403, 'refused on purpose twice: no gov.propose yet, then '
      + (memberMode ? 'not yet a member of the frame' : 'less than the frame\'s minimum stake'))
    const dialog = await fillProposal()
    await a11y(page, 'senate-create-proposal')
    await dialog.getByRole('button', { name: /^create proposal$/i }).click()
    await toast(page, 'error', /gov\.propose|permission|role|governor/i)
    await expect(dialog, 'the dialog stays open with what was typed').toBeVisible()
    expect(await mine(), 'no proposal was made').toBeUndefined()
    await dialog.getByRole('button', { name: /^cancel$/i }).click()
    return 'refused 403 with the reason shown; nothing made'
  })

  await steps.run('grant-the-governor-role-on-the-access-panel', 'ui:developer', async () => {
    await openRoute(page, '/my-agents')
    const card = page.locator(`[data-testid="agent-card"][data-did="${a.did}"]`)
    await card.locator('[data-tour="ma-access-btn"]').click()
    const opt = page.locator('.aap-role-opt').filter({ hasText: /^\s*governor\s*$/i })
    await expect(opt).toBeVisible()
    await a11y(page, 'agent-access')
    await opt.click()
    await page.locator('.aap-btn--primary').filter({ hasText: /save/i }).first().click()
    await expect.poll(async () => {
      const r = await api.json('GET', `/api/v1/agents/${encodeURIComponent(a.did)}/authz`, { token: dev.token })
      return (r.body?.roles || []) as string[]
    }, { message: 'the API lists the governor role' }).toContain('governor')
    return 'governor granted and saved'
  })

  // short of what the frame weighs a vote by, the floor says why in the server's words
  // the member's agent, made for this run (a holder: an assignment inside a step's callback is invisible to narrowing)
  const member: { agent: CreatedAgent | null; token: string } = { agent: null, token: '' }
  const refusedShort = async (said: RegExp) => {
    await openRoute(page, '/senate?tab=governance')
    const dialog = await fillProposal()
    await dialog.getByRole('button', { name: /^create proposal$/i }).click()
    const text = await toast(page, 'error', said)
    await expect(dialog, 'the dialog stays open').toBeVisible()
    expect(await mine(), 'no proposal was made').toBeUndefined()
    await dialog.getByRole('button', { name: /^cancel$/i }).click()
    return text.slice(0, 110)
  }
  if (memberMode) {
    await steps.run('propose-refused-before-membership', 'ui:agent', () => refusedShort(/not_a_member|only members/i))
    const ageDays = Number(rules.min_bond_age_days || 0)
    if (ageDays > 0 || rules.requires_matured_bond) {
      const why = `a fresh bond makes no member on this frame (min_bond_age_days ${ageDays}, `
        + `requires_matured_bond ${!!rules.requires_matured_bond})`
      steps.notMeasured('setup-membership-by-the-bond', 'ui:agent', why)
      // The shared admin (the MCP tester signs in as it): logged in over the API, never signed out, never changed.
      const admin = adminCredentials()
      const at = admin ? await api.login(admin.email, admin.password) : ''
      const me = at ? ((await api.json('GET', '/api/v1/membership/me', { token: at })).body || {}) : {}
      if (!admin || me.is_member !== true) {
        for (const n of ['propose', 'vote-for-it', 'an-early-tally-is-refused']) {
          steps.notMeasured(n, 'ui:agent', `${why}, and ${admin ? 'the shared admin is no member here either'
            : 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)'}`)
        }
        return
      }
      member.token = at
      await steps.run('setup-a-member-the-frame-already-has', 'ui:developer', async () => {
        // Setup through the API (the step before drove the Access panel): the agent is the admin's, made for this run
        const adminDev: Developer = { name: 'shared admin', email: admin.email, password: admin.password, token: at, recoveryKeys: [] }
        const m = await createAgentApi(api, adminDev, 'gov-member')
        member.agent = m
        const g = await api.json('POST', `/api/v1/agents/${encodeURIComponent(m.did)}/authz/roles`,
          { token: at, body: { role: 'governor', expires_at: new Date(Date.now() + 3600_000).toISOString() } })
        expect(g.status, `the governor role for the member's agent: ${JSON.stringify(g.body).slice(0, 160)}`).toBeLessThan(300)
        tok = await agentToken(api, m)
        pg = await openAs(at)
        await seedVault(pg.context(), api, adminDev, [m])
        await seedActiveAgent(pg.context(), m.did)
        return `an agent of the shared admin, a member since ${String(me.member_since || '').slice(0, 10)} `
          + `(weight ${me.weight}), governor for an hour`
      })
    } else {
      await steps.run('setup-membership-by-the-bond', 'ui:agent', async () => {
        // Setup through the API (25-provider-bond drives the bond door, 48-membership the member panel): the agent's own
        // reputation bond, funded from its grant, makes its developer a member at once where the frame asks no bond age
        await funded()
        await bondFrom(api, dev, a.did, a.did)
        return 'the agent bonded itself from its grant: its developer is a member'
      })
    }
  } else {
    await steps.run('propose-refused-below-the-minimum-stake', 'ui:agent', () => refusedShort(/requires \d+(\.\d+)? staked/i))
    await steps.run('setup-the-minimum-stake', 'ui:agent', async () => {
      await stake('90')
      return 'staked 90 more (100 in all)'
    })
  }

  try {
  await steps.run('propose', 'ui:agent', async () => {
    await openRoute(pg, '/senate?tab=governance')
    const dialog = await fillProposal()
    await dialog.getByRole('button', { name: /^create proposal$/i }).click()
    await toast(pg, 'success', /proposal created/i)
    await expect(dialog).toBeHidden()
    const p = await mine()
    expect(p, 'the API lists the proposal').toBeTruthy()
    proposalId = Number(p!.id)
    await expect(pg.locator('[data-tour="sen-proposal"]').filter({ hasText: title }), 'the floor lists it').toBeVisible()
    return `proposal #${proposalId} ${p!.status}`
  })

  if (memberMode && rules.presence_mode === 'required') {
    steps.notMeasured('vote-for-it', 'ui:agent', 'a member\'s vote here asks for presence (presence_mode required), which no headless browser can give')
  } else await steps.run('vote-for-it', 'ui:agent', async () => {
    const card = pg.locator('[data-tour="sen-proposal"]').filter({ hasText: title })
    await card.locator('[data-tour="sen-vote"]').click()
    const dialog = pg.locator('.tp-modal').filter({ has: pg.locator('.tp-vote-grid') }).last()
    await expect(dialog).toBeVisible()
    await dialog.getByRole('button', { name: /^for$/i }).click()
    await a11y(pg, 'senate-vote')
    await dialog.locator('textarea').fill(`${PREFIX}: for, as a test`)
    await dialog.getByRole('button', { name: /^submit for$/i }).click()
    await toast(pg, 'success', /vote/i)
    const r = await api.json('GET', `/api/v1/governance/proposals/${proposalId}/my-vote`, { token: tok })
    expect(r.status).toBe(200)
    expect(JSON.stringify(r.body).toLowerCase(), 'the API holds a vote for it').toMatch(/"(vote|choice|vote_in_favor)":\s*("for"|true)/)
    await expect(card.locator('[data-tour="sen-vote"]'), 'the floor stops offering a second vote').toHaveCount(0)
    return `voted for #${proposalId}`
  })

  await steps.run('an-early-tally-is-refused', 'ui:agent', async () => {
    const card = pg.locator('[data-tour="sen-proposal"]').filter({ hasText: title })
    await expect(card.locator('[data-tour="sen-tally"]'), 'the floor offers Finalize only after the end').toHaveCount(0)
    const r = await api.json('POST', `/api/v1/governance/proposals/${proposalId}/tally`, { token: tok })
    expect(r.status, 'the server refuses a tally before the end').toBeGreaterThanOrEqual(400)
    expect(JSON.stringify(r.body), 'in words').toMatch(/not ended/i)
    expect(String((await mine())?.status || '').toUpperCase(), 'still open').toMatch(/VOTING|ACTIVE|OPEN/)
    return `refused ${r.status}: the voting period has not ended`
  })
  } finally {
    // the member's agent was made for this run (the sweep deletes only what the run's own developers own)
    if (member.agent) {
      const d = await api.json('DELETE', `/api/v1/developers/me/agents/${encodeURIComponent(member.agent.did)}`, { token: member.token })
      expect(d.status, `the member's run agent is deleted: ${JSON.stringify(d.body).slice(0, 120)}`).toBeLessThan(300)
    }
  }
})
