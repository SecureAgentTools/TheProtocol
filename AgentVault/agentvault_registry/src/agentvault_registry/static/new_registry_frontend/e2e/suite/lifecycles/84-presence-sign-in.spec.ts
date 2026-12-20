/**
 * A sign-in approved with the phone's fingerprint (§FESUITE, 2026-10-10; his question: "how to make this testable too?
 * because the human interface should really be smooth"). The phone is a phone-shaped page whose browser holds a virtual
 * platform authenticator (Chromium's own, over CDP): a key a fingerprint unlocks, which the registry checks as it checks
 * a phone's (the signature, the user-verified flag, the counter, the one-use challenge, the 120 s expiry):
 *   - the phone enrols fingerprint signing (Pocket → Approvals) and the account turns phone approval on (Settings);
 *   - a sign-in on another device waits for the phone ("Check your phone"); the phone opens the request (what a tap on
 *     its notification opens) and approves with its fingerprint; the other device continues on its own, signed in, and
 *     the registry reads the approval as used;
 *   - the next sign-in, while the phone still shows the last one (a second notification tap: the service worker
 *     navigates the open window, which changes only what follows the #), opens the NEW request, its buttons enabled;
 *   - a fingerprint the phone does not confirm sends nothing: the phone says so in words and can ask again, the other
 *     device keeps waiting; the phone then denies, and the other device says the phone denied it;
 *   - on a third device the waiting card counts the request's time down and "Stop waiting" gives the form back at once,
 *     signing nothing in; signed in again there and left unanswered, the wait ends when the request expires and the
 *     device says what to do next.
 * Red on V0591 by design: the approve page read its request once, so the next request opened on the last one's
 * "Approved" with both buttons disabled; and at the wording (the phone showed the browser's own error, "The operation
 * either timed out or was not allowed", logged as a console error; the other device said "Sign-in denied" /
 * "Sign-in expired"); the card had no time left and no way back (the form stayed shut for two minutes).
 * What only a real phone can show (the push reaching it, the OS's fingerprint prompt, an installed Pocket) is his
 * two-minute checklist, not this test.
 */
import { devices } from '@playwright/test'
import type { Browser, BrowserContext, CDPSession, Page } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import type { Capture } from '../support/capture'
import { passReconsentWhenever, registerDeveloper, seedSession } from '../support/accounts'
import { routeLocalBuild, seedReturningVisitor } from '../support/target'
import { openRoute, pinia, settle } from '../support/ui'

/** a device of the person's: a phone (Pixel 7) or another computer, signed in only when given a token */
async function device(browser: Browser, capture: Capture, opened: BrowserContext[], kind: 'phone' | 'computer', token?: string): Promise<Page> {
  const shape = kind === 'phone' ? { ...devices['Pixel 7'] } : { viewport: { width: 1440, height: 900 } }
  const ctx = await browser.newContext({ ...shape, locale: 'en-US', timezoneId: 'UTC', serviceWorkers: 'block' })
  opened.push(ctx)
  await routeLocalBuild(ctx)
  await seedReturningVisitor(ctx)
  if (token) await seedSession(ctx, token)
  const p = await ctx.newPage()
  await passReconsentWhenever(p)
  capture.attach(p)
  return p
}

/** Start a password sign-in on `page`; the account requires the phone, so the page waits ("Check your phone"). */
async function signInAndWait(page: Page, email: string, password: string): Promise<string> {
  await openRoute(page, '/login')
  await page.locator('input[autocomplete="username"]').fill(email)
  await page.locator('input[autocomplete="current-password"]').fill(password)
  await page.locator('form button[type="submit"]').click()
  const wait = page.locator('[data-testid="lg-push-wait"]')
  await expect(wait, 'the sign-in waits for the phone').toBeVisible({ timeout: 20_000 })
  await expect(wait).toContainText(/check your phone/i)
  const id = await pinia<string>(page, 'auth', (s) => String(s.pushApprovalId || ''))
  if (!id) throw new Error('the waiting sign-in holds no approval reference')
  return id
}

// phone approval refuses a password sign-in over the API, so the run's sweep could not delete the account: whatever
// the lifecycle reached, the account goes back to a password sign-in (with the token it was given before)
let armed: string | null = null
test.afterEach(async ({ api }) => {
  if (!armed) return
  const token = armed
  armed = null
  const r = await api.json('POST', '/api/v1/auth/push-login/settings', { token, body: { enabled: false } })
  if (r.status !== 200) throw new Error(`phone approval could not be switched back off (${r.status}): the sweep cannot sign this account in`)
})

test('a_sign_in_approved_with_the_phones_fingerprint', async ({ page, steps, api, browser, capture }) => {
  test.setTimeout(9 * 60_000)
  const dev = await registerDeveloper(api, 'presence')
  const opened: BrowserContext[] = []
  const phone = await device(browser, capture, opened, 'phone', dev.token)
  let cdp: CDPSession | null = null
  let authenticatorId = ''
  const status = async (id: string) => (await api.json('GET', `/api/v1/auth/push-login/${encodeURIComponent(id)}/status`)).body?.status
  const alertOn = (p: Page) => p.locator('.nc-alert-danger')

  try {
    await steps.run('the-phone-enrols-fingerprint-signing', 'ui:developer', async () => {
      cdp = await phone.context().newCDPSession(phone)
      await cdp.send('WebAuthn.enable', { enableUI: false })
      const base = { protocol: 'ctap2', ctap2Version: 'ctap2_1', transport: 'internal', hasResidentKey: true,
        hasUserVerification: true, isUserVerified: true, automaticPresenceSimulation: true }
      // the PRF extension where this Chromium knows it (the lock asks for it at create time; harmless without)
      authenticatorId = await cdp.send('WebAuthn.addVirtualAuthenticator', { options: { ...base, hasPrf: true } } as any)
        .then((r: any) => r.authenticatorId as string)
        .catch(async () => ((await cdp!.send('WebAuthn.addVirtualAuthenticator', { options: base } as any)) as any).authenticatorId as string)
      await openRoute(phone, '/pocket/approvals')
      await phone.getByRole('button', { name: /enable fingerprint signing/i }).click()
      await expect(phone.getByText(/this device is enrolled\./i), 'the phone says it enrolled (PocketApprovals: enrolledDone)').toBeVisible({ timeout: 20_000 })
      const s = await api.json('GET', '/api/v1/auth/push-login/settings', { token: dev.token })
      expect(s.body?.device_ready, 'the registry holds the phone\'s key').toBe(true)
      const held = ((await cdp.send('WebAuthn.getCredentials', { authenticatorId })) as any)?.credentials?.length ?? 0
      expect(held, 'the phone holds one credential').toBe(1)
      return 'enrolled from Pocket → Approvals: the registry reads device_ready, the phone holds 1 credential'
    })

    await steps.run('phone-approval-is-switched-on-in-settings', 'ui:developer', async () => {
      await openRoute(phone, '/settings?tab=security')
      const card = phone.locator('[data-testid="st-pushlogin"]')
      await expect(card, 'the phone approval card').toBeVisible({ timeout: 20_000 })
      await expect(card.getByText(/enrol fingerprint signing on your phone first/i), 'the card knows a phone is enrolled').toHaveCount(0)
      armed = dev.token
      await card.locator('label.st-toggle').click()
      await expect(card, 'the card says what changed').toContainText(/can now be approved from your phone/i, { timeout: 15_000 })
      await expect(card.getByRole('checkbox', { name: /phone approval for sign-in/i })).toBeChecked()
      const s = await api.json('GET', '/api/v1/auth/push-login/settings', { token: dev.token })
      expect(s.body?.push_login_enabled, 'the registry holds the switch').toBe(true)
      return 'Settings → Security: sign-ins now wait for the phone (read back: push_login_enabled)'
    })

    await steps.run('the-phone-approves-a-sign-in-with-its-fingerprint', 'ui:developer', async () => {
      const id = await signInAndWait(page, dev.email, dev.password)
      await openRoute(phone, `/pocket/approve-login?id=${encodeURIComponent(id)}`)
      await phone.locator('.pal-ok').click()
      await expect(phone.locator('.pal-msg'), 'the phone says it approved').toHaveText(/approved\. you are signed in on the other device/i, { timeout: 20_000 })
      await page.waitForFunction(() => !/^#\/login/.test(location.hash), undefined, { timeout: 30_000 })
      await settle(page)
      expect(await pinia<boolean>(page, 'auth', (s) => !!s.token), 'the other device holds a session').toBe(true)
      expect(await status(id), 'the registry reads the approval as used').toBe('consumed')
      return `approved on the phone (${id.slice(0, 10)}…): the other device continued on its own, signed in; the approval is used`
    })

    // the next sign-in, while the phone still shows the last one (what a second notification tap does: the service
    // worker navigates the open window to the new request, which changes only what follows the #)
    const other = await device(browser, capture, opened, 'computer')
    let next = ''
    await steps.run('the-next-request-opens-over-the-last', 'ui:developer', async () => {
      next = await signInAndWait(other, dev.email, dev.password)
      await openRoute(phone, `/pocket/approve-login?id=${encodeURIComponent(next)}`)
      await expect(phone.locator('.pal-ok'), 'the phone offers to approve the new request').toBeEnabled({ timeout: 15_000 })
      await expect(phone.locator('.pal-msg'), 'nothing of the last request is said').toHaveCount(0)
      const left = (await phone.locator('.pal-facts li').nth(2).innerText()).trim()
      expect(left, 'the new request\'s time left').toMatch(/\d+s$/)
      return `the phone shows the new request (${next.slice(0, 10)}…, ${left.split(/\s+/).pop()} left), its buttons enabled`
    })

    await steps.run('a-fingerprint-not-confirmed-sends-nothing', 'ui:developer', async () => {
      await cdp!.send('WebAuthn.setUserVerified', { authenticatorId, isUserVerified: false })
      let said = ''
      try {
        await phone.locator('.pal-ok').click()
        const msg = phone.locator('.pal-msg')
        await expect(msg, 'the phone says the approval did not go through').toBeVisible({ timeout: 30_000 })
        said = (await msg.innerText()).trim()
      } finally {
        await cdp!.send('WebAuthn.setUserVerified', { authenticatorId, isUserVerified: true }).catch(() => {})
      }
      expect(await status(next), 'nothing reached the registry').toBe('pending')
      await expect(other.locator('[data-testid="lg-push-wait"]'), 'the other device still waits').toBeVisible()
      // the person's words: their fingerprint was not confirmed and nothing was sent (not the browser's own error)
      expect(said, 'the phone says it in words').toMatch(/fingerprint was not confirmed.*nothing was sent/i)
      await expect(phone.locator('.pal-ok'), 'and the phone can ask again').toBeEnabled()
      return `"${said.slice(0, 100)}": the request still waits, the other device too`
    })

    await steps.run('the-phone-denies-and-the-other-device-says-so', 'ui:developer', async () => {
      await phone.locator('.pal-no').click()
      await expect(phone.locator('.pal-msg'), 'the phone says it denied').toHaveText(/sign-in denied/i, { timeout: 15_000 })
      await expect(other.locator('[data-testid="lg-push-wait"]'), 'the waiting ends').toBeHidden({ timeout: 20_000 })
      const alert = alertOn(other)
      await expect(alert, 'the other device says the phone denied it').toHaveText(/your phone denied this sign-in/i, { timeout: 10_000 })
      expect(await pinia<boolean>(other, 'auth', (s) => !!s.token), 'and holds no session').toBe(false)
      expect(await status(next)).toBe('denied')
      return `denied on the phone: the other device says "${(await alert.innerText()).trim().slice(0, 80)}", no session`
    })

    // a third device: the person stops waiting there, then signs in again and nobody answers
    const later = await device(browser, capture, opened, 'computer')
    await steps.run('stop-waiting-gives-the-form-back', 'ui:developer', async () => {
      const id = await signInAndWait(later, dev.email, dev.password)
      await expect(later.locator('[data-testid="lg-push-left"]'), 'the card says how long the request waits')
        .toHaveText(/waiting for your phone: [0-2]:\d\d left/i, { timeout: 5_000 })
      await later.locator('[data-testid="lg-push-stop"]').click()
      await expect(later.locator('[data-testid="lg-push-wait"]'), 'the waiting ends at once').toBeHidden({ timeout: 3_000 })
      await expect(later.locator('form button[type="submit"]'), 'the form is back').toBeEnabled({ timeout: 5_000 })
      expect(await alertOn(later).count(), 'nothing went wrong').toBe(0)
      expect(await pinia<boolean>(later, 'auth', (s) => !!s.token), 'no session').toBe(false)
      expect(await status(id), 'the request itself expires on its own').toBe('pending')
      return 'the card counted the request\'s time down; Stop waiting gave the form back at once, nothing signed in'
    })

    await steps.run('an-unanswered-sign-in-expires', 'ui:developer', async () => {
      const id = await signInAndWait(later, dev.email, dev.password)
      // nobody answers: the request lives 120 s on the registry, and the page's own wait ends with it
      await expect(later.locator('[data-testid="lg-push-wait"]'), 'the waiting ends').toBeHidden({ timeout: 170_000 })
      const alert = alertOn(later)
      await expect(alert, 'the device says the request ran out').toBeVisible({ timeout: 10_000 })
      const text = (await alert.innerText()).trim()
      expect(await pinia<boolean>(later, 'auth', (s) => !!s.token), 'no session').toBe(false)
      expect(await status(id), 'the registry\'s word for it').toBe('expired')
      // what happened and what to do next, not the bare state
      expect(text, 'the device says what to do next').toMatch(/not approved in time.*sign in again/i)
      return `unanswered: "${text.slice(0, 120)}" (registry: expired)`
    })
  } finally {
    if (cdp && authenticatorId) await (cdp as CDPSession).send('WebAuthn.removeVirtualAuthenticator', { authenticatorId }).catch(() => {})
    for (const c of opened) await c.close().catch(() => {})
  }
  await settle(page)
})
