/**
 * A confirmation approved with the phone's fingerprint, and one denied (§FESUITE, 2026-10-10; his batch "Pocket write
 * flows: approvals", with lifecycle 84's virtual authenticator as the phone's key). The Cockpit Card's human-in-the-loop:
 * a developer underwrites their agent with a mandate, an action under it asks for the developer's presence, and the
 * phone answers it. Set up over the API (each piece is another lifecycle's subject): the frame admin grants the
 * developer admin_support (the phone's Needs-you panel must not ask a support admin for the treasury's queue), the
 * developer turns on TOTP (the mandate is issued with a code), issues a mandate for contracts.engage to its agent (a
 * mandate names acts the registry asks about; a confirmation raised by hand names its own act), and raises two:
 *   - the phone (a Pixel-shaped page) enrols fingerprint signing in Pocket → Approvals; the first challenge is shown
 *     there with its facts, the Approve button waits out the read floor, then signs with the fingerprint: the mandate's
 *     evidence chain records it approved by WebAuthn, and the chain verifies;
 *   - the second is denied with a reason: the chain records it denied.
 * Red on V0591 by design: the outcome ("Approved.", "Denied.") lived inside the card and left with it when the queue
 * re-read, and Pocket's Needs-you panel asked the treasury admin's funding queue of this support admin (a 403).
 * Everything is taken back in afterEach (TOTP off, the mandate revoked, the grant withdrawn): the sweep signs in over the
 * API, which a 2FA account cannot. NOT MEASURED where the frame runs LIABILITY_MODE=off.
 */
import { randomUUID } from 'node:crypto'
import type { CDPSession } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { NotMeasuredHere } from '../support/steps'
import { createAgentApi, registerDeveloper, seedSession } from '../support/accounts'
import type { Developer } from '../support/accounts'
import { PREFIX, adminCredentials, deployedConsoleAtLeast } from '../support/env'
import { nextStepAfter, totp, totpStep } from '../support/totp'
import { openRoute, settle } from '../support/ui'

let cleanup: (() => Promise<void>) | null = null
test.afterEach(async () => {
  const c = cleanup
  cleanup = null
  if (c) await c()
})

async function developerId(api: any, dev: Developer): Promise<number> {
  const me = await api.json('GET', '/api/v1/developers/me', { token: dev.token })
  if (me.status !== 200) throw new Error(`developers/me answered ${me.status}`)
  return Number(me.body.id)
}

test('pocket_confirmations_approved_and_denied @phone-only', async ({ page, context, steps, api, capture }) => {
  test.setTimeout(8 * 60_000)
  const admin = adminCredentials()
  if (!admin) {
    steps.notMeasured('pocket-confirmations', 'ui:developer', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
    test.skip(true, 'no admin credentials')
  }
  const dev = await registerDeveloper(api, 'confirm')
  const agent = await createAgentApi(api, dev, 'confirm-agent')
  const adminToken = await api.login(admin!.email, admin!.password)
  const devId = await developerId(api, dev)
  let secret = ''
  let lastStep = 0
  let mandateId = ''
  const refs = { approve: `${PREFIX}-ok-${randomUUID().slice(0, 6)}`, deny: `${PREFIX}-no-${randomUUID().slice(0, 6)}` }
  const evidence = async () => {
    const r = await api.json('GET', `/api/v1/liability/mandates/${encodeURIComponent(mandateId)}`, { token: dev.token })
    return { ok: r.body?.chain_ok === true, rows: (r.body?.evidence || []) as any[] }
  }
  const event = async (ref: string) => (await evidence()).rows.filter((e) => e.action_ref === ref).map((e) => String(e.event_type))

  cleanup = async () => {
    if (mandateId) await api.json('POST', `/api/v1/liability/mandates/${encodeURIComponent(mandateId)}/revoke`, { token: dev.token, body: { reason: 'console suite cleanup' } })
    if (secret) {
      const step = await nextStepAfter(lastStep)
      await api.json('POST', '/api/v1/auth/2fa/disable', { token: dev.token, body: { password: dev.password, code: totp(secret, step) } })
    }
    await api.json('PUT', `/api/v1/admin/developers/${devId}/admin-flags`, { token: adminToken, body: { admin_support: false } })
  }

  const posture = await api.json('GET', '/api/v1/liability/posture', { token: dev.token })
  if (posture.status === 404) {
    steps.notMeasured('pocket-confirmations', 'ui:developer', 'the frame runs LIABILITY_MODE=off: no mandates, no confirmations')
    return
  }

  await steps.run('a-mandate-underwrites-the-agent', 'ui:developer', async () => {
    const g = await api.json('PUT', `/api/v1/admin/developers/${devId}/admin-flags`, { token: adminToken, body: { admin_support: true } })
    expect(g.status, `the grant (${JSON.stringify(g.body).slice(0, 120)})`).toBeLessThan(300)
    const s = await api.json('POST', '/api/v1/auth/2fa/setup', { token: dev.token, body: { password: dev.password } })
    secret = String(s.body?.secret || s.body?.data?.secret || '')
    expect(secret, 'the 2FA setup returns its secret').not.toBe('')
    lastStep = totpStep()
    const v = await api.json('POST', '/api/v1/auth/2fa/verify', { token: dev.token, body: { code: totp(secret, lastStep) } })
    expect(v.status, `2FA on (${JSON.stringify(v.body).slice(0, 120)})`).toBeLessThan(300)
    lastStep = await nextStepAfter(lastStep)
    const m = await api.json('POST', '/api/v1/liability/mandates', { token: dev.token, body: {
      agent_did: agent.did, scope: ['contracts.engage'], tier: 'T1', expires_in_days: 1, totp_code: totp(secret, lastStep) } })
    expect(m.status, `the mandate (${JSON.stringify(m.body).slice(0, 160)})`).toBeLessThan(300)
    mandateId = String(m.body?.id || m.body?.mandate_id || '')
    expect(mandateId).not.toBe('')
    return `mandate ${mandateId.slice(0, 10)}… for contracts.engage, signed with a TOTP code`
  })

  let cdp: CDPSession | null = null
  let authenticatorId = ''
  await seedSession(context, dev.token)
  try {
    await steps.run('the-phone-enrols-fingerprint-signing', 'ui:developer', async () => {
      cdp = await page.context().newCDPSession(page)
      await cdp.send('WebAuthn.enable', { enableUI: false })
      const base = { protocol: 'ctap2', ctap2Version: 'ctap2_1', transport: 'internal', hasResidentKey: true,
        hasUserVerification: true, isUserVerified: true, automaticPresenceSimulation: true }
      authenticatorId = await cdp.send('WebAuthn.addVirtualAuthenticator', { options: { ...base, hasPrf: true } } as any)
        .then((r: any) => r.authenticatorId as string)
        .catch(async () => ((await cdp!.send('WebAuthn.addVirtualAuthenticator', { options: base } as any)) as any).authenticatorId as string)
      await openRoute(page, '/pocket/approvals')
      // V0657 (d), D6-850: this account has 2FA on, so its FIRST device asks for a current authenticator code (428,
      // methods totp); Pocket asks for it in a prompt and sends the registration again with it. The 428 is the design.
      if (deployedConsoleAtLeast(657)) {
        capture.allow(/^POST \/api\/v1\/liability\/webauthn\/register$/, 428,
          'D6-850: a first device on an account with 2FA answers 428 until the authenticator code is sent')
        lastStep = await nextStepAfter(lastStep)
        const code = totp(secret, lastStep)
        page.once('dialog', (d) => { void d.accept(code) })
      }
      await page.getByRole('button', { name: /enable fingerprint signing/i }).click()
      await expect(page.getByText(/this device is enrolled\./i), 'the phone says it enrolled (PocketApprovals: enrolledDone)').toBeVisible({ timeout: 20_000 })
      return 'enrolled in Pocket → Approvals'
    })

    await steps.run('a-confirmation-approved-with-the-fingerprint', 'ui:developer', async () => {
      const c = await api.json('POST', '/api/v1/liability/challenges', { token: dev.token, body: {
        mandate_id: mandateId, action_type: 'support.act', action_ref: refs.approve, facts: { note: 'the console suite asks' } } })
      expect(c.status, `the challenge (${JSON.stringify(c.body).slice(0, 160)})`).toBeLessThan(300)
      await page.reload({ waitUntil: 'domcontentloaded' })
      const head = page.locator('[data-testid="dq-presentable"]')
      await expect(head, 'the phone shows the confirmation').toBeVisible({ timeout: 30_000 })
      await expect(head, 'with what it is for').toContainText(/support/i)
      const approve = page.locator('[data-testid="dq-approve"]')
      await expect(approve, 'Approve waits out the read floor, then opens').toBeEnabled({ timeout: 30_000 })
      await approve.click()
      await expect(page.locator('[data-testid="dq-msg"]'), 'the phone says it approved').toHaveText(/approved/i, { timeout: 30_000 })
      await expect.poll(() => event(refs.approve), { timeout: 20_000, message: 'the evidence chain records it approved' }).toContain('challenge_approved')
      const ev = await evidence()
      const row = ev.rows.find((e) => e.action_ref === refs.approve && e.event_type === 'challenge_approved')
      expect(String(row?.presence?.method || ''), 'by the device key').toMatch(/webauthn/i)
      expect(ev.ok, 'the chain verifies').toBe(true)
      return `approved with the fingerprint (${row?.presence?.method}); the evidence chain verifies`
    })

    await steps.run('a-confirmation-denied-with-a-reason', 'ui:developer', async () => {
      const c = await api.json('POST', '/api/v1/liability/challenges', { token: dev.token, body: {
        mandate_id: mandateId, action_type: 'support.act', action_ref: refs.deny, facts: { note: 'the console suite asks again' } } })
      expect(c.status).toBeLessThan(300)
      await page.reload({ waitUntil: 'domcontentloaded' })
      await expect(page.locator('[data-testid="dq-presentable"]'), 'the phone shows it').toBeVisible({ timeout: 30_000 })
      await page.locator('[data-testid="dq-deny"]').click()
      const reasons = page.locator('[data-testid="dq-deny-menu"] button')
      await expect(reasons.first(), 'deny asks why').toBeVisible({ timeout: 10_000 })
      await reasons.first().click()
      await expect(page.locator('[data-testid="dq-msg"]'), 'the phone says it denied, after the card left').toHaveText(/denied/i, { timeout: 30_000 })
      await expect.poll(() => event(refs.deny), { timeout: 20_000, message: 'the evidence chain records it denied' }).toContain('challenge_denied')
      expect((await evidence()).ok, 'the chain verifies').toBe(true)
      return 'denied with a reason; the chain records it and verifies'
    })
  } finally {
    if (cdp && authenticatorId) await (cdp as CDPSession).send('WebAuthn.removeVirtualAuthenticator', { authenticatorId }).catch(() => {})
  }
  await settle(page)
})
