/**
 * The mails a person acts on, read from the sandbox's mail catcher and followed by their own link (§FESUITE, 2026-10-10;
 * his batch "mail-driven flows via mailpit"). Never a link the suite builds: lifecycle 05 built its invitation link from
 * the API's token, so the mail's own link was never opened by anything.
 *   - a password reset: Forgot password mails the link; the mailed link opens this frame's console, sets a new password
 *     there, and the new password signs in through the form (the old one refused); the same link a second time is
 *     refused in words; a request that got no answer, or the registry's 3-a-minute limit, is not called "dispatched";
 *   - a sign-in begun at once after a reset: not pulled back to the login form by the page's "redirecting to login in
 *     3 seconds" (red on V0593 by design; fe/batch-v0594 cancels the timer when the page is left);
 *   - an organization invitation: the owner invites; the mail's link, opened signed out, asks to sign in and comes back
 *     to the invitation; accepted, the member is in the owner's list; the same link again says it was used;
 *   - Email Studio (the frame admin): a template sent to one of the run's addresses arrives under the subject the send
 *     panel showed, from the sender it named.
 * The verification mail is NOT MEASURED here: both sandbox frames run REQUIRE_EMAIL_VERIFICATION=false (production
 * true), so a registration is verified on the spot and no verification mail is sent.
 * Red on V0591 by design at the reset request that failed (the page said "TRANSMISSION DISPATCHED" for a request with
 * no answer and for a 429).
 */
import type { Browser, BrowserContext, Page, Route } from '@playwright/test'
import type { Capture } from '../support/capture'
import { test, expect } from '../support/fixtures'
import { NotMeasuredHere } from '../support/steps'
import { ledger, newPassword, registerDeveloper, seedSession } from '../support/accounts'
import { BASE_URL, PREFIX, adminCredentials, uniqueName } from '../support/env'
import { inbox, mailCatcherAbsent, nextMail, shownLink } from '../support/mail'
import { routeLocalBuild, seedReturningVisitor } from '../support/target'
import { currentRoute, loginWithForm, openRoute, pageNow, pinia, settle } from '../support/ui'

const consoleOrigin = new URL(BASE_URL).origin

/** the reset page's request answered as asked (a drop with no answer, or a status with a body), once */
async function answerResetOnce(page: Page, answer: 'none' | { status: number; body: unknown }): Promise<() => Promise<void>> {
  const handler = async (route: Route) => {
    if (answer === 'none') return route.abort('aborted')
    return route.fulfill({ status: answer.status, contentType: 'application/json', body: JSON.stringify(answer.body) })
  }
  await page.route('**/api/v1/auth/forgot-password', handler, { times: 1 })
  return () => page.unroute('**/api/v1/auth/forgot-password', handler).catch(() => {})
}

/** another browser of the person's: no session, the same console (and its local build), recorded by the capture */
async function signedOut(browser: Browser, capture: Capture, opened: BrowserContext[]): Promise<Page> {
  const ctx = await browser.newContext({ locale: 'en-US', timezoneId: 'UTC', serviceWorkers: 'block', viewport: { width: 1440, height: 900 } })
  opened.push(ctx)
  await routeLocalBuild(ctx)
  await seedReturningVisitor(ctx)
  const p = await ctx.newPage()
  capture.attach(p)
  return p
}

async function askForReset(page: Page, email: string): Promise<void> {
  await openRoute(page, '/forgot-password')
  await page.locator('input[placeholder="agent@example.com"]').fill(email)
  await page.locator('form button[type="submit"]').click()
}

test('a_password_reset_by_mail', async ({ page, steps, api, capture, browser }) => {
  test.setTimeout(6 * 60_000)
  const opened: BrowserContext[] = []
  const absent = await mailCatcherAbsent()
  const dev = await registerDeveloper(api, 'resetmail')
  let link = ''
  const fresh = newPassword()

  await steps.run('the-reset-link-is-mailed', 'ui:public', async () => {
    if (absent) return new NotMeasuredHere(absent)
    const before = await inbox(dev.email)
    await askForReset(page, dev.email)
    await expect(page.getByText(/a reset link has been sent/i), 'the page says it was sent').toBeVisible({ timeout: 20_000 })
    const mail = await nextMail(dev.email, /password reset/i, before)
    link = mail.links.find((l) => /#\/reset-password\?token=/.test(l)) || ''
    expect(link, `the mail carries the reset link (links: ${mail.links.map(shownLink).join(', ')})`).not.toBe('')
    // the link opens the console of this frame, the host a person signs in on (never an API or a docker address)
    expect(new URL(link).origin, 'the link opens this frame\'s console').toBe(consoleOrigin)
    return `"${mail.subject}" from ${mail.from}: ${shownLink(link)}`
  })

  await steps.run('the-mailed-link-sets-a-new-password', 'ui:public', async () => {
    if (!link) return new NotMeasuredHere('no reset mail (the step before)')
    await page.goto(link, { waitUntil: 'domcontentloaded' })
    const pw = page.locator('input[type="password"]')
    await expect(pw, 'the reset form').toHaveCount(2, { timeout: 20_000 })
    await pw.nth(0).fill(fresh)
    await pw.nth(1).fill(fresh)
    await page.locator('form button[type="submit"]').click()
    await expect(page.getByText(/credentials updated/i), 'the page says the password changed').toBeVisible({ timeout: 20_000 })
    ledger('developer', { name: dev.name, email: dev.email, password: fresh, via: 'reset by mail' })
    await expect(page.locator('.nc-recovery-key'), 'three new recovery keys, shown once').toHaveCount(3)
    await page.locator('[data-testid="recovery-saved"]').click()
    const old = await api.json('POST', '/api/v1/auth/login', { form: { username: dev.email, password: dev.password } })
    expect(old.status, 'the old password no longer signs in').toBe(401)
    // the person who waits for the page's own "redirecting to login in 3 seconds": a sign-in begun inside those 3 s
    // raced the page's timer on V0593 and this step went red by chance (sbxalphaop fes-20261011T063020Z-6967); that
    // person is the next lifecycle, a_sign_in_begun_at_once_after_a_reset
    await expect.poll(() => page.evaluate(() => location.hash), { timeout: 15_000, message: 'the page redirects to login' })
      .toMatch(/^#\/login/)
    const at = await loginWithForm(page, dev.email, fresh)
    expect(await pinia<boolean>(page, 'auth', (s) => !!s.token), 'the new password signs in through the form').toBe(true)
    dev.password = fresh
    return `set through the mailed link; the old password refused, the new one signed in (landed on ${at})`
  })

  await steps.run('the-same-link-a-second-time-is-refused-in-words', 'ui:public', async () => {
    if (!link) return new NotMeasuredHere('no reset mail (the first step)')
    capture.allow(/POST \/api\/v1\/auth\/reset-password$/, 400, 'the used reset link is refused, which is this step')
    // another browser (the person taps the link again later, or on their phone): no session, the same console
    const p = await signedOut(browser, capture, opened)
    {
      await p.goto(link, { waitUntil: 'domcontentloaded' })
      const pw = p.locator('input[type="password"]')
      await expect(pw).toHaveCount(2, { timeout: 20_000 })
      const again = newPassword()
      await pw.nth(0).fill(again)
      await pw.nth(1).fill(again)
      await p.locator('form button[type="submit"]').click()
      const said = p.locator('.nc-alert-danger')
      await expect(said, 'the page says the link no longer works').toBeVisible({ timeout: 20_000 })
      await expect(said).toContainText(/invalid or has expired|already used/i)
      await expect(p.getByText(/credentials updated/i)).toHaveCount(0)
      return `the second use: "${(await said.innerText()).trim().slice(0, 100)}"`
    }
  })

  await steps.run('a-reset-request-that-failed-is-not-called-sent', 'ui:public', async () => {
    const seen: string[] = []
    // signed out (a signed-in person is kept off Forgot password by the router)
    const p = await signedOut(browser, capture, opened)
    // no answer at all (the registry restarting, the network): nothing can have been sent
    const undo = await answerResetOnce(p, 'none')
    try {
      await askForReset(p, dev.email)
      await settle(p)
      if (await p.getByText(/transmission dispatched|a reset link has been sent/i).count()) seen.push('"dispatched" for a request with no answer')
      if (!(await p.locator('.nc-field-error, .nc-alert-danger').filter({ hasText: /could not|try again/i }).count())) seen.push('no word that it was not sent')
    } finally { await undo() }
    // the registry's own limit (3 a minute on production; the sandbox runs SANDBOX_BYPASS_RATE_LIMIT): slowapi's body
    capture.allow(/POST \/api\/v1\/auth\/forgot-password$/, 429, 'the registry\'s limit, answered on purpose')
    const undo2 = await answerResetOnce(p, { status: 429, body: { error: 'Rate limit exceeded: 3 per 1 minute' } })
    try {
      await askForReset(p, dev.email)
      await settle(p)
      if (await p.getByText(/transmission dispatched|a reset link has been sent/i).count()) seen.push('"dispatched" for a refused (429) request')
      if (!(await p.locator('.nc-field-error, .nc-alert-danger').filter({ hasText: /too many|wait/i }).count())) seen.push('no word to wait and try again')
    } finally { await undo2() }
    expect(seen, 'V0591 said the link was sent when nothing could have been').toEqual([])
    return 'no answer: "could not be sent, try again"; the limit: "too many, wait"; neither called dispatched'
  })
  for (const c of opened) await c.close().catch(() => {})
  await settle(page)
})

test('a_sign_in_begun_at_once_after_a_reset', async ({ steps, api, capture, browser }) => {
  test.setTimeout(4 * 60_000)
  const opened: BrowserContext[] = []
  const absent = await mailCatcherAbsent()
  const dev = await registerDeveloper(api, 'resetonce')

  await steps.run('a-sign-in-begun-at-once-after-a-reset-is-not-pulled-back', 'ui:public', async () => {
    // V0593's reset page set its "redirecting to login in 3 seconds" timer and never cancelled it: a person who left at
    // once and signed in inside the 3 s had it push /login over the sign-in's navigation, and sat signed in on the login
    // form (sbxalphaop fes-20261011T063020Z-6967). Made certain here: a reset by mail, the sign-in begun at once, the
    // dashboard's code held 3.5 s (a slow link) so the navigation is under way when the timer fires.
    if (absent) return new NotMeasuredHere(absent)
    const p = await signedOut(browser, capture, opened)
    const before = await inbox(dev.email)
    await askForReset(p, dev.email)
    await expect(p.getByText(/a reset link has been sent/i), 'the page says it was sent').toBeVisible({ timeout: 20_000 })
    const mail = await nextMail(dev.email, /password reset/i, before)
    const link = mail.links.find((l) => /#\/reset-password\?token=/.test(l)) || ''
    expect(link, `the reset mail carries its link (links: ${mail.links.map(shownLink).join(', ')})`).not.toBe('')
    await p.goto(link, { waitUntil: 'domcontentloaded' })
    const fresh = newPassword()
    const pw = p.locator('input[type="password"]')
    await expect(pw, 'the reset form').toHaveCount(2, { timeout: 20_000 })
    await pw.nth(0).fill(fresh)
    await pw.nth(1).fill(fresh)
    await p.locator('form button[type="submit"]').click()
    await expect(p.getByText(/credentials updated/i), 'the page says the password changed').toBeVisible({ timeout: 20_000 })
    await p.locator('[data-testid="recovery-saved"]').click()     // the redirect's 3 s run from here
    const t0 = await pageNow(p)
    ledger('developer', { name: dev.name, email: dev.email, password: fresh, via: 'reset by mail (signed in at once)' })
    dev.password = fresh
    let held = 0
    const hold = async (r: Route) => { held++; await new Promise((res) => setTimeout(res, 3500)); await r.fallback() }
    await p.route('**/assets/DashboardLayout-*.js', hold)
    try {
      await openRoute(p, '/login')
      await p.locator('input[autocomplete="username"]').fill(dev.email)
      await p.locator('input[autocomplete="current-password"]').fill(fresh)
      const t1 = await pageNow(p)
      await p.locator('form button[type="submit"]').click()
      const left = await p.waitForFunction(() => !/^#\/login/.test(location.hash), undefined, { timeout: 15_000 }).then(() => true, () => false)
      const token = await pinia<boolean>(p, 'auth', (s) => !!s.token)
      // stuck on the login form is red however it came about; a pass proves the redirect harmless only when the
      // sign-in began inside its 3 s and the navigation was still under way when it fired (the code held)
      expect(left, `signed in ${t1 - t0} ms after the reset, the dashboard's code held ${held}x: the console stayed on the login form (token ${token ? 'held' : 'absent'})`).toBe(true)
      if (t1 - t0 >= 2600) return new NotMeasuredHere(`the sign-in began ${t1 - t0} ms after the reset, when the page's redirect may already have fired`)
      if (!held) return new NotMeasuredHere('the dashboard\'s code was not fetched after the sign-in, so the navigation could not be held under way')
      // past the redirect's 3 s: still where the sign-in went
      const wait = Math.max(0, t0 + 3600 - (await pageNow(p)))
      if (wait) await p.waitForTimeout(wait)
      expect(await p.evaluate(() => location.hash), 'still past the reset page\'s redirect').not.toMatch(/^#\/login/)
      return `signed in ${t1 - t0} ms after the reset, the dashboard's code held 3.5 s: it opened (${await currentRoute(p)}) and stayed`
    } finally { await p.unroute('**/assets/DashboardLayout-*.js', hold).catch(() => {}) }
  })
  for (const c of opened) await c.close().catch(() => {})
})

test('an_organization_invitation_by_mail', async ({ page, steps, api, openAs }) => {
  test.setTimeout(6 * 60_000)
  const absent = await mailCatcherAbsent()
  const owner = await registerDeveloper(api, 'invmailowner')
  const member = await registerDeveloper(api, 'invmailmember')
  const orgName = uniqueName('invmail')
  let orgId = ''
  let link = ''

  await steps.run('the-invitation-is-mailed', 'ui:developer', async () => {
    if (absent) return new NotMeasuredHere(absent)
    const made = await api.json('POST', '/api/v1/organizations', { token: owner.token, body: { name: orgName, description: 'made by the console lifecycle suite' } })
    expect(made.status, `the organization (${JSON.stringify(made.body).slice(0, 120)})`).toBeLessThan(300)
    orgId = String(made.body?.id || '')
    ledger('organization', { name: orgName, id: orgId, owner: owner.email })
    const before = await inbox(member.email)
    // the owner invites through the page (lifecycle 05 drives it too; here the subject is the mail it sends)
    const ownerPage = await openAs(owner.token)
    await openRoute(ownerPage, '/organization')
    await ownerPage.locator('[data-tour="org-tab-members"]').click()
    await ownerPage.locator('.tab-header').getByRole('button', { name: /invite member/i }).click()
    await ownerPage.locator('input[placeholder="member@example.com"]').fill(member.email)
    await ownerPage.locator('.tp-btn--primary').filter({ hasText: /invite|send/i }).click()
    await expect(ownerPage.locator('input[placeholder="member@example.com"]'), 'the invite sheet closes').toHaveCount(0, { timeout: 20_000 })
    const mail = await nextMail(member.email, /invited to join/i, before)
    link = mail.links.find((l) => /#\/organizations\/invitations\/[^/]+\/accept/.test(l)) || ''
    expect(link, `the mail carries the invitation link (links: ${mail.links.map(shownLink).join(', ')})`).not.toBe('')
    expect(new URL(link).origin, 'the link opens this frame\'s console').toBe(consoleOrigin)
    return `"${mail.subject}": ${shownLink(link).replace(/invitations\/[^/]+\//, 'invitations/…/')}`
  })

  await steps.run('opened-signed-out-it-asks-to-sign-in-and-comes-back', 'ui:developer', async () => {
    if (!link) return new NotMeasuredHere('no invitation mail (the step before)')
    await page.goto(link, { waitUntil: 'domcontentloaded' })
    await expect(page.locator('[data-testid="oi-signin-needed"]'), 'signed out: it asks to sign in').toBeVisible({ timeout: 20_000 })
    await page.locator('[data-testid="oi-signin"]').click()
    await page.waitForFunction(() => /^#\/login/.test(location.hash), undefined, { timeout: 15_000 })
    await page.locator('input[autocomplete="username"]').fill(member.email)
    await page.locator('input[autocomplete="current-password"]').fill(member.password)
    await page.locator('form button[type="submit"]').click()
    await page.waitForFunction(() => /^#\/organizations\/invitations\/[^/]+\/accept/.test(location.hash), undefined, { timeout: 30_000 })
    await page.locator('[data-testid="oi-accept"]').click()
    await expect(page.locator('[data-testid="oi-joined"]'), 'joined').toBeVisible({ timeout: 20_000 })
    const r = await api.json('GET', `/api/v1/organizations/${orgId}/members`, { token: owner.token })
    expect((r.body || []).some((m: any) => String(m.developer_email || '').toLowerCase() === member.email.toLowerCase() && m.is_active !== false),
      'the owner\'s member list has them').toBe(true)
    return 'the mailed link asked to sign in, came back to the invitation after the sign-in, and the member joined'
  })

  await steps.run('the-same-link-again-says-it-was-used', 'ui:developer', async () => {
    if (!link) return new NotMeasuredHere('no invitation mail (the first step)')
    await page.goto(link, { waitUntil: 'domcontentloaded' })
    await page.reload({ waitUntil: 'domcontentloaded' })
    const said = page.locator('[data-testid="oi-already-member"], [data-testid="oi-state-accepted"]').first()
    await expect(said, 'the page says the invitation was used').toBeVisible({ timeout: 20_000 })
    expect(await page.locator('[data-testid="oi-accept"]').count(), 'no second accept').toBe(0)
    return `the second visit: "${(await said.innerText()).trim().slice(0, 100)}"`
  })

  if (orgId) await api.json('DELETE', `/api/v1/organizations/${orgId}`, { token: owner.token })
  await settle(page)
})

test('an_email_studio_send', async ({ page, context, steps, api }) => {
  test.setTimeout(5 * 60_000)
  const admin = adminCredentials()
  if (!admin) {
    steps.notMeasured('email-studio-send', 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
    test.skip(true, 'no admin credentials')
  }
  const absent = await mailCatcherAbsent()
  const to = `${PREFIX}-studio@throwaway-pl.example.com`
  const subject = `${PREFIX} Email Studio send`
  await seedSession(context, await api.login(admin!.email, admin!.password))

  await steps.run('a-template-sent-from-the-studio-arrives', 'ui:admin', async () => {
    if (absent) return new NotMeasuredHere(absent)
    const before = await inbox(to)
    expect(await openRoute(page, '/admin/email')).toBe('/admin/email')
    await expect(page.locator('.ae-side-item--active'), 'a template is chosen').toHaveCount(1, { timeout: 20_000 })
    await page.locator('.ae-send-section .ae-btn--send').click()
    const sheet = page.locator('.ae-modal[role="dialog"]')
    await expect(sheet, 'the send panel').toBeVisible({ timeout: 20_000 })
    await sheet.locator('input[placeholder="name@company.com"]').fill(to)
    await sheet.locator('label.ae-field').filter({ hasText: /^\s*Subject/ }).locator('input').fill(subject)
    const named = (await sheet.locator('.ae-modal-title').innerText()).trim()
    await sheet.locator('.ae-btn--send').click()                     // arms the confirm step
    await expect(sheet.locator('.ae-confirm'), 'the confirm step names the recipients').toContainText(to)
    await sheet.locator('.ae-btn--send').click()                     // sends
    await expect(sheet.locator('.ae-sent-title'), 'the receipt').toHaveText(/email sent/i, { timeout: 30_000 })
    const sender = (await sheet.locator('.ae-sent-sub strong').innerText()).trim()
    const mail = await nextMail(to, new RegExp(subject.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')), before)
    expect(mail.subject).toBe(subject)
    expect(mail.from.toLowerCase(), 'from the sender the receipt named').toBe(sender.toLowerCase())
    expect(mail.html.length, 'the template rendered').toBeGreaterThan(200)
    await sheet.locator('.ae-modal-x').click()
    return `${named}: arrived as "${mail.subject}" from ${mail.from}`
  })
  await settle(page)
})
