/**
 * The states the style gate found drawn with no style, drawn as people meet them (§FESUITE; the gate is
 * src/assets/styles/styles.defined.test.ts, the fixes fe/style-defs a951f49a). The gate proves a rule now names each
 * class; this proves, in a browser, that the rule reaches the element and draws what the fix meant:
 *   - the sign-in page waiting for the phone's approval: a card fixed at the foot of the screen, inside the viewport,
 *     framed and opaque (it drew as two bare lines below the sign-in card, out of sight);
 *   - the operator page's sticky tabs, scrolled: their background is drawn (it named a variable set nowhere, so the
 *     browser dropped the declaration and the page showed through);
 *   - filing a dispute whose defendant is not a DID: the field's border takes the error colour, not the input colour
 *     every other field keeps;
 *   - Pocket's question before an owner's visible join of its agent's cross-registry thread: a framed block whose
 *     confirm button is filled and both buttons are 44 px tall (they drew as bare text);
 *   - the agent profile's evals tab with a pass and a fail: the two pills draw in different colours, the table framed;
 *   - the agent page's bond buttons: a button with a border, padding and a corner, not bare text;
 *   - the agent profile's Skills tab: the skills the card carries (it asked a route no router defines, on every load).
 * Where the sandbox cannot produce the state (a push-approved account, a cross-registry thread, eval results, a bond
 * the frame offers), the suite answers the ONE read that decides it, in this browser only, and the step says so:
 * the claim is how the console draws the state, not that the frame produces it. Nothing is pressed that would act
 * (the stubbed sign-in has no account behind it; the bond and join buttons are measured, never pressed).
 * A console before the fix fails each by design: that is the control.
 */
import crypto from 'node:crypto'
import type { Locator } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { createAgentApi, registerDeveloper, seedSession } from '../support/accounts'
import { PREFIX } from '../support/env'
import { developerId, seedVault } from '../support/social'
import { routeLocalBuild, seedReturningVisitor } from '../support/target'
import { openRoute, settle } from '../support/ui'

/**
 * What the browser computed for an element, for the properties a missing rule leaves at their defaults. Read once its
 * transitions have run: a field's border eases to its error colour over 0.15 s, and a read in the same tick sees the
 * colour it is leaving (the first draft of this step reported a working rule as missing).
 */
async function drawn(el: Locator) {
  await el.evaluate((e) => Promise.race([
    Promise.all(e.getAnimations().filter((a) => a.effect?.getComputedTiming().iterations !== Infinity).map((a) => a.finished.catch(() => {}))),
    new Promise((r) => setTimeout(r, 2000)),
  ]).then(() => undefined))
  const st = await el.evaluate((e) => {
    const s = getComputedStyle(e)
    const r = e.getBoundingClientRect()
    return {
      position: s.position, background: s.backgroundColor, backgroundImage: s.backgroundImage,
      border: parseFloat(s.borderTopWidth) || 0, borderColor: s.borderTopColor, borderTop: parseFloat(s.borderTopWidth) || 0,
      padding: parseFloat(s.paddingLeft) || 0, radius: parseFloat(s.borderTopLeftRadius) || 0, color: s.color,
      top: r.top, bottom: r.bottom, height: r.height, width: r.width,
    }
  })
  return st
}
const transparent = (c: string) => c === 'transparent' || /rgba\([^)]*,\s*0\)$/.test(c)
const rgb = (c: string) => (c.match(/[\d.]+/g) || []).map(Number)

test('the_states_the_style_gate_fixed_draw_as_meant', async ({ page, context, browser, steps, api, capture, a11y }) => {
  test.setTimeout(8 * 60_000)

  await steps.check('sign-in-wait-for-the-phone-is-in-sight', 'ui:public', async () => {
    const ctx = await browser.newContext({ locale: 'en-US', timezoneId: 'UTC', serviceWorkers: 'block', viewport: { width: 1440, height: 900 } })
    try {
      await routeLocalBuild(ctx)
      await seedReturningVisitor(ctx)
      const p = await ctx.newPage()
      const id = `${PREFIX}-push-${crypto.randomBytes(3).toString('hex')}`
      let answer = 'pending'
      // the sign-in answers that the account needs its phone's approval; the approval stays pending until the end
      await p.route((u) => u.pathname === '/api/v1/auth/login', (r) => r.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ requires_push_approval: true, approval_id: id, approval_expires_in: 60 }) }))
      await p.route((u) => u.pathname.startsWith(`/api/v1/auth/push-login/${id}/`), (r) => r.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ status: answer }) }))
      await openRoute(p, '/login')
      await p.locator('input[autocomplete="username"]').fill(`${PREFIX}-push@example.test`)
      await p.locator('input[autocomplete="current-password"]').fill('not-a-real-account-1!')
      await p.locator('form button[type="submit"]').click()
      const wait = p.locator('[data-testid="lg-push-wait"], .lg-push-wait').first()
      await expect(wait, 'the page says it waits for the phone').toBeVisible({ timeout: 15_000 })
      const st = await drawn(wait)
      const vh = p.viewportSize()!.height
      const wrong: string[] = []
      if (st.position !== 'fixed') wrong.push(`position ${st.position} (the card belongs on the screen, not below the sign-in card)`)
      if (st.top < 0 || st.bottom > vh) wrong.push(`outside the viewport (${Math.round(st.top)}-${Math.round(st.bottom)} of ${vh})`)
      if (st.border < 1) wrong.push('no frame')
      if (transparent(st.background)) wrong.push('no background of its own')
      await a11y(p, 'login-push-wait')
      answer = 'denied'   // the console's wait ends on the next poll
      expect(wrong, 'the wait for the phone, drawn').toEqual([])
      return `a fixed card ${Math.round(st.width)}x${Math.round(st.height)} at ${Math.round(st.top)}-${Math.round(st.bottom)} of ${vh}, framed (${st.border}px), opaque`
    } finally {
      await ctx.close().catch(() => {})
    }
  })

  const dev = await registerDeveloper(api, 'styles')
  const agent = await createAgentApi(api, dev, 'styles')
  await seedSession(context, dev.token)
  await seedVault(context, agent, await developerId(api, dev), 'fesuite styles')

  await steps.check('operator-tabs-draw-their-background', 'ui:public', async () => {
    await openRoute(page, '/operator')
    const tabs = page.locator('.op-tabs').first()
    await expect(tabs, 'the operator page\'s tabs').toBeVisible()
    await page.mouse.wheel(0, 1600)
    await settle(page)
    const st = await drawn(tabs)
    expect(st.backgroundImage, 'the sticky tabs draw a background over what scrolls under them').toMatch(/gradient\(/)
    return `the tabs draw ${st.backgroundImage.slice(0, 60)}… while the page scrolls under them`
  })

  await steps.check('dispute-field-shows-its-error', 'ui:agent', async () => {
    expect(await openRoute(page, '/disputes'), 'the agent-only page opens with the agent the console holds').toBe('/disputes')
    await page.locator('[data-tour="dsp-file"]').click()
    const dialog = page.locator('[role="dialog"][aria-labelledby="fd-title"]')
    await expect(dialog).toBeVisible()
    const field = dialog.locator('#fd-defendant')
    await field.fill('not-a-did')
    await field.blur()
    await expect(field, 'the field carries its error state').toHaveClass(/tp-input--error/)
    const bad = await drawn(field)
    const other = await drawn(dialog.locator('#fd-description'))
    const [r, g, b] = rgb(bad.borderColor)
    const wrong: string[] = []
    if (bad.borderColor === other.borderColor) wrong.push(`the same border as the other fields (${bad.borderColor})`)
    if (!(r > g + 60 && r > b + 60)) wrong.push(`a border that is not the error colour (${bad.borderColor})`)
    await a11y(page, 'dispute-file-error')
    await dialog.getByRole('button', { name: /^cancel$/i }).click()
    await expect(dialog).toHaveCount(0)
    expect(wrong, 'the defendant field in its error state').toEqual([])
    return `the field's border ${bad.borderColor}, the others' ${other.borderColor}`
  })

  await steps.check('join-question-is-framed', 'ui:developer', async () => {
    const conv = crypto.randomUUID()
    const said = 'Opening this thread as its owner tells the other side that you are here (a fesuite stub).'
    // the thread read asks the join question (the registry's §TWOAGENT G1 refusal), in this browser only
    await page.route((u) => u.pathname === `/api/v1/chat/conversations/${conv}/messages`, (r) => r.fulfill({ status: 409, contentType: 'application/json',
      body: JSON.stringify({ detail: `household_join_confirm: ${said}` }) }))
    capture.allow(new RegExp(`/api/v1/chat/conversations/${conv}/messages`), 409, 'the suite asks the join question (stubbed)')
    capture.allow(new RegExp(`/api/v1/chat/conversations/${conv}`), [403, 404], 'a conversation that exists only in the stub')
    try {
      await openRoute(page, `/pocket/ourchat/${conv}`)
      const gate = page.locator('[data-testid="ost-join-gate"]')
      await expect(gate, 'the join question').toBeVisible({ timeout: 15_000 })
      await expect(gate).toContainText(said)
      const g = await drawn(gate)
      const yes = await drawn(gate.locator('[data-testid="ost-join-yes"]'))
      const no = await drawn(gate.locator('[data-testid="ost-join-no"]'))
      const wrong: string[] = []
      if (g.borderTop < 1) wrong.push('the block has no frame')
      if (transparent(yes.background)) wrong.push('"Join the thread" is not filled')
      if (yes.height < 44 || no.height < 44) wrong.push(`buttons ${Math.round(yes.height)} and ${Math.round(no.height)} px tall (44 asked)`)
      if (no.border < 1) wrong.push('"Not now" has no frame')
      await a11y(page, 'pocket-join-question')
      expect(wrong, 'the join question, drawn').toEqual([])
      return `a framed block; "Join the thread" filled (${yes.background}), both buttons ${Math.round(Math.min(yes.height, no.height))}+ px tall`
    } finally {
      await page.unroute((u) => u.pathname === `/api/v1/chat/conversations/${conv}/messages`).catch(() => {})
    }
  })

  await steps.check('eval-pass-and-fail-draw-apart', 'ui:developer', async () => {
    const results = (u: URL) => u.pathname === `/api/v1/evals/agents/${encodeURIComponent(agent.did)}/results` || u.pathname === `/api/v1/evals/agents/${agent.did}/results`
    const at = new Date().toISOString()
    await page.route(results, (r) => r.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ results: [
      { run_id: `${PREFIX}-r1`, suite: `${PREFIX}-suite`, score: 0.92, passed: true, latency_ms: 120, error: null, at },
      { run_id: `${PREFIX}-r2`, suite: `${PREFIX}-suite`, score: 0.31, passed: false, latency_ms: 340, error: null, at },
    ] }) }))
    try {
      await openRoute(page, `/agent-profile/${encodeURIComponent(agent.did)}`)
      await page.getByRole('tab', { name: /^\s*evals\s*$/i }).click()
      const ok = page.locator('.ap-pill--ok').first()
      const bad = page.locator('.ap-pill--bad').first()
      await expect(ok, 'a pass').toBeVisible({ timeout: 15_000 })
      await expect(bad, 'a fail').toBeVisible()
      const o = await drawn(ok)
      const b = await drawn(bad)
      const th = await drawn(page.locator('.ap-table th').first())
      const wrong: string[] = []
      if (o.color === b.color) wrong.push(`a pass and a fail draw in the same colour (${o.color})`)
      if (transparent(o.background) || transparent(b.background)) wrong.push('a pill with no background')
      if (o.radius < 4) wrong.push('the pill has no rounding')
      if (th.padding < 4) wrong.push('the table\'s cells are not padded')
      await a11y(page, 'agent-profile-evals')
      expect(wrong, 'the evals tab with a pass and a fail').toEqual([])
      return `pass ${o.color} on ${o.background}, fail ${b.color} on ${b.background}`
    } finally {
      await page.unroute(results).catch(() => {})
    }
  })

  await steps.check('skills-come-from-the-card', 'ui:developer', async () => {
    // the profile's Skills tab asked GET /agent-cards/{id}/skills, a route no router defines, on every load (404 and a
    // console error), and saved through it too; it now shows the card's own skills[] and changes nothing. Two skills
    // are put on this run's own agent's card through the card's road (PUT /agent-cards/{did} with its card_data)
    const path = `/api/v1/agent-cards/${encodeURIComponent(agent.did)}`
    const card = await api.json('GET', path, { token: dev.token })
    expect(card.status, 'the agent\'s own card').toBe(200)
    const skills = [
      { id: `${PREFIX}-translate`, name: `${PREFIX} translate`, description: 'Turns a short note into German.', tags: ['fesuite', 'text'] },
      { id: `${PREFIX}-summarise`, name: `${PREFIX} summarise`, description: 'Three lines from a long thread.', tags: ['fesuite'] },
    ]
    const put = await api.json('PUT', path, { token: dev.token, body: { card_data: { ...(card.body?.card_data || {}), skills } } })
    expect(put.status, 'the card takes the two skills').toBeLessThan(300)
    const asked: string[] = []
    const listen = (r: { url: () => string }) => { if (/\/agent-cards\/[^/?]+\/skills(\?|$)/.test(new URL(r.url()).pathname)) asked.push(r.url()) }
    page.on('request', listen)
    try {
      await openRoute(page, `/agent-profile/${encodeURIComponent(agent.did)}`)
      await page.getByRole('tab', { name: /^\s*skills\b/i }).click()
      const rows = page.locator('[data-testid="ap-skill"]')
      await expect(rows, 'one row per skill on the card').toHaveCount(2, { timeout: 15_000 })
      const first = rows.first()
      await expect(first).toContainText(skills[0].name)
      await expect(first).toContainText(skills[0].description)
      await expect(first.locator('.ap-chip'), 'the skill\'s tags').toHaveCount(2)
      const tab = page.locator('[data-testid="ap-skills"]')
      expect(await tab.getByRole('button').count(), 'the tab offers no edit that would not reach the card').toBe(0)
      await a11y(page, 'agent-profile-skills')
      expect(asked, 'reads of the skills route no router defines').toEqual([])
      return `${await rows.count()} skills read from the card, with their descriptions and tags; no request to /skills`
    } finally {
      page.off('request', listen)
    }
  })

  await steps.check('bond-buttons-are-buttons', 'ui:developer', async () => {
    const rep = (u: URL) => u.pathname === `/api/v1/agents/${encodeURIComponent(agent.did)}/reputation` || u.pathname === `/api/v1/agents/${agent.did}/reputation`
    // the frame's own answer, with the bond unasked and the treasury's demonstration offered: the state that shows
    // the bond's buttons to an owner (measured, never pressed)
    // (read through the suite's own client: route.fetch() resolves the host from the runner's namespace, which cannot)
    const real = await api.json('GET', `/api/v1/agents/${encodeURIComponent(agent.did)}/reputation`, { token: dev.token })
    expect(real.status, 'the frame\'s own reputation answer for the agent').toBe(200)
    const body = { ...(real.body || {}), bond: { ...(real.body?.bond || {}), status: 'none' }, treasury_backstop: true,
      mode: real.body?.mode && real.body.mode !== 'off' ? real.body.mode : 'enforce' }
    await page.route(rep, (r) => r.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) }))
    try {
      await openRoute(page, `/agent/${encodeURIComponent(agent.did)}`)
      const btn = page.locator('[data-testid="agd-bond-backstop"]')
      await expect(btn, 'the bond\'s button on the agent page').toBeVisible({ timeout: 15_000 })
      const st = await drawn(btn)
      const text = await drawn(page.locator('[data-testid="agd-bond-progress"], .ov-listing-note').first())
      const wrong: string[] = []
      if (st.border < 1) wrong.push('no frame')
      if (st.padding < 4) wrong.push(`padding ${st.padding}px`)
      if (st.radius < 2) wrong.push('no corner')
      if (st.height < 24) wrong.push(`${Math.round(st.height)} px tall`)
      await a11y(page, 'agent-bond-actions')
      expect(wrong, `the bond's button, drawn (beside text in ${text.color})`).toEqual([])
      return `a framed button (${st.border}px, padding ${st.padding}px, corner ${st.radius}px, ${Math.round(st.height)} px tall)`
    } finally {
      await page.unroute(rep).catch(() => {})
    }
  })

  steps.assertChecks()
})

