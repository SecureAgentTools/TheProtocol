/**
 * Membership on the Senate floor and in Pocket's senate sheet (§MEMBERSHIP phase C's browser pass, at 1440 and 393 px).
 * Where the frame runs governance in member mode (GOVERNANCE_WEIGHT_MODE=member, read from /public/registry-config):
 * a fresh developer reads as not a member with the server's next step; the agent posts its own reputation bond and,
 * once the bond counts (immediately where the frame asks no bond age), the developer reads as a member with weight
 * 1.00 on the panel, the stat card and the vote dialog. The fresh agent holds no `governor` role (gov.vote under IRONKEY
 * enforce), so the floor says it may not vote yet and the owner allows it with two presses: the role is added and every
 * other grant stays as it was (the additive rail, or the whole-set PUT on an image without it). Nothing is voted. The
 * words these pages own carry no reward, yield, APY, share, return or investment, and no page scrolls sideways. A frame
 * in lock mode is NOT MEASURED, loudly.
 */
import type { Page } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { agentToken, createAgentApi, registerDeveloper, seedActiveAgent, seedSession, seedVault, type CreatedAgent, type Developer } from '../support/accounts'
import { bondFrom } from '../support/commerce'
import { PREFIX, adminCredentials } from '../support/env'
import { openRoute, settle } from '../support/ui'
import type { Steps, Tier } from '../support/steps'

const RETIRED = /\b(rewards?|yield|apy|shares?|returns?|investments?)\b/i

async function memberMode(api: { json: (m: string, p: string, o?: any) => Promise<{ status: number; body: any }> }) {
  const r = await api.json('GET', '/api/v1/public/registry-config')
  return r.status === 200 && r.body?.governance_weight_mode === 'member'
}

/** The first proposal card with a vote: its For figure against the ledger's votes_for (points in member mode, power in
 *  lock mode), converted the way the floor must speak it. Undefined when no card carries an id (an older console) or
 *  none has a vote yet: the caller says NOT MEASURED. */
async function cardVsLedger(page: Page, api: { json: (m: string, p: string, o?: any) => Promise<{ status: number; body: any }> },
                            per: number): Promise<{ id: string; ledger: number; want: string; shown: string } | undefined> {
  const cards = page.locator('[data-tour="sen-proposal"][data-id]')
  const n = Math.min(await cards.count(), 12)
  for (let i = 0; i < n; i++) {
    const id = String(await cards.nth(i).getAttribute('data-id'))
    const p = (await api.json('GET', `/api/v1/governance/proposals/${encodeURIComponent(id)}`)).body || {}
    const ledger = Number(p.votes_for)
    if (!(ledger > 0)) continue
    const want = new Intl.NumberFormat('en', { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(ledger / per)
    const shown = (await cards.nth(i).locator('[data-testid="sen-votes-for"]').innerText()).replace(/\s+/g, ' ').trim()
    return { id, ledger, want, shown }
  }
  return undefined
}

/** The first failed card whose proposal stored why it failed (tally_quorum_met, agentvault2-33's 0185) against the reason
 *  the card shows. Undefined when no failed card on the floor carries the stored answer yet. */
async function failedCardVsTally(page: Page, api: { json: (m: string, p: string, o?: any) => Promise<{ status: number; body: any }> }) {
  const cards = page.locator('[data-tour="sen-proposal"][data-id]')
  const n = Math.min(await cards.count(), 20)
  const out: { id: string; want: string; shown: string | null }[] = []
  for (let i = 0; i < n; i++) {
    const id = String(await cards.nth(i).getAttribute('data-id'))
    const p = (await api.json('GET', `/api/v1/governance/proposals/${encodeURIComponent(id)}`)).body || {}
    if (String(p.status || '').toLowerCase() !== 'failed' || typeof p.tally_quorum_met !== 'boolean') continue
    const want = p.tally_quorum_met ? 'majority_against' : 'quorum_not_met'
    const shown = await cards.nth(i).locator('[data-testid="sen-fail-reason"]').evaluateAll((els) => (els.length ? els[0].getAttribute('data-reason') : null))
    out.push({ id, want, shown })
  }
  return out
}

/** The first decided card whose proposal stored the numbers it was decided on (tally_weight_mode, tally_quorum_required;
 *  agentvault2-33's 0185) against its quorum line: the stored figure, in the unit the tally stored. */
async function decidedCardVsTally(page: Page, api: { json: (m: string, p: string, o?: any) => Promise<{ status: number; body: any }> }) {
  const cards = page.locator('[data-tour="sen-proposal"][data-id]')
  const n = Math.min(await cards.count(), 20)
  const per = Number((await api.json('GET', '/api/v1/membership/stats')).body?.points_per_weight) || 100
  const out: { id: string; mode: string; stored: number; want: string; shown: string | null }[] = []
  for (let i = 0; i < n; i++) {
    const id = String(await cards.nth(i).getAttribute('data-id'))
    const p = (await api.json('GET', `/api/v1/governance/proposals/${encodeURIComponent(id)}`)).body || {}
    const mode = p.tally_weight_mode, q = Number(p.tally_quorum_required)
    if ((mode !== 'member' && mode !== 'lock') || !Number.isFinite(q) || p.tally_quorum_required == null) continue
    const want = new Intl.NumberFormat('en', { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(mode === 'member' ? q / per : q)
    const shown = await cards.nth(i).locator('[data-testid="sen-quorum"]').evaluateAll((els) => (els.length ? (els[0] as HTMLElement).innerText.replace(/\s+/g, ' ').trim() : null))
    out.push({ id, mode, stored: q, want, shown })
  }
  return out
}

/** Does the console under test render the board's cancelled-season count at all (626a189e, V0552)? Its compiled board
 *  chunk names the line's test id if and only if it does: asked of the code that is running, never inferred from a
 *  version or from whose build is served. */
async function boardKnowsCancelled(page: Page): Promise<boolean> {
  return page.evaluate(async () => {
    const urls = performance.getEntriesByType('resource').map((e) => e.name).filter((n) => /\/RegistryBoard-[^/]*\.js(\?|$)/.test(n))
    for (const u of urls) {
      try { if ((await (await fetch(u)).text()).includes('board-commons-cancelled')) return true } catch { /* unreadable: not known */ }
    }
    return false
  })
}

/** Does the console under test carry a view at all? Its compiled code names the view's test id if and only if it does
 *  (the federal ballot panel ships with V0557): asked of the scripts this page loaded, never inferred from a version. */
async function consoleKnows(page: Page, testId: string): Promise<boolean> {
  return page.evaluate(async (needle) => {
    const urls = performance.getEntriesByType('resource').map((e) => e.name).filter((n) => /\/assets\/[^/]+\.js(\?|$)/.test(n))
    for (const u of urls) {
      try { if ((await (await fetch(u)).text()).includes(needle)) return true } catch { /* unreadable: not known */ }
    }
    return false
  }, testId)
}

/** The Senate floor's "Total Voters" card reads a whole count (the server's total_voters is an int: "247", never
 *  "247.00"). Undefined on a console whose card carries no test id yet (before V0552). */
async function totalVotersIsACount(page: Page): Promise<{ text: string; ok: boolean } | undefined> {
  const t = await page.locator('[data-testid="sen-total-voters"]').evaluateAll((els) => (els.length ? (els[0] as HTMLElement).innerText.trim() : null))
  if (t === null) return undefined
  return { text: t, ok: /^\d{1,3}(,\d{3})*$/.test(t) }
}

/** The page never scrolls sideways (a 393 px phone shows what a 393 px phone shows). */
async function noSidewaysScroll(page: Page, where: string) {
  const over = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
  expect(over, `${where}: the page is ${over}px wider than the screen`).toBeLessThanOrEqual(1)
}

/** The retired words, in the text these pages own (the panel, the stat card, the dialog), never the app's chrome. */
async function ownWordsClean(page: Page, selectors: string[], where: string) {
  for (const sel of selectors) {
    // one read that never waits: some of these (the vote-permission notice) leave the page, and a waiting read after
    // count() would time out on an element that left on purpose (agentvault2-45's sweep, 2026-10-02)
    const raw = await page.locator(sel).evaluateAll((els) => (els.length ? (els[0] as HTMLElement).innerText : null))
    if (raw === null) continue
    const text = raw.replace(/\s+/g, ' ')
    const hit = text.match(RETIRED)
    expect(hit?.[0] ?? null, `${where}: "${hit?.[0]}" in ${sel}: ${text.slice(0, 160)}`).toBeNull()
  }
}

/** NOT MEASURED is a skip, never a pass. A step returns skip(reason) when the frame holds nothing it can measure, and
 *  `measured` records it the way every other lifecycle does (steps.notMeasured). Until 2026-10-03 these steps returned
 *  the reason as a healthy row's excerpt, so a run counted them as passes. */
const SKIP = Symbol('not measured')
type Skip = { readonly [SKIP]: string }
const skip = (reason: string): Skip => ({ [SKIP]: reason })
async function measured(steps: Steps, name: string, tier: Tier, fn: () => Promise<string | Skip>): Promise<string | null> {
  const out = await steps.run(name, tier, fn)
  if (typeof out === 'string') return out
  // run() has just recorded the step as healthy (the last row of its name): it measured nothing, so the row is a skip
  for (let i = steps.rows.length - 1; i >= 0; i--) {
    const r = steps.rows[i]
    if (r.tool.endsWith(`.${name}`) && r.healthy && !r.skipped) { steps.rows.splice(i, 1); break }
  }
  steps.notMeasured(name, tier, out[SKIP])
  return null
}

test('membership_panel_and_member_weight', async ({ page, context, steps, api, a11y, capture }) => {
  test.setTimeout(4 * 60_000)
  if (!(await memberMode(api))) {
    // production's shape: governance by locked units, so nothing of membership may show or be asked for
    const ldev = await registerDeveloper(api, 'memlock')
    const la = await createAgentApi(api, ldev, 'mem-l')
    await seedSession(context, ldev.token)
    await seedVault(context, api, ldev, [la])
    await seedActiveAgent(context, la.did)
    await steps.run('lock-mode-shows-nothing-of-membership', 'ui:developer', async () => {
      const asked: string[] = []
      page.on('request', (r) => { if (/\/api\/v1\/(membership|commons)(\/|$)/.test(new URL(r.url()).pathname)) asked.push(`${r.method()} ${new URL(r.url()).pathname}`) })
      await openRoute(page, '/senate?tab=governance')
      await expect(page.locator('[data-testid="sen-power-value"]'), 'the floor rendered its stat cards').toBeVisible({ timeout: 20_000 })
      expect(await page.locator('[data-testid="membership-panel"]').count(), 'no membership panel').toBe(0)
      expect(await page.locator('[data-testid="vote-permission"]').count(), 'no vote-permission notice').toBe(0)
      expect(await page.locator('[data-testid="sen-tab-commons"]').count(), 'no commons tab').toBe(0)
      expect(asked, 'no membership or commons read').toEqual([])
      const c = await cardVsLedger(page, api, 1)
      if (c) expect(c.shown, `#${c.id}: lock mode keeps the ledger's figure`).toContain(c.want)
      const tv = await totalVotersIsACount(page)
      if (tv) expect(tv.ok, `"Total Voters" reads a whole count, not "${tv.text}"`).toBe(true)
      return 'lock mode: no membership panel, no vote-permission notice, no commons tab, no membership or commons read'
        + (c ? `; card #${c.id} keeps the ledger's ${c.want}` : '') + (tv ? `; Total Voters "${tv.text}"` : '')
    })
    // production's shape for every proposal decided after migration 0185: the stored record, in power units
    await measured(steps, 'lock-mode-a-decided-card-shows-the-quorum-it-was-decided-on', 'ui:developer', async () => {
      const all = await decidedCardVsTally(page, api)
      if (!all.length) return skip('no decided proposal here stored its numbers yet (migration 0185 ships with the ballots image)')
      for (const d of all) {
        expect(d.mode, `#${d.id}: decided in lock mode here`).toBe('lock')
        expect(d.shown, `#${d.id}: decided on ${d.stored} power, shown as ${d.want}`).toContain(` / ${d.want} `)
      }
      return all.map((d) => `#${d.id}: ${d.stored} power -> "${d.shown}"`).join('; ')
    })
    await measured(steps, 'lock-mode-a-failed-card-says-why-as-its-tally-stored-it', 'ui:developer', async () => {
      const all = await failedCardVsTally(page, api)
      if (!all.length) return skip('no failed proposal here stored why it failed yet (migration 0185 ships with the ballots image)')
      for (const f of all) expect(f.shown, `#${f.id}: the tally stored ${f.want}`).toBe(f.want)
      return all.map((f) => `#${f.id}: ${f.shown}`).join('; ')
    })
    return
  }
  const dev = await registerDeveloper(api, 'memdev')
  const a = await createAgentApi(api, dev, 'mem-a')
  const ta = await agentToken(api, a)
  await seedSession(context, dev.token)
  await seedVault(context, api, dev, [a])
  await seedActiveAgent(context, a.did)
  const panel = page.locator('[data-testid="membership-panel"]')

  await steps.run('a-fresh-developer-reads-as-not-a-member', 'ui:developer', async () => {
    await openRoute(page, '/senate?tab=governance')
    await expect(panel, 'the panel reads the server').toHaveAttribute('data-state', 'ready', { timeout: 20_000 })
    await expect(page.locator('[data-testid="membership-status"]')).toHaveAttribute('data-member', '0')
    const next = page.locator('[data-testid="membership-next"]')
    await expect(next, 'the one next step, from the server\'s code').toHaveAttribute('data-step', 'post_bond')
    await noSidewaysScroll(page, 'senate, not a member')
    await ownWordsClean(page, ['[data-testid="membership-panel"]', '.sn-stat-card'], 'senate, not a member')
    await a11y(page, 'senate-membership')
    return `not a member; next step ${await next.getAttribute('data-step')}`
  })

  await measured(steps, 'the-owner-allows-a-newborn-agent-to-vote', 'ui:developer', async () => {
    const authz = async () => api.json('GET', `/api/v1/agents/${encodeURIComponent(a.did)}/authz`, { token: dev.token })
    const before = await authz()
    if (before.status !== 200) return skip(`the agent's authority could not be read (${before.status})`)
    const notice = page.locator('[data-testid="vote-permission"]')
    if (before.body?.mode !== 'enforce' || (before.body?.effective_permissions || []).includes('gov.vote')) {
      await expect(notice, 'an agent that may vote is told nothing').toHaveCount(0)
      return skip(`this agent may already vote (agent permissions ${before.body?.mode}); the floor says nothing`)
    }
    // an image without the additive role rail answers its POST 404 or 405, and the console falls back to the whole-set
    // PUT; a refusal by the rail itself still fails this step through its outcome below
    const RAIL = /POST \/api\/v1\/agents\/[^/]+\/authz\/roles$/
    capture.allow(RAIL, [404, 405], 'no additive role rail on this image: the console falls back to the whole-set PUT')
    await expect(notice, 'a newborn agent is told it may not vote yet').toHaveAttribute('data-state', /^(grantable|time_boxed)$/, { timeout: 20_000 })
    // read without waiting: the notice LEAVES when the press succeeds, and getAttribute would wait 20 s for it
    const stateNow = () => notice.evaluateAll((els) => (els.length ? els[0].getAttribute('data-state') : null))
    const first = String(await stateNow())
    await ownWordsClean(page, ['[data-testid="vote-permission"]'], 'the vote permission notice')
    // which write the press made, as observed on the wire (a console without the rail never asks it)
    const writes: string[] = []
    page.on('response', (r) => {
      const m = r.request().method(), path = new URL(r.url()).pathname
      if (m !== 'GET' && /\/api\/v1\/agents\/[^/]+\/authz(\/roles)?$/.test(path)) writes.push(`${m} ${path.endsWith('/roles') ? 'roles' : 'authz'} ${r.status()}`)
    })
    await page.locator('[data-testid="vote-permission-allow"]').click()
    const pressedAt = Date.now()
    await page.locator('[data-testid="vote-permission-confirm"]').click()
    const errorLine = page.locator('[data-testid="vote-permission-error"]')
    const outcome = async () => {
      const st = await stateNow()
      if (st === null) return 'allowed'
      const err = await errorLine.evaluateAll((els) => (els.length ? (els[0] as HTMLElement).innerText.trim() : ''))
      return err ? `failed: ${err}` : String(st)
    }
    // every way the press can end ends the wait: allowed, sent to My Agents (panel_only), or a failure with its reason
    // the step judges the outcome, not the speed: a busy sandbox took over 20 s once (four calls on a rail-less image)
    await expect.poll(outcome, { timeout: 45_000, message: 'the press settles' }).toMatch(/^(allowed|panel_only|failed: )/)
    const pressSeconds = ((Date.now() - pressedAt) / 1000).toFixed(1)
    expect(await outcome(), 'the press allowed the agent').toBe('allowed')
    const after = await authz()
    expect(after.body?.effective_permissions || [], 'the agent may vote now').toContain('gov.vote')
    const limits = (b: any) => Object.fromEntries((b?.role_grants || []).map((g: any) => [g.role, g.expires_at ?? null]))
    const was = limits(before.body), now = limits(after.body)
    for (const [role, exp] of Object.entries(was)) expect(now[role], `${role} kept its grant and its time limit`).toBe(exp)
    expect(Object.keys(now).sort(), 'one role added, nothing else').toEqual([...Object.keys(was), 'governor'].sort())
    const path = writes.some((w) => /^POST roles 2/.test(w)) ? 'the additive rail'
      : writes.some((w) => /^PUT authz 2/.test(w)) ? `the whole-set PUT${writes.some((w) => /^POST roles 40[45]/.test(w)) ? ' after the rail answered it is not here' : ''}`
      : `a write not observed (${writes.join(', ') || 'none seen'})`
    return `${first} -> allowed through ${path} in ${pressSeconds} s: governor added, ${Object.keys(was).join(', ')} unchanged; nothing voted`
  })

  let ageDays = 0
  await steps.run('the-agent-posts-its-own-bond', 'ui:agent', async () => {
    await expect.poll(async () => Number((await api.json('GET', '/api/v1/teg/balance', { token: ta })).body?.balance || 0),
      { timeout: 45_000, message: 'the genesis grant reached the agent' }).toBeGreaterThan(0)
    const r = await api.json('POST', '/api/v1/agents/reputation-bond/deposit', { token: ta, body: {} })
    expect(r.status, `the bond: ${JSON.stringify(r.body).slice(0, 200)}`).toBeLessThan(300)
    ageDays = Number((await api.json('GET', '/api/v1/membership/stats')).body?.min_bond_age_days ?? 30)
    return `bond ${r.body?.status} (${r.body?.amount} ${r.body?.currency}); the frame counts a bond after ${ageDays} days`
  })

  if (ageDays > 0) {
    steps.notMeasured('a-member-reads-weight-1', 'ui:developer', `this frame counts a bond only after ${ageDays} days`)
    return
  }

  await steps.run('the-developer-reads-as-a-member-with-weight-1', 'ui:developer', async () => {
    // The floor is still open at this very URL from the first step, and a goto to the URL a page already shows only
    // touches the hash: nothing re-reads /membership/me and the panel keeps its first answer. A fresh document reads it.
    await page.goto('about:blank')
    await openRoute(page, '/senate?tab=governance')
    await expect(panel).toHaveAttribute('data-state', 'ready', { timeout: 20_000 })
    await expect(page.locator('[data-testid="membership-status"]'), 'the bond made a member').toHaveAttribute('data-member', '1')
    await expect(page.locator('[data-testid="membership-weight"]')).toContainText(/1[.,]00/)
    await expect(page.locator('[data-testid="sen-power-value"]'), 'the stat card names the weight').toContainText(/1[.,]00/)
    await noSidewaysScroll(page, 'senate, a member')
    await ownWordsClean(page, ['[data-testid="membership-panel"]', '.sn-stat-card'], 'senate, a member')
    const tv = await totalVotersIsACount(page)
    if (tv) expect(tv.ok, `"Total Voters" reads a whole count, not "${tv.text}"`).toBe(true)
    return 'member, weight 1.00 on the panel and the stat card' + (tv ? `; Total Voters "${tv.text}"` : '')
  })

  await measured(steps, 'proposal-cards-name-member-weights-not-points', 'ui:developer', async () => {
    const per = Number((await api.json('GET', '/api/v1/membership/stats')).body?.points_per_weight) || 100
    const c = await cardVsLedger(page, api, per)
    if (!c) return skip('no proposal card carries an id yet (an older console) or none has a vote')
    expect(c.shown, `#${c.id}: ${c.ledger} points on the ledger read as the weight ${c.want}`).toContain(c.want)
    return `#${c.id}: ${c.ledger} points on the ledger read "${c.shown}" on the card (weight ${c.want})`
  })

  await measured(steps, 'a-decided-card-shows-the-quorum-it-was-decided-on', 'ui:developer', async () => {
    const all = await decidedCardVsTally(page, api)
    if (!all.length) return skip('no decided proposal here stored its numbers yet (migration 0185 ships with the ballots image)')
    for (const d of all) expect(d.shown, `#${d.id}: decided on ${d.stored} (${d.mode}), shown as ${d.want}`).toContain(` / ${d.want} `)
    return all.map((d) => `#${d.id}: ${d.stored} ${d.mode === 'member' ? 'points' : 'power'} -> "${d.shown}"`).join('; ')
  })

  await measured(steps, 'a-failed-card-says-why-as-its-tally-stored-it', 'ui:developer', async () => {
    const all = await failedCardVsTally(page, api)
    if (!all.length) return skip('no failed proposal here stored why it failed yet (migration 0185 ships with the ballots image)')
    for (const f of all) expect(f.shown, `#${f.id}: the tally stored ${f.want}`).toBe(f.want)
    return all.map((f) => `#${f.id}: ${f.shown}`).join('; ')
  })

  await measured(steps, 'the-vote-dialog-names-the-member-weight', 'ui:agent', async () => {
    const vote = page.locator('[data-tour="sen-vote"]').first()
    if (!(await vote.count())) return skip('no proposal open for voting on this frame')
    await vote.click()
    const weight = page.locator('[data-testid="vote-modal-weight"]')
    await expect(weight, 'the dialog shows the member weight, not a lock power').toContainText(/1[.,]00/)
    await ownWordsClean(page, ['.tp-modal'], 'the vote dialog')
    await noSidewaysScroll(page, 'the vote dialog')
    await page.keyboard.press('Escape')
    const cancel = page.locator('.tp-modal').getByRole('button', { name: /^cancel$/i })
    if (await cancel.count()) await cancel.first().click()
    return 'the dialog names weight 1.00; nothing voted'
  })

  // §MEMBERSHIP fixes (V0551): a developer whose deletion is pending is no member, is told so, and gets the way back
  await measured(steps, 'a-member-whose-deletion-is-pending-is-told-to-cancel-it', 'ui:developer', async () => {
    const me = async () => (await api.json('GET', '/api/v1/membership/me', { token: dev.token })).body || {}
    const before = await me()
    if (!before.is_member) return skip('the developer is no member here, so there is no membership to pause')
    const req = await api.json('POST', '/api/v1/account/request-deletion', { token: dev.token,
      body: { password: dev.password, confirmation: 'DELETE MY ACCOUNT', reason: 'fesuite: the membership cooling-off step' } })
    expect(req.status, `the deletion request: ${JSON.stringify(req.body).slice(0, 160)}`).toBeLessThan(300)
    const during = await me()
    if (during.is_member) {
      await api.json('POST', '/api/v1/account/cancel-deletion', { token: dev.token })
      return skip('this registry still counts a member whose deletion is pending (the rule ships with V0551); the deletion was cancelled again')
    }
    expect(during.next_step, 'the server names the step').toBe('cancel_deletion')
    await page.goto('about:blank')
    await openRoute(page, '/senate?tab=governance')
    await expect(panel).toHaveAttribute('data-state', 'ready', { timeout: 20_000 })
    await expect(page.locator('[data-testid="membership-status"]'), 'no member while the deletion is pending').toHaveAttribute('data-member', '0')
    await expect(page.locator('[data-testid="membership-next"]')).toHaveAttribute('data-step', 'cancel_deletion')
    await ownWordsClean(page, ['[data-testid="membership-panel"]'], 'the cancel-deletion step')
    await page.locator('[data-testid="membership-cancel-deletion"]').click()
    await page.waitForFunction(() => location.hash.startsWith('#/settings') && location.hash.includes('tab=security'), null, { timeout: 15_000 })
    // the deletion banner on every page has its own "Cancel deletion" button, which only leads here: the button that
    // cancels is Settings' "Cancel deletion → keep my account"
    const undo = page.getByRole('button', { name: /keep my account/i })
    await expect(undo, 'the link leads to the button that cancels').toBeVisible({ timeout: 15_000 })
    await undo.click()
    await expect.poll(async () => (await me()).is_member, { timeout: 20_000, message: 'cancelling makes a member again' }).toBe(true)
    const after = await me()
    expect(after.member_since, 'from the original start date').toBe(before.member_since)
    await page.goto('about:blank')
    await openRoute(page, '/senate?tab=governance')
    await expect(page.locator('[data-testid="membership-status"]'), 'the floor reads a member again').toHaveAttribute('data-member', '1', { timeout: 20_000 })
    return `pending deletion: no member, step cancel_deletion; the link opened Settings > Security; cancelled there: a member again since ${String(after.member_since).slice(0, 19)}`
  })
})

test('commons_pages_read_the_season', async ({ page, context, steps, api }) => {
  test.setTimeout(3 * 60_000)
  const cfg = (await api.json('GET', '/api/v1/public/registry-config')).body || {}
  const dev = await registerDeveloper(api, 'memcommons')
  const a = await createAgentApi(api, dev, 'mem-c')
  await seedSession(context, dev.token)
  await seedVault(context, api, dev, [a])
  await seedActiveAgent(context, a.did)
  if (cfg.commons_enabled !== true) {
    // production's shape: no commons tab, a commons link shows Governance, and nothing asks the commons routes
    await steps.run('the-commons-is-closed-where-its-switch-is-off', 'ui:developer', async () => {
      const asked: string[] = []
      page.on('request', (r) => { if (/\/api\/v1\/commons(\/|$)/.test(new URL(r.url()).pathname)) asked.push(`${r.method()} ${new URL(r.url()).pathname}`) })
      await openRoute(page, '/senate?tab=commons')
      await expect(page.locator('[data-testid="sen-power-value"]'), 'the floor shows Governance').toBeVisible({ timeout: 20_000 })
      expect(await page.locator('[data-testid="commons-panel"]').count(), 'no commons panel').toBe(0)
      expect(await page.locator('[data-testid="sen-tab-commons"]').count(), 'no commons tab').toBe(0)
      expect(asked, 'no commons read').toEqual([])
      return 'commons off: ?tab=commons shows Governance, no commons tab, no commons read'
    })
    return
  }
  // read-only on purpose: the seasons belong to the sandbox's own season tests (agentvault2-09's tester, 33's gate)
  await steps.run('the-commons-tab-shows-the-season-the-server-holds', 'ui:developer', async () => {
    await openRoute(page, '/senate?tab=commons')
    const cp = page.locator('[data-testid="commons-panel"]')
    await expect(cp, 'the commons settles').toHaveAttribute('data-state', /^(ready|empty|failed|disabled)$/, { timeout: 20_000 })
    const st = String(await cp.getAttribute('data-state'))
    expect(st, 'the commons answered and is on').toMatch(/^(ready|empty)$/)
    if (st === 'empty') return 'commons on, no season yet: the tab says so'
    const card = page.locator('[data-testid="commons-season"]')
    const sid = String(await card.getAttribute('data-season'))
    const s = (await api.json('GET', `/api/v1/commons/seasons/${sid}`, { token: dev.token })).body || {}
    const shown = Number((await page.locator('[data-testid="commons-budget"]').innerText()).replace(/[^\d.]/g, ''))
    expect(shown, `season ${sid}: the budget the server holds`).toBe(Number(s.budget))
    const phase = String(await card.getAttribute('data-phase'))
    if (phase === 'open') {
      await expect(page.locator('[data-testid="commons-not-member"]'), 'a fresh developer is told the ballot is for members').toBeVisible()
      // the form refuses a plain-http link before anything is sent, and nothing is submitted here
      await page.locator('[data-testid="commons-submit-open"]').click()
      const form = page.locator('[data-testid="commons-submit"]')
      await expect(form).toBeVisible()
      await page.locator('[data-testid="commons-submit-title"]').fill('fesuite: a form check, never sent')
      await page.locator('[data-testid="commons-ev-ref-0"]').fill('a reference')
      await page.locator('[data-testid="commons-ev-url-0"]').fill('http://example.org/evidence')
      await expect(page.locator('[data-testid="commons-submit-problem"]'), 'https only').toContainText('https://')
      await expect(page.locator('[data-testid="commons-submit-send"]'), 'nothing can be sent').toBeDisabled()
      await page.locator('[data-testid="commons-ev-url-0"]').fill('https://example.org/evidence')
      await expect(page.locator('[data-testid="commons-submit-send"]'), 'a well-formed form could be sent').toBeEnabled()
      await form.getByRole('button', { name: /^cancel$/i }).first().click()
      await expect(form).toHaveCount(0)
    }
    await ownWordsClean(page, ['[data-testid="commons-panel"]'], 'the commons tab')
    await noSidewaysScroll(page, 'the commons tab')
    return `season ${sid} (${phase}), budget ${shown} as the server holds it${phase === 'open' ? '; not a member: told so; the form refused http and sent nothing' : ''}`
  })
})

/** The federated index's own answer, asked at the address this registry publishes (the page asks the same one). */
async function indexBoard(api: { json: (m: string, p: string, o?: any) => Promise<{ status: number; body: any }> }) {
  const cfg = (await api.json('GET', '/api/v1/public/registry-config')).body || {}
  const dir = String(cfg.directory_url || '').replace(/\/+$/, '')
  if (!dir) return null
  const ask = (cancelled: boolean) => api.json('POST', `${dir}/graphql`, { body: { query:
    `{ status { lastCycleAt } registries { name membership { state mode members } commons { state${cancelled ? ' cancelledRecent' : ''} } } }` } })
  let r = await ask(true)
  // an index older than the cancelled count (board1) refuses the whole query for it: ask again without it
  if (r.status === 200 && (r.body?.errors || []).some((e: any) => /cancelledRecent/.test(String(e?.message)))) r = await ask(false)
  if (r.status !== 200 || r.body?.errors?.length) throw new Error(`the index answered ${r.status}: ${JSON.stringify(r.body?.errors || r.body).slice(0, 200)}`)
  return r.body.data as { status: { lastCycleAt: number | null }; registries: { name: string; membership: any; commons: any }[] }
}

test('registry_board_shows_what_the_index_read', async ({ page, context, steps, api }) => {
  test.setTimeout(3 * 60_000)
  const cfg = (await api.json('GET', '/api/v1/public/registry-config')).body || {}
  const dev = await registerDeveloper(api, 'memboard')
  await seedSession(context, dev.token)
  if (cfg.governance_weight_mode !== 'member' && cfg.commons_enabled !== true) {
    // production's shape: the board names an unreleased feature, so it must not open, not even by URL. A console with
    // the board sends the typed URL where the console starts (the router's requiresRegistryAny); one without it shows
    // its not-found page. The step reports where the URL landed and never guesses which console it met.
    await measured(steps, 'the-board-is-closed-where-its-switches-are-off', 'ui:developer', async () => {
      const asked: string[] = []
      page.on('request', (r) => { if (/\/directory\/graphql$/.test(new URL(r.url()).pathname)) asked.push(r.url()) })
      await openRoute(page, '/registries')
      await page.waitForFunction(() => !location.hash.startsWith('#/registries'), null, { timeout: 10_000 }).catch(() => {})
      const hash = await page.evaluate(() => location.hash)
      expect(await page.locator('[data-testid="registry-board"]').count(), `nothing of the board (the URL is at ${hash})`).toBe(0)
      expect(asked, 'the index is not asked').toEqual([])
      if (hash.startsWith('#/registries')) return skip(`the URL stayed at ${hash} with no board shown (a console without the board shows its not-found page there)`)
      return `both switches off: /registries landed on ${hash}, nothing of the board shown, the index not asked`
    })
    return
  }

  await measured(steps, 'the-board-lists-every-registry-with-the-figures-the-index-read', 'ui:developer', async () => {
    let idx = await indexBoard(api)
    if (!idx) return skip('this registry names no federated index')
    await openRoute(page, '/registries')
    const board = page.locator('[data-testid="registry-board"]')
    if (!(await board.count())) return skip('this console has no registry board (it ships with V0551)')
    await expect(board, 'the board settles').toHaveAttribute('data-state', /^(ready|failed|no-index|off)$/, { timeout: 30_000 })
    // a cycle of the index that ended while the page read it would make two honest answers differ: read again
    const again = await indexBoard(api)
    if (again && again.status.lastCycleAt !== idx.status.lastCycleAt) {
      idx = again
      await page.goto('about:blank')
      await openRoute(page, '/registries')
      await expect(board).toHaveAttribute('data-state', /^(ready|failed|no-index|off)$/, { timeout: 30_000 })
    }
    expect(await board.getAttribute('data-state'), 'the board read the index').toBe('ready')
    const names = await page.locator('[data-testid="board-row"]').evaluateAll((els) => els.map((e) => e.getAttribute('data-name')))
    const knowsCancelled = await boardKnowsCancelled(page)
    let cancelledUnshown = 0
    expect([...names].sort(), 'every registry the index reads is listed, and no other').toEqual(idx.registries.map((r) => r.name).sort())
    let ok = 0
    for (const r of idx.registries) {
      const row = page.locator(`[data-testid="board-row"][data-name="${r.name.replace(/"/g, '\\"')}"]`)
      const members = row.locator('[data-testid="board-members"]')
      const m = r.membership
      const want = !m ? 'unchecked' : m.state === 'absent' ? 'absent' : m.state === 'ok' ? 'ok' : null
      if (want) expect(await members.getAttribute('data-kind'), `${r.name}: the members figure as the index read it`).toBe(want)
      if (m?.state === 'ok') {
        ok += 1
        await expect(members.locator('.rb-big'), `${r.name}: the member count`).toHaveText(new Intl.NumberFormat('en').format(m.members))
        await expect(members, `${r.name}: what decides its votes`).toContainText(m.mode === 'member' ? /one per member/i : /locked units/i)
      }
      const c = r.commons
      const cwant = !c ? 'unchecked' : c.state === 'absent' ? 'absent' : null
      if (cwant) expect(await row.locator('[data-testid="board-commons"]').getAttribute('data-kind'), `${r.name}: the commons as the index read it`).toBe(cwant)
      // the cancelled seasons the index left out are counted on the page, never silently gone
      const cancelledLine = row.locator('[data-testid="board-commons-cancelled"]')
      if (c?.state === 'ok' && Number(c.cancelledRecent) > 0) {
        if (knowsCancelled) await expect(cancelledLine, `${r.name}: the cancelled seasons counted`).toContainText(new Intl.NumberFormat('en').format(Number(c.cancelledRecent)))
        else cancelledUnshown += 1
      } else if (c?.state === 'ok') {
        expect(await cancelledLine.count(), `${r.name}: no cancelled line where none were cancelled`).toBe(0)
      }
    }
    await ownWordsClean(page, ['[data-testid="registry-board"]'], 'the registry board')
    await noSidewaysScroll(page, 'the registry board')
    return `${names.length} registries as the index read them; ${ok} with membership figures`
      + (cancelledUnshown ? `; NOT MEASURED for ${cancelledUnshown}: this console does not show the cancelled-season count (it ships with V0552)` : '')
  })
})

/** The open ballot list (GET /governance/federation-ballots) as the floor received it: this registry's ballot id and
 *  each host's open ballot proposals ('self' is this registry). */
interface OpenBallots {
  registry_id?: string
  hosts?: { host: string; name: string; proposals?: { id: string | number }[]; error?: string | null }[]
}

test('federal_ballots_as_the_host_holds_them', async ({ page, context, steps, api, capture }) => {
  // §MEMBERSHIP D2 on the Senate floor (agentvault2-09's V0557 view). Where the frame decides federation proposals by one
  // signed ballot per registry (federation_ballot_mode in /public/registry-config): every hosted ballot panel shows the
  // ballots as the host holds them, the ballot proposals other registries host are listed, and a cold arrival reads the
  // open ballot list even when the config answers after the router stopped waiting for it (4 s, whenFrameManifest);
  // with the open list unreadable, the floor offers no door it cannot know is right. Where the switch is off (production), no open list is read and only a proposal that is itself
  // decided by ballots shows a panel. Nothing is cast, opened or counted.
  test.setTimeout(5 * 60_000)
  const ballotsOn = (await api.json('GET', '/api/v1/public/registry-config')).body?.federation_ballot_mode === true
  const dev = await registerDeveloper(api, 'memballot')
  const a = await createAgentApi(api, dev, 'mem-b')
  const ta = await agentToken(api, a)
  await seedSession(context, dev.token)
  await seedVault(context, api, dev, [a])
  await seedActiveAgent(context, a.did)

  // what the floor asked for, and when the registry's config answered, in ms from the arrival
  let t0 = Date.now()
  const seen: { ms: number; what: string }[] = []
  const got: { open: OpenBallots | null } = { open: null }   // the open list as the page received it
  const kindOf = (url: string): string | null => {
    const p = new URL(url).pathname
    if (/\/public\/registry-config$/.test(p)) return 'config'
    if (/\/governance\/federation-ballots$/.test(p)) return 'open list'
    if (/\/governance\/federation\/proposals\/[^/]+\/ballots$/.test(p)) return 'ballots'
    if (/\/governance\/federation\/proposals$/.test(p)) return 'federation proposals'
    if (/\/governance\/proposals$/.test(p)) return 'floor mounted'   // only the floor reads these, from its onMounted
    return null
  }
  page.on('request', (r) => { const k = kindOf(r.url()); if (k && k !== 'config') seen.push({ ms: Date.now() - t0, what: k }) })
  page.on('response', async (r) => {
    const k = kindOf(r.url())
    if (k === 'config') seen.push({ ms: Date.now() - t0, what: 'config answered' })
    if (k === 'open list' && r.ok()) { try { got.open = await r.json() } catch { /* a body the page never read */ } }
  })
  const first = (k: string) => seen.find((s) => s.what === k)?.ms ?? null
  const reads = (k: string) => seen.filter((s) => s.what === k).length
  const order = () => {
    const out: string[] = []
    for (const s of seen) if (!out.length || !out[out.length - 1].startsWith(`${s.what} `)) out.push(`${s.what} +${s.ms} ms`)
    return out.join(', ') || 'nothing'
  }

  /** Arrive at the floor's federation tab by link, as a fresh page load (a goto to the URL already shown would only
   *  change the hash). `hold` answers one route late, or with a status, for this arrival only. */
  const arrive = async (hold?: { pattern: string; delayMs?: number; status?: number }) => {
    await page.goto('about:blank')
    seen.length = 0
    got.open = null
    if (hold) {
      await page.route(hold.pattern, async (route) => {
        if (hold.status) return route.fulfill({ status: hold.status, contentType: 'application/json', body: '{"detail":"held back by the browser pass"}' })
        await new Promise((r) => setTimeout(r, hold.delayMs || 0))
        return route.continue()
      })
    }
    try {
      t0 = Date.now()
      await openRoute(page, '/senate?tab=federation')
      await expect.poll(() => reads('federation proposals'), { timeout: 20_000,
        message: `the floor asked for its federation proposals (${order()})` }).toBeGreaterThan(0)
      await settle(page)
      // the tab is drawn once its own reads are done (the open list's included: a failed read is retried once, 2 s
      // later, and the quiet between the two is not the end)
      await expect(page.locator('.sn-tab-content .sn-loader'), `the Federation tab finished loading (${order()})`).toHaveCount(0, { timeout: 20_000 })
      await expect(page.locator('.sn-tab-content .sn-stats').first(), `the Federation tab drew its counts (${order()})`).toBeVisible({ timeout: 20_000 })
    } finally {
      if (hold) await page.unroute(hold.pattern)
    }
  }
  const CONFIG = '**/api/v1/public/registry-config*'
  const OPEN_LIST = '**/api/v1/governance/federation-ballots*'
  const panelIds = async (sel: string) =>
    (await page.locator(sel).evaluateAll((els) => els.map((e) => String(e.getAttribute('data-proposal'))))).sort()
  const panel = (id: string) => page.locator(`[data-testid="fed-ballot-panel"][data-proposal="${id}"]`)
  // one read that never waits: the step is absent once a proposal is decided
  const stepOf = (id: string) => panel(id).locator('[data-testid="fed-ballot-mine"]')
    .evaluateAll((els) => (els.length ? els[0].getAttribute('data-step') : null))
  const listed = async () => {
    const r = await api.json('GET', '/api/v1/governance/federation/proposals', { token: ta })
    expect(r.status, `the frame's federation proposals: ${JSON.stringify(r.body).slice(0, 160)}`).toBe(200)
    return (Array.isArray(r.body) ? r.body : []) as { id: string | number; status?: string; ballot_mode?: boolean }[]
  }
  const isVoting = (p: { status?: string }) => String(p.status || '').toUpperCase() === 'VOTING'

  if (!ballotsOn) {
    // production's shape: federation proposals decided by agents' votes, so no ballot list is read
    await steps.run('federal-ballots-are-closed-where-the-switch-is-off', 'ui:developer', async () => {
      await arrive()
      expect(reads('open list'), `no open ballot list is read where the switch is off (${order()})`).toBe(0)
      const want = (await listed()).filter((p) => p.ballot_mode === true).map((p) => String(p.id)).sort()
      expect(await panelIds('[data-testid="fed-ballot-panel"]'), 'a ballot panel only on a proposal decided by ballots').toEqual(want)
      expect(await page.locator('[data-testid="fed-ballots-at-peers"]').count(), 'no section for other registries').toBe(0)
      return `federal ballots off: no open ballot list read, ${want.length} panel(s) for ${want.length} proposal(s) decided by ballots (${order()})`
    })
    return
  }

  // The host's state of each proposal here that is decided by ballots, read just before and just after the page reads
  // it. Ballots are only ever added and a status only moves on, so where the two reads agree the page must show exactly
  // that; where they differ, another session moved the proposal while it was measured (09's tester casts and counts on
  // this sandbox), and that proposal is NOT MEASURED.
  type BallotDoc = { status?: string; ballots?: { registry_id: string; choice: string; envelope?: { kid?: string } }[]; ballot_summary?: any }
  type HostRead = { status: number; doc: BallotDoc }
  const hostState = async () => {
    const list = await listed()
    const docs = new Map<string, HostRead>()
    for (const p of list.filter((x) => x.ballot_mode === true).slice(0, 12)) {
      const r = await api.json('GET', `/api/v1/governance/federation/proposals/${encodeURIComponent(String(p.id))}/ballots`, { token: dev.token })
      docs.set(String(p.id), { status: r.status, doc: r.body || {} })
    }
    return { list, docs }
  }
  const stateKey = (h: HostRead | undefined) => (!h ? 'unread' : JSON.stringify({ http: h.status, status: String(h.doc.status || '').toUpperCase(),
    ballots: (h.doc.ballots || []).map((b) => `${b.registry_id}=${b.choice}`).sort(), summary: h.doc.ballot_summary ?? null }))
  type Listed = Awaited<ReturnType<typeof listed>>
  const ballotIds = (list: Listed) => list.filter((p) => p.ballot_mode === true).map((p) => String(p.id))
  const votingIds = (list: Listed) => list.filter((p) => p.ballot_mode === true && isVoting(p)).map((p) => String(p.id))
  const inBoth = (a: string[], b: string[]) => a.filter((x) => b.includes(x))

  // §MCPTEST30 (V0636): where this frame hosts no ballot proposal still voting, the hosted panel and the door the floor
  // must hold back have nothing to show (two steps NOT MEASURED every night on sbx-alpha; sbx-beta's list of proposals
  // open at other registries read none there either). The suite then hosts one of its own: a standard proposal of no
  // change, passed by members (an agent of the shared admin made for the run and deleted once it is raised, and where a
  // fresh bond makes a member at once, one run member more for the quorum), raised by the admin for two days, so the
  // peer's run the next night finds it open too. Nothing is cast in it and nothing counts it: it closes unvoted. The
  // federation suite moves only its own proposals ("federation suite:" titles).
  if (!votingIds(await listed()).length) {
    await measured(steps, 'setup-a-ballot-proposal-hosted-here', 'ui:developer', async () => {
      const admin = adminCredentials()
      if (!admin) return skip('no admin credentials were given to this run (FESUITE_ADMIN_EMAIL): only a frame admin raises a proposal to the federation')
      // the shared admin (the MCP tester signs in as it): logged in over the API, never signed out, never changed
      const at = await api.login(admin.email, admin.password)
      const me = (await api.json('GET', '/api/v1/membership/me', { token: at })).body || {}
      if (me.is_member !== true) return skip('the shared admin is no member here, and only members pass the proposal a ballot proposal is raised from')
      const adminDev: Developer = { name: 'shared admin', email: admin.email, password: admin.password, token: at, recoveryKeys: [] }
      const governor = async (owner: Developer, ag: CreatedAgent) => {
        const g = await api.json('POST', `/api/v1/agents/${encodeURIComponent(ag.did)}/authz/roles`,
          { token: owner.token, body: { role: 'governor', expires_at: new Date(Date.now() + 3600_000).toISOString() } })
        expect(g.status, `the governor role for a voter: ${JSON.stringify(g.body).slice(0, 120)}`).toBeLessThan(300)
        return agentToken(api, ag)
      }
      const host = await createAgentApi(api, adminDev, 'ballot-host')
      try {
        const tHost = await governor(adminDev, host)
        const voters = [tHost]
        const rules = (await api.json('GET', '/api/v1/membership/stats')).body || {}
        if (!Number(rules.min_bond_age_days || 0) && !rules.requires_matured_bond) {
          const d2 = await registerDeveloper(api, 'memballot-v')
          const a2 = await createAgentApi(api, d2, 'mem-v')
          const t2 = await governor(d2, a2)
          await expect.poll(async () => Number((await api.json('GET', '/api/v1/teg/balance', { token: t2 })).body?.balance || 0),
            { timeout: 45_000, message: 'the run member holds the frame\'s grant' }).toBeGreaterThan(0)
          await bondFrom(api, d2, a2.did, a2.did)
          voters.push(t2)
        }
        const made = await api.json('POST', '/api/v1/governance/proposals', { token: tHost, body: {
          title: `${PREFIX}: a ballot proposal the console suite hosts (it changes nothing)`,
          description: 'Opened by the console lifecycle suite so the Senate floor has a hosted ballot proposal to show. '
            + 'It changes nothing and nobody is asked to cast in it.',
          duration_seconds: 10, proposal_type: 'standard' } })
        expect(made.status, `the members' proposal: ${JSON.stringify(made.body).slice(0, 160)}`).toBeLessThan(300)
        const pid = Number(made.body?.id ?? made.body?.proposal_id)
        for (const t of voters) {
          const v = await api.json('POST', `/api/v1/governance/proposals/${pid}/vote`,
            { token: t, body: { vote_in_favor: true, reason: `${PREFIX}: for, so the suite's proposal can be raised` } })
          expect(v.status, `a member's vote for #${pid}: ${JSON.stringify(v.body).slice(0, 160)}`).toBeLessThan(300)
        }
        await new Promise((r) => setTimeout(r, 12_000))   // the ten-second window closes
        const tally = await api.json('POST', `/api/v1/governance/proposals/${pid}/tally`, { token: tHost })
        expect(tally.status, `the tally of #${pid}: ${JSON.stringify(tally.body).slice(0, 160)}`).toBe(200)
        if (String(tally.body?.status || '').toUpperCase() !== 'PASSED') {
          return skip(`the suite's proposal #${pid} did not pass (${JSON.stringify(tally.body).slice(0, 160)}): nothing to raise`)
        }
        const up = await api.json('POST', '/api/v1/governance/federation/propose',
          { token: at, body: { local_proposal_id: pid, duration_seconds: 172800 } })
        expect(up.status, `the admin raises #${pid}: ${JSON.stringify(up.body).slice(0, 160)}`).toBe(201)
        expect(up.body?.ballot_mode, 'raised as a proposal registries decide by ballot').toBe(true)
        return `#${pid} passed by ${voters.length} member(s), raised as ${String(up.body?.id ?? up.body?.proposal_id).slice(0, 8)} for two days`
      } finally {
        const d = await api.json('DELETE', `/api/v1/developers/me/agents/${encodeURIComponent(host.did)}`, { token: at })
        expect(d.status, `the admin's run agent is deleted: ${JSON.stringify(d.body).slice(0, 120)}`).toBeLessThan(300)
      }
    })
  }

  let viewHere = true
  let before: Awaited<ReturnType<typeof hostState>> = { list: [], docs: new Map() }
  await measured(steps, 'the-floor-reads-the-open-ballots-on-arrival', 'ui:developer', async () => {
    before = await hostState()
    await arrive()
    viewHere = await consoleKnows(page, 'fed-ballot-panel')
    if (!viewHere) {
      // a "no" from the probe counts only once it says "yes" to a test id this floor has carried since V0552
      expect(await consoleKnows(page, 'sen-total-voters'), 'the probe finds a test id the floor is known to carry').toBe(true)
      return skip(`this console has no federal ballot view (it ships with V0557); the floor's reads: ${order()}`)
    }
    expect(reads('open list'), `the open ballot list was read (${order()})`).toBeGreaterThan(0)
    expect(got.open, `the open ballot list answered (${order()})`).not.toBeNull()
    return order()
  })
  if (!viewHere) return
  const after = await hostState()
  const open: OpenBallots = got.open || {}
  const me = String(open.registry_id || '')

  await measured(steps, 'each-hosted-ballot-panel-shows-the-ballots-the-host-holds', 'ui:developer', async () => {
    const hosted = await panelIds('[data-testid="fed-ballot-panel"][data-hosted="1"]')
    const steady = inBoth(ballotIds(before.list), ballotIds(after.list))
    const ever = [...new Set([...ballotIds(before.list), ...ballotIds(after.list)])]
    for (const id of steady) expect(hosted, `#${id} is decided by ballots here, so it has a panel`).toContain(id)
    for (const id of hosted) expect(ever, `#${id} has a panel, so registries decide it by ballot`).toContain(id)
    if (!hosted.length) return skip(`no proposal here is decided by ballots (${after.list.length} federation proposal(s) listed)`)
    const lines: string[] = [], moved: string[] = [], unread: string[] = []
    for (const id of hosted.slice(0, 6)) {
      const h = after.docs.get(id)
      if (!h) { unread.push(id.slice(0, 8)); continue }   // beyond the reads' cap
      expect(h.status, `#${id}: the host's ballots: ${JSON.stringify(h.doc).slice(0, 160)}`).toBe(200)
      if (stateKey(before.docs.get(id)) !== stateKey(h)) { moved.push(id.slice(0, 8)); continue }
      const doc = h.doc
      const held = Array.isArray(doc.ballots) ? doc.ballots : []
      const want = Object.fromEntries(held.map((b) => [String(b.registry_id), String(b.choice)]))
      const sum = panel(id).locator('[data-testid="fed-ballot-summary"]')
      // the panel reads the ballots after it renders; its count is the host's once it has read them
      await expect(sum, `#${id}: the panel counted the host's ballots`).toHaveAttribute('data-cast', String(held.length), { timeout: 15_000 })
      const shown = Object.fromEntries(await panel(id).locator('[data-testid="fed-ballot"]').evaluateAll((els) =>
        els.map((e) => [String(e.getAttribute('data-registry')), String(e.getAttribute('data-choice'))])))
      expect(shown, `#${id}: every ballot as the host holds it`).toEqual(want)
      const st = String(doc.status || '').toUpperCase()
      expect(await sum.getAttribute('data-status'), `#${id}: the status`).toBe(st)
      const bs = doc.ballot_summary || null
      if (bs && typeof bs.eligible === 'number') expect(await sum.getAttribute('data-eligible'), `#${id}: the eligible registries`).toBe(String(bs.eligible))
      if (st !== 'VOTING' && bs) {
        // decided: each of the three conditions as the host counted it
        for (const [cond, key] of [['two_thirds', 'two_thirds_met'], ['participation', 'participation_met'], ['multi_registry', 'multi_registry_met']] as const) {
          const met = await panel(id).locator(`[data-testid="fed-ballot-cond"][data-cond="${cond}"]`)
            .evaluateAll((els) => (els.length ? els[0].classList.contains('fbp-cond--met') : null))
          expect(met, `#${id}: "${cond}" as the host counted it`).toBe(bs[key] === true)
        }
      }
      for (const b of held) {
        const kid = b.envelope?.kid
        if (!kid) continue
        const sig = await panel(id).locator(`[data-testid="fed-ballot"][data-registry="${b.registry_id}"] .fbp-sig`).innerText()
        expect(sig, `#${id}: ${b.registry_id}'s ballot names the key that signed it`).toContain(kid)
      }
      const by = (await page.locator('.sn-proposal-card', { has: panel(id) }).locator('.sn-fed-origin strong').first().innerText()).trim()
      expect(by !== '' && !/^(origin|unknown)$/i.test(by), `#${id}: "Elevated by" names a registry, not "${by}"`).toBe(true)
      const step = await stepOf(id)
      if (st !== 'VOTING') expect(step, `#${id}: no next step once decided`).toBeNull()
      else {
        expect(step, `#${id}: the open list named this registry (${me || 'no id'}), so its part is known`).not.toBe('unknown')
        if (me && me in want) expect(step, `#${id}: this registry has cast here`).toBe('cast')
      }
      lines.push(`#${id.slice(0, 8)} ${st}: ${held.length} ballot(s) (${held.map((b) => `${b.registry_id.split('/').pop()} ${b.choice}`).join(', ') || 'none'}), elevated by ${by}${step ? `, step ${step}` : ''}`)
    }
    const notes = (moved.length ? `; NOT MEASURED, moved while measured: ${moved.join(', ')}` : '')
      + (unread.length ? `; not read (beyond 12 proposals): ${unread.join(', ')}` : '')
    if (!lines.length) return skip(`no hosted ballot proposal held still while it was measured${notes}`)
    return lines.join('; ') + notes
  })

  await measured(steps, 'the-ballot-proposals-other-registries-host-are-listed', 'ui:developer', async () => {
    const peers = (open.hosts || []).filter((h) => h.host !== 'self')
    const want = peers.flatMap((h) => (h.proposals || []).map((p) => `${h.name}/${p.id}`)).sort()
    const shown = (await page.locator('[data-testid="fed-peer-proposal"]').evaluateAll((els) =>
      els.map((e) => `${e.getAttribute('data-host')}/${e.getAttribute('data-proposal')}`))).sort()
    expect(shown, 'every ballot proposal open at another registry, as the open list names it').toEqual(want)
    const unreadable = peers.filter((h) => !!h.error).map((h) => h.name)
    expect(await page.locator('[data-testid="fed-peer-unreadable"]').count(),
      `a line for each peer whose open ballots could not be read (${unreadable.join(', ') || 'none'})`).toBe(unreadable.length)
    if (!want.length) {
      return skip(`no ballot proposal is open at another registry (${peers.length} peer(s) read${unreadable.length ? `, ${unreadable.length} unreadable` : ''}); the floor lists none`)
    }
    return `${want.length} open at other registries: ${want.join(', ')}`
  })

  await measured(steps, 'with-the-config-late-the-floor-still-reads-the-open-ballots', 'ui:developer', async () => {
    const pre = await listed()
    // the router waits up to 4 s for the config before it routes (whenFrameManifest): only a config slower than that can
    // reach the floor after it mounted
    await arrive({ pattern: CONFIG, delayMs: 6_000 })
    const post = await listed()
    const mounted = first('floor mounted'), answered = first('config answered')
    expect(answered, `the config answered (${order()})`).not.toBeNull()
    if (mounted === null || mounted >= (answered as number)) {
      return skip(`the floor mounted at ${mounted === null ? 'an unseen time' : `+${mounted} ms`}, after the config answered at +${answered} ms: a late config raced nothing (${order()})`)
    }
    expect(reads('open list'), `the open ballot list was read once the late config said ballot mode (${order()})`).toBeGreaterThan(0)
    for (const id of inBoth(votingIds(pre), votingIds(post)).slice(0, 4)) {
      expect(await stepOf(id), `#${id}: this registry's part is read, not guessed`).not.toBe('unknown')
    }
    return order()
  })

  await measured(steps, 'with-the-open-list-unreadable-the-floor-offers-no-door', 'ui:developer', async () => {
    const pre = await listed()
    if (!votingIds(pre).length) return skip('no ballot proposal here is open, so there is no next step to hold back')
    // a 404 takes the floor's own path for an unreadable list (the read fails and the floor names no registry); a 5xx
    // would take the same path after one retry, but no page may answer a 5xx and pass
    capture.allow(/GET \/api\/v1\/governance\/federation-ballots$/, 404, 'the browser pass answers the open ballot list 404 on purpose')
    await arrive({ pattern: OPEN_LIST, status: 404 })
    expect(reads('open list'), `the floor asked for the open list, and got the 404 (${order()})`).toBeGreaterThan(0)
    const voting = inBoth(votingIds(pre), votingIds(await listed()))
    if (!voting.length) return skip(`the open ballot proposal(s) closed while measured (${votingIds(pre).join(', ')})`)
    for (const id of voting.slice(0, 4)) {
      expect(await stepOf(id), `#${id}: with the open list unread, this registry's part is unknown, not guessed`).toBe('unknown')
      const doors = await panel(id).locator('[data-testid="fed-ballot-cast"], [data-testid="fed-ballot-open-vote"]').count()
      expect(doors, `#${id}: no door to cast a ballot or open a members' vote`).toBe(0)
    }
    return `${voting.length} open ballot proposal(s) (${voting.map((x) => x.slice(0, 8)).join(', ')}): this registry's part unknown and no door while the open list answers 404`
  })
})

test.describe('on a phone', () => {
  test.use({ viewport: { width: 393, height: 852 } })

  test('membership_sheet_on_the_phone @phone-only', async ({ page, context, steps, api }) => {
    test.setTimeout(3 * 60_000)
    if (!(await memberMode(api))) {
      steps.notMeasured('membership-sheet', 'ui:developer', 'this frame runs governance in lock mode (governance_weight_mode is not member)')
      return
    }
    const dev = await registerDeveloper(api, 'memphone')
    const a = await createAgentApi(api, dev, 'mem-p')
    await seedSession(context, dev.token)
    await seedVault(context, api, dev, [a])
    await seedActiveAgent(context, a.did)

    await steps.run('the-senate-sheet-shows-the-membership', 'ui:developer', async () => {
      await openRoute(page, '/pocket/home?sheet=senate')
      const panel = page.locator('[data-testid="membership-panel"]')
      await expect(panel, 'the compact panel in the sheet').toHaveAttribute('data-state', 'ready', { timeout: 20_000 })
      await expect(page.locator('[data-testid="membership-status"]')).toHaveAttribute('data-member', '0')
      await noSidewaysScroll(page, 'pocket senate sheet')
      await ownWordsClean(page, ['[data-testid="membership-panel"]'], 'pocket senate sheet')
      const box = await panel.boundingBox()
      expect(box && box.width <= 393, `the panel fits a 393 px screen (${box?.width}px)`).toBe(true)
      const notice = page.locator('[data-testid="vote-permission"]')
      if (await notice.count()) {
        const nb = await notice.boundingBox()
        expect(nb && nb.width <= 393, `the vote permission notice fits a 393 px screen (${nb?.width}px)`).toBe(true)
        await ownWordsClean(page, ['[data-testid="vote-permission"]'], 'pocket vote permission notice')
      }
      return `compact panel, ${Math.round(box?.width || 0)}px wide${(await notice.count()) ? '; the vote permission notice fits' : ''}`
    })

    await measured(steps, 'the-registry-board-fits-a-phone', 'ui:developer', async () => {
      await openRoute(page, '/registries')
      const board = page.locator('[data-testid="registry-board"]')
      if (!(await board.count())) return skip('this console has no registry board (it ships with V0551)')
      await expect(board).toHaveAttribute('data-state', /^(ready|failed|no-index|off)$/, { timeout: 30_000 })
      await noSidewaysScroll(page, 'the registry board on a phone')
      await ownWordsClean(page, ['[data-testid="registry-board"]'], 'the registry board on a phone')
      const rows = await page.locator('[data-testid="board-row"]').count()
      return `board ${await board.getAttribute('data-state')}, ${rows} registries, no sideways scroll`
    })
  })
})
