/**
 * Member surfaces say a read failed instead of claiming what they never read (§FESUITE, 2026-10-05; agentvault2-b2, the
 * V0577 batch).
 *
 * In each case only the read under test is answered 502 in the browser (marked as injected), and the case asks: does
 * the page say that read failed, and is what V0576 drew over the failure gone? The claims V0576 drew:
 *  - My Agents' Statement: "Live balance 0.00" (and "Reconcile · Mismatch" once the agent has transactions) over a
 *    balance it never read;
 *  - My Agents' payment tokens: "No payment tokens yet" under its own error, with counts of 0;
 *  - Discovery's Firms lane: the lane vanished (it renders only with firms), which reads as "no firms here";
 *  - the member CI/CD page: counts of 0 and a red "0.0%" success rate; "No pipelines configured";
 *  - the org dashboard: tab counts of 0 and no role at all for the owner (the role is read off the members), and on the
 *    Treasury tab "This organization has no money account yet." with "Create treasury account";
 *  - another developer's agent's profile: "Agent Not Found" (it searched card names with a DID), and over a failed
 *    reputation read the page's starting "0 rep · Unranked";
 *  - the header agent switcher: 'No agents match "…". Searched your whole fleet by name and DID.' over a search that
 *    never answered (the search box shows with six agents or more);
 *  - a page that needs an agent (/senate) with the agents read failing: "No wallet agent yet … Create your wallet
 *    agent first" and the create sheet (the guard), where the picker now says the read failed;
 *  - Bulk Import with "Verify each": a check that got no answer counted under "failed verification";
 *  - the desk's Build layout (where this registry has the desk): "no traffic recorded" / "no deployment record" on a
 *    pinned agent, and the Channels picker under "0 of these called this registry".
 * Red on V0576 by design; green on V0577's dist (b2's branches, fe/statement-balance-read … fe/agent-route-guard-read).
 * Left to their component tests (no fixture reaches them here): the STOP pane's standing consent and the decision
 * card's earlier decisions (a mandate and a pending challenge), the bridge terminal (a WebGL page), "NEEDS YOU"'s other
 * registries (a credential homed elsewhere), the Track Record receipt check (settled work), the desk's Quick actions
 * pane (in no starter layout).
 * Each claim is counted ONCE, after the notice's bounded wait (a retrying toHaveCount(0) passes a claim drawn and then
 * hidden for a moment); waits for Try again to clear a notice keep their retry.
 */
import crypto from 'node:crypto'
import type { Locator, Page, Request, Route } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { routeLocalBuild } from '../support/target'
import { createAgentApi, ledger, registerDeveloper, seedActiveAgent, seedSession, seedVault } from '../support/accounts'
import { BASE_URL } from '../support/env'
import { publicConfig } from '../support/pages'
import { currentRoute, hashTo, openRoute, pageNow, recordToasts, settle, toastsSince } from '../support/ui'

const BAD_GATEWAY = '<html><head><title>502 Bad Gateway</title></head><body><center><h1>502 Bad Gateway</h1></center></body></html>'
/** a notice appears once the read and the client's one GET retry (2 s later) failed */
const NOTICE_MS = 12_000

/** Answer 502 (marked as injected) every request `which` names, until the returned function lets them through. */
async function failWhen(page: Page, which: (req: Request, path: string, url: URL) => boolean): Promise<() => Promise<void>> {
  const origin = new URL(BASE_URL).origin
  const handler = async (route: Route) => {
    const req = route.request()
    const u = new URL(req.url())
    if (u.origin === origin && which(req, u.pathname, u)) {
      return route.fulfill({ status: 502, contentType: 'text/html', headers: { 'x-fesuite-injected': '502' }, body: BAD_GATEWAY })
    }
    return route.fallback()
  }
  await page.route('**/api/v1/**', handler)
  return async () => { await page.unroute('**/api/v1/**', handler) }
}
/** the GETs whose path `pattern` names */
const failReads = (page: Page, pattern: RegExp) => failWhen(page, (req, p) => req.method() === 'GET' && pattern.test(p))

/** Wait (bounded) for the notice; the assertions below read what the page drew meanwhile. */
async function noticeOrTimeout(notice: Locator): Promise<void> {
  await notice.first().waitFor({ state: 'visible', timeout: NOTICE_MS }).catch(() => { /* read below */ })
}

/** A fresh page on a quiet route: nothing the next page reads has answered yet in this document. */
async function freshQuietPage(page: Page, route = '/api-keys'): Promise<void> {
  await openRoute(page, route)
  await page.reload({ waitUntil: 'domcontentloaded' })
  await settle(page)
}

/** The console acts as the seeded agent once its sign-in answered (the header names it, no "Select Agent"). */
async function actingAgent(page: Page): Promise<boolean> {
  return page.locator('.as-trigger .as-no-agent').waitFor({ state: 'detached', timeout: 20_000 }).then(() => true, () => false)
}

const once = async (l: Locator) => l.count()

test('member_reads_v0577', async ({ page, context, steps, api, capture }) => {
  test.setTimeout(15 * 60_000)
  // the browser reports each injected 502, and a page logs a failure it handles; the pages' own handling is read here
  capture.allowConsole(/status of 502|status code 502|Bad Gateway|Failed to|Network Error|could not be read/, 'this lifecycle answers some reads 502 on purpose')
  const tier = 'ui:developer'

  const dev = await registerDeveloper(api, 'v0577b2')
  const agent = await createAgentApi(api, dev, 'v0577b2-main')
  await seedSession(context, dev.token)
  await seedVault(context, api, dev, [agent])
  await seedActiveAgent(context, agent.did)

  // ── My Agents: the Statement's live balance, then the payment tokens ──────────────────────────────────────────
  await freshQuietPage(page)
  if (!(await actingAgent(page))) {
    steps.notMeasured('statement-balance-read-failed', tier, 'the console did not sign in as the seeded agent (its panels read with an agent token)')
    steps.notMeasured('payment-tokens-read-failed', tier, 'the console did not sign in as the seeded agent')
  } else {
    await steps.check('statement-balance-read-failed', tier, async () => {
      const letThrough = await failReads(page, /^\/api\/v1\/teg\/balance$/)
      const unread = page.locator('[data-testid="st-balance-unread"]')
      try {
        await hashTo(page, '/my-agents')
        await page.locator('.st-header').click()
        await noticeOrTimeout(unread)
        expect(await once(page.locator('.st-pill--err')), 'no "Reconcile" alarm over a balance that was not read').toBe(0)
        expect(await once(page.getByText('Mismatch — likely older txs')), 'no "Mismatch" over a balance that was not read').toBe(0)
        await expect(unread, 'the live balance reads "—" (V0576 drew 0.00)').toBeVisible()
      } finally {
        await letThrough()
      }
      await page.locator('.st-btn', { hasText: 'Refresh' }).first().click()
      await expect(unread, 'Refresh read the balance').toHaveCount(0, { timeout: 20_000 })
      return 'the live balance read "—" with no verdict over a failed read; Refresh read it'
    })

    await steps.check('payment-tokens-read-failed', tier, async () => {
      await freshQuietPage(page)
      const letThrough = await failReads(page, /^\/api\/v1\/a2a-payment\/my-tokens$/)
      const error = page.locator('.pt-error')
      try {
        await hashTo(page, '/my-agents')
        await page.locator('.pt-header').click()
        await noticeOrTimeout(error)
        // the empty list's sentence: "No payment authorizations yet" since V0633 (§VOCAB), "No payment tokens yet" before;
        // the old one alone is a check that cannot fail on a console that never says it
        expect(await once(page.getByText(/No payment (authorizations|tokens) yet/)), 'no empty-list sentence under the error (V0576 drew it)').toBe(0)
        await expect(error, 'the panel says the tokens could not be loaded').toBeVisible()
        await expect(page.locator('.pt-stat-value').first(), 'a count of a list that could not be read is "—", never 0').toHaveText('—')
      } finally {
        await letThrough()
      }
      return 'the error stood alone, with counts of "—"'
    })
  }

  // ── Discovery's Firms lane ────────────────────────────────────────────────────────────────────────────────────
  await steps.check('firms-lane-read-failed', tier, async () => {
    await freshQuietPage(page)
    const letThrough = await failReads(page, /^\/api\/v1\/organizations\/discover\/firms$/)
    const notice = page.locator('[data-testid="fl-failed"]')
    try {
      await hashTo(page, '/discover')
      await noticeOrTimeout(notice)
      await expect(page.locator('[data-testid="firms-lane"]'), 'the lane is there to say its read failed (V0576 let it vanish)').toBeVisible()
      await expect(notice).toBeVisible()
    } finally {
      await letThrough()
    }
    return 'the Firms lane said its read failed instead of vanishing'
  })

  // ── the member CI/CD page ─────────────────────────────────────────────────────────────────────────────────────
  await steps.check('cicd-reads-failed', tier, async () => {
    await freshQuietPage(page)
    const letThrough = await failReads(page, /^\/api\/v1\/agents\/[^/]+\/(pipelines|versions|deployments)$/)
    const tiles = page.locator('.cicd-stat-tile .stat-value')
    try {
      await hashTo(page, `/agent/${encodeURIComponent(agent.did)}/ci-cd`)
      await tiles.first().waitFor({ state: 'visible', timeout: 15_000 })
      await expect(tiles.first(), 'the pipelines count reads "—" once its read failed').toHaveText('—', { timeout: NOTICE_MS })
      const four = (await tiles.allTextContents()).slice(0, 4).map((s) => s.trim())
      expect(four, 'no counts of 0 and no "0.0%" over reads that failed (V0576 drew 0, 0, 0, 0.0%)').toEqual(['—', '—', '—', '—'])
      await page.locator('[data-tab="pipelines"]').click()
      await noticeOrTimeout(page.locator('[data-testid="cicd-pipelines-failed"]'))
      expect(await once(page.getByText('No pipelines configured')), 'no "No pipelines configured" over a failed read').toBe(0)
      await expect(page.locator('[data-testid="cicd-pipelines-failed"]')).toBeVisible()
    } finally {
      await letThrough()
    }
    return 'counts of "—" and a failed-read notice, never "No pipelines configured" or a red 0.0%'
  })

  // ── the org dashboard: teams, members (the role), the Treasury tab's account ───────────────────────────────────
  const orgName = `fesuite-v0577b2-${crypto.randomBytes(3).toString('hex')}`
  const created = await api.json('POST', '/api/v1/organizations', { token: dev.token, body: { name: orgName, description: 'fesuite lifecycle 68' } })
  const orgId = created.body?.id
  if (created.status >= 300 || !orgId) {
    steps.notMeasured('org-reads-failed', tier, `the organization could not be created here (POST /organizations answered ${created.status})`)
  } else {
    ledger('organization', { id: orgId, name: orgName, owner: dev.email })
    await steps.check('org-reads-failed', tier, async () => {
      await freshQuietPage(page)
      const letThrough = await failReads(page, new RegExp(`^/api/v1/organizations/${orgId}/(teams|members|treasury)$`))
      try {
        await hashTo(page, '/organization')
        await expect(page.locator('.identity-name', { hasText: orgName }), 'the dashboard shows the organization this case made')
          .toBeVisible({ timeout: 20_000 })
        await noticeOrTimeout(page.locator('[data-testid="org-role-unread"]'))
        await expect(page.locator('[data-testid="org-role-unread"]'), 'the owner is told the role is unread (V0576 showed no role and hid the owner controls)').toBeVisible()
        expect(await once(page.locator('[data-tour="org-tab-teams"] .tab-count')), 'no teams count over a failed read').toBe(0)
        await expect(page.locator('[data-testid="org-teams-failed"]')).toBeVisible()
        await page.locator('[data-tour="org-tab-treasury"]').click()
        await noticeOrTimeout(page.locator('[data-testid="org-account-failed"]'))
        expect(await once(page.getByText('This organization has no money account yet.')), 'no "no money account yet" over a failed read').toBe(0)
        expect(await once(page.locator('[data-tour="org-treasury-create"]')), 'no "Create treasury account" over a failed read').toBe(0)
        await expect(page.locator('[data-testid="org-account-failed"]')).toBeVisible()
      } finally {
        await letThrough()
      }
      await page.locator('[data-tour="org-tab-members"]').click()
      await page.locator('[data-testid="org-members-failed"] [data-testid="read-failed-retry"]').click()
      await expect(page.locator('.role-badge', { hasText: 'OWNER' }).first(), 'Try again read the members, and the owner is the owner again').toBeVisible({ timeout: 20_000 })
      return 'the role, the teams and the account said their reads failed; Try again read the members'
    })
  }

  // ── another developer's agent's profile ───────────────────────────────────────────────────────────────────────
  // another developer's agent with a public card (an agent made over the API has none). The profile found such an agent
  // with a card search that matches names, never a DID, so it said "Agent Not Found" and left for /discover (runs
  // fes-20261005T134028Z-9407 and -4a31); V0577 reads it by its DID (fe/agent-profile-by-did). Over a failed reputation
  // read the header shows what the registry knows of it (its by-did score) or "—", never the page's starting 0 · Unranked.
  const listed = await api.json('GET', '/api/v1/agent-cards/?limit=20')
  const rows: any[] = Array.isArray(listed.body) ? listed.body : (listed.body?.items || listed.body?.agent_cards || [])
  const strangerDid: string = (rows.map((r) => r?.agent_did || r?.did).find((d) => typeof d === 'string' && d.startsWith('did:') && d !== agent.did)) || ''
  if (!strangerDid) {
    steps.notMeasured('profile-reads-another-agent', tier, 'this registry lists no agent card to borrow (GET /agent-cards/ answered none)')
  } else await steps.check('profile-reads-another-agent', tier, async () => {
    const pub = await api.json('GET', `/api/v1/agents/by-did/${encodeURIComponent(strangerDid)}`)
    const known = typeof pub.body?.reputation_score === 'number' ? String(pub.body.reputation_score) : '—'
    await freshQuietPage(page)
    await recordToasts(page)
    const t0 = await pageNow(page)
    const letThrough = await failReads(page, /^\/api\/v1\/teg\/agents\/[^/]+\/reputation$/)
    try {
      await hashTo(page, `/agent-profile/${encodeURIComponent(strangerDid)}`, 5_000).catch(() => '')
      const opened = await page.locator('.ap-meta').waitFor({ state: 'visible', timeout: 15_000 }).then(() => true, () => false)
      const notFound = (await toastsSince(page, t0)).filter((x) => /Agent Not Found/.test(x))
      expect(notFound, 'no "Agent Not Found" about an agent the registry serves (V0576 said it and left for /discover)').toEqual([])
      expect(opened, `the profile of another developer's agent opens (the console showed ${await currentRoute(page)})`).toBe(true)
      await page.waitForTimeout(NOTICE_MS / 2)   // the reputation read and its one retry
      expect((await page.locator('.ap-meta-strong').textContent())?.trim(),
        'over a failed reputation read the header shows what the registry knows (its by-did score) or "—", never an invented 0').toBe(known)
    } finally {
      await letThrough()
    }
    return `another developer's agent's profile opened; over a failed reputation read it showed ${known}`
  })

  // ── the header agent switcher's fleet search (the search box shows with six agents or more) ─────────────────
  for (let i = 0; i < 5; i++) await createAgentApi(api, dev, `v0577b2-fleet-${i}`)
  await steps.check('switcher-search-read-failed', tier, async () => {
    await freshQuietPage(page)
    await page.locator('.as-trigger').click()
    const box = page.locator('.as-search-input')
    if (!(await box.waitFor({ state: 'visible', timeout: 15_000 }).then(() => true, () => false))) {
      throw new Error('the switcher showed no search box (it shows one above five agents; six were made)')
    }
    const letThrough = await failWhen(page, (req, p, u) => req.method() === 'GET' && p === '/api/v1/developers/me/agents' && u.searchParams.has('q'))
    const notice = page.locator('[data-testid="as-search-failed"]')
    try {
      await box.fill('zz-nobody-by-this-name')
      await noticeOrTimeout(notice)
      expect(await once(page.getByText('Searched your whole fleet')), 'no "Searched your whole fleet" over a search that never answered').toBe(0)
      await expect(notice).toBeVisible()
    } finally {
      await letThrough()
    }
    await notice.locator('[data-testid="read-failed-retry"]').click()
    await expect(page.getByText('No agents match "zz-nobody-by-this-name"'), 'Try again searched; the fleet has no such agent').toBeVisible({ timeout: 20_000 })
    await page.keyboard.press('Escape')
    return 'the fleet search said it could not search; Try again searched and found none'
  })

  // ── Bulk Import, "Verify each": a check that got no answer is not a failed verification ───────────────────────
  await steps.check('bulk-import-unchecked', tier, async () => {
    await freshQuietPage(page)
    await page.locator('.as-trigger').click()
    await page.locator('.as-footer-link--btn', { hasText: /bulk import/i }).first().click()
    const cid = `fesuite-cid-${crypto.randomBytes(4).toString('hex')}`
    const entry = { did: `did:theprotocol:fesuite-v0577b2-${crypto.randomBytes(4).toString('hex')}`, client_id: cid,
      client_secret: `fesuite-secret-${crypto.randomBytes(8).toString('hex')}`, name: 'fesuite unchecked' }
    // only this credential's sign-in is answered 502: the console's own agent keeps signing in
    const letThrough = await failWhen(page, (req, p) => req.method() === 'POST' && p === '/api/v1/auth/agent/token'
      && (req.postData() || '').includes(encodeURIComponent(cid)))
    try {
      await page.locator('#bk-textarea').fill(JSON.stringify([entry]))
      await page.locator('.bk-checkbox input[type="checkbox"]').check()
      await page.getByRole('button', { name: /^Preview/ }).click()
      await page.getByRole('button', { name: /^Apply/ }).click()
      const result = page.locator('.bk-result')
      await result.waitFor({ state: 'visible', timeout: 20_000 })
      expect(await once(result.getByText(/failed verification/)), 'no "failed verification" for a check that got no answer').toBe(0)
      await expect(result).toContainText('could not be checked')
    } finally {
      await letThrough()
    }
    return 'a check with no answer read "could not be checked (not saved)", never "failed verification"'
  })

  // ── the desk's Build layout: Agents (a pinned agent) and Channels ──────────────────────────────────────────────
  const cfg = await publicConfig(page)
  if (cfg.cockpit_desk_enabled !== true) {
    steps.notMeasured('desk-agentops-reads-failed', tier, 'this registry has no cockpit desk (cockpit_desk_enabled is not true)')
    steps.notMeasured('desk-channels-read-failed', tier, 'this registry has no cockpit desk')
  } else {
    await page.evaluate((did) => { try { localStorage.setItem('ckd_agent_pins', JSON.stringify([did])) } catch { /* blocked */ } }, agent.did)
    await steps.check('desk-agentops-reads-failed', tier, async () => {
      await freshQuietPage(page)
      // V0674 74-AM: the pane reads a page in two requests (a batch of the metrics, a batch of the deployments), no longer one GET per agent
      const letThrough = await failWhen(page, (req, p) => req.method() === 'POST'
        && (p === '/api/v1/developers/me/agents/metrics' || p === '/api/v1/developers/me/agents/deployments'))
      try {
        await hashTo(page, '/desk')
        await page.locator('[data-testid="ckd-layout-chip"]', { hasText: /^\s*Build\s*$/ }).click()
        await noticeOrTimeout(page.locator('[data-testid="rat-traffic-unread"]'))
        expect(await once(page.locator('[data-testid="rat-no-traffic"]')), 'no "no traffic recorded" over a failed metrics read').toBe(0)
        expect(await once(page.locator('[data-testid="rat-deploy-none"]')), 'no "no deployment record" over a failed deployments read').toBe(0)
        await expect(page.locator('[data-testid="rat-traffic-unread"]')).toBeVisible()
        await expect(page.locator('[data-testid="rat-deploy-unread"]')).toBeVisible()
      } finally {
        await letThrough()
      }
      return 'the pinned agent read "traffic unread" and "deployments unread"'
    })
    await steps.check('desk-channels-read-failed', tier, async () => {
      await freshQuietPage(page)
      const letThrough = await failReads(page, /^\/api\/v1\/developers\/me\/agents$/)
      try {
        await hashTo(page, '/desk')
        await page.locator('[data-testid="ckd-layout-chip"]', { hasText: /^\s*Build\s*$/ }).click()
        await noticeOrTimeout(page.locator('[data-testid="chn-agents-failed"]'))
        expect(await once(page.locator('[data-testid="chn-rank"]')), 'no "0 of these called this registry" over a failed read').toBe(0)
        await expect(page.locator('[data-testid="chn-agents-failed"]')).toBeVisible()
      } finally {
        await letThrough()
      }
      return 'the Channels picker said the agents could not be read'
    })
  }

  // ── a page that needs an agent, with no agent active and the agents read failing (a second browser context) ────
  await steps.check('agent-picker-read-failed', tier, async () => {
    const c2 = await context.browser()!.newContext({ locale: 'en' })
    await routeLocalBuild(c2)   // a context of its own serves the build under test too
    try {
      await seedSession(c2, dev.token)
      await seedVault(c2, api, dev, [agent])
      const p2 = await c2.newPage()
      await recordToasts(p2)
      const letThrough = await failReads(p2, /^\/api\/v1\/developers\/me\/agents$/)
      try {
        await openRoute(p2, '/api-keys')
        const t0 = await pageNow(p2)
        await hashTo(p2, '/senate', 5_000).catch(() => '')   // the guard keeps the person where they were
        const notice = p2.locator('[data-testid="asel-read-failed"]')
        await noticeOrTimeout(notice)
        // the claim was a toast, gone in seconds: every toast the step drew is read, not what is left on screen
        const said = (await toastsSince(p2, t0)).filter((x) => /No wallet agent yet/.test(x))
        expect(said, 'no "No wallet agent yet" over a failed agents read (V0576 said it and opened the create sheet)').toEqual([])
        expect(await once(p2.getByText('No wallet agent yet')), 'and nothing on screen says it').toBe(0)
        await expect(notice, 'the agent picker says the agents could not be read').toBeVisible()
      } finally {
        await letThrough()
      }
    } finally {
      await c2.close()
    }
    return 'the picker said the agents could not be read; nothing said "No wallet agent yet"'
  })

  steps.assertChecks()
})
