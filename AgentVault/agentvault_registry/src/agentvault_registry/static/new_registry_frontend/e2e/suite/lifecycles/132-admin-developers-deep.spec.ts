/**
 * Admin → Developers, every action pressed (§FESUITE, agentvault2-5b, 2026-10-15; his list of views for deep tests,
 * through agentvault2-61). 43 only reads this page; this presses its doors, on ONE throwaway developer made for this run
 * (with an agent and an API key), never on anyone else. The frame admin is shared: logged in over the API, never signed
 * out, never changed.
 *   - Found by search, the row says what the registry holds (status, agent count); the status filters agree.
 *   - With emails hidden (the page's default), no door spells the developer's email out (the reset door already hides it).
 *   - Force-verify through its confirm: verified in the registry; the row stops offering it.
 *   - Suspend asks for a reason (10 characters), names the agents it cascades to, and locks the account: the
 *     developer's own token is refused. Reinstate through its confirm gives the account back (a fresh login works).
 *   - The reset door sends the reset mail (read in the mail catcher where the target has one).
 *   - A bundle quota set in the quota door is the registry's quota.
 *   - The drawer's tabs show the developer's agent and key; a permission (admin_support) granted in the drawer conveys
 *     exactly its authority (a support-only admin read answers 200), and taken back it no longer does (403).
 *   - Revoke API keys ends the key (it authenticates nothing); Soft delete waits for a 20-character reason and the typed
 *     email, then the registry holds the account deleted and its login is refused.
 */
import type { Page } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { NotMeasuredHere } from '../support/steps'
import { createAgentApi, registerDeveloper, seedSession } from '../support/accounts'
import { PREFIX, adminCredentials } from '../support/env'
import { confirmDialog, openRoute, settle, toast } from '../support/ui'
import { inbox, mailCatcherAbsent, nextMail } from '../support/mail'

const rowOf = (page: Page, name: string) => page.locator('tr.devs-row:not(.devs-row-skeleton)').filter({ hasText: name })
const door = (page: Page, title: RegExp) => page.locator('.devs-modal').filter({ hasText: title })

test('admin_developers_every_door', async ({ page, context, steps, api, a11y }) => {
  test.setTimeout(10 * 60_000)
  const admin = adminCredentials()
  if (!admin) {
    steps.notMeasured('admin-developers', 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
    test.skip(true, 'no admin credentials')
  }
  const subject = await registerDeveloper(api, 'admsubject')
  await createAgentApi(api, subject, 'adm-subject')
  const keyMade = await api.json('POST', '/api/v1/auth/api-keys', { token: subject.token, body: { key_name: `${PREFIX} key` } })
  if (keyMade.status >= 300) throw new Error(`the subject's API key (${keyMade.status}): ${JSON.stringify(keyMade.body).slice(0, 120)}`)
  const apiKey = String(keyMade.body?.plain_api_key || '')
  const adminToken = await api.login(admin!.email, admin!.password)
  await seedSession(context, adminToken)
  const found = await api.json('GET', `/api/v1/admin/developers?search=${encodeURIComponent(subject.email)}&limit=5`, { token: adminToken })
  const listed = (found.body?.developers || []) as any[]
  const id = Number(listed.find((d) => String(d.email).toLowerCase() === subject.email.toLowerCase())?.id || 0)
  if (!id) throw new Error(`the subject is not in the admin list (${found.status})`)
  const detail = async () => (await api.json('GET', `/api/v1/admin/developers/${id}`, { token: adminToken })).body || {}
  const asSubject = async (token: string) => (await api.json('GET', '/api/v1/developers/me', { token })).status
  const row = rowOf(page, subject.name)
  let verifyToast = ''

  await steps.run('found-by-search-the-row-says-what-the-registry-holds', 'ui:admin', async () => {
    expect(await openRoute(page, '/admin/developers')).toBe('/admin/developers')
    await page.locator('.devs-search').fill(subject.email)
    await expect(row, 'the subject\'s row').toHaveCount(1, { timeout: 20_000 })
    const d = await detail()
    const want = d.deleted_at ? 'deleted' : d.is_suspended ? 'suspended' : !d.is_verified ? 'unverified' : 'active'
    await expect(row.locator('.devs-sb'), 'its status').toHaveText(want)
    await expect(row.locator('td.devs-num'), 'its agent count').toHaveText(String(d.agent_count ?? 1))
    await a11y(page, 'admin-developers-search')
    return `${want}, ${d.agent_count} agent`
  })

  await steps.check('with-emails-hidden-no-door-spells-the-email', 'ui:admin', async () => {
    const shown = (await row.locator('.devs-email').innerText()).trim()
    if (shown.toLowerCase() === subject.email.toLowerCase()) return new NotMeasuredHere('the page shows emails in full here (the toggle is on)')
    const leaks: string[] = []
    const peek = async (button: RegExp, title: RegExp, cancel: () => Promise<void>) => {
      await row.locator('.devs-row-actions button').filter({ hasText: button }).click()
      const d = door(page, title)
      await expect(d, `the ${title} door`).toBeVisible()
      if ((await d.innerText()).toLowerCase().includes(subject.email.toLowerCase())) leaks.push(String(title))
      await cancel()
    }
    await peek(/suspend/i, /coordinated suspend/i, () => door(page, /coordinated suspend/i).locator('.devs-btn-ghost').click())
    await peek(/reset/i, /force password reset/i, () => door(page, /force password reset/i).locator('.devs-btn-ghost').click())
    await row.locator('.devs-name').click()
    await expect(page.locator('.devs-drawer-overlay'), 'the drawer').toBeVisible()
    await page.locator('.devs-drawer-footer button').filter({ hasText: /revoke api keys/i }).click()
    const rk = door(page, /revoke all api keys/i)
    await expect(rk).toBeVisible()
    if ((await rk.innerText()).toLowerCase().includes(subject.email.toLowerCase())) leaks.push('revoke all api keys')
    await rk.locator('.devs-btn-ghost').click()
    await page.locator('.devs-drawer-close').click()
    expect(leaks, 'the doors that spell the email out while the page hides emails').toEqual([])
    return 'the row, the suspend, reset and revoke doors all keep the email hidden'
  })

  await steps.run('force-verify-through-its-confirm', 'ui:admin', async () => {
    if ((await detail()).is_verified) return new NotMeasuredHere('the subject is verified already (this registry verifies at registration)')
    await row.locator('.devs-row-actions button').filter({ hasText: /verify/i }).click()
    await confirmDialog(page)
    const said = await toast(page, 'success', /verified/i)
    expect((await detail()).is_verified, 'the registry holds it verified').toBe(true)
    verifyToast = said
    await expect(row.locator('.devs-row-actions button').filter({ hasText: /verify/i }), 'no Verify any more').toHaveCount(0, { timeout: 15_000 })
    await expect(row.locator('.devs-sb')).toHaveText('active')
    return 'verified; the row reads active and stops offering Verify'
  })

  await steps.check('the-verify-toast-keeps-the-email-hidden', 'ui:admin', async () => {
    if (!verifyToast) return new NotMeasuredHere('no verify toast (the step before)')
    expect(verifyToast.toLowerCase().includes(subject.email.toLowerCase()), 'the toast spells the email out while the page hides emails').toBe(false)
    return 'the toast names no email'
  })

  await steps.run('suspend-wants-a-reason-and-locks-the-account', 'ui:admin', async () => {
    await row.locator('.devs-row-actions button').filter({ hasText: /suspend/i }).click()
    const d = door(page, /coordinated suspend/i)
    await expect(d).toBeVisible()
    const go = d.locator('.devs-btn-warn')
    await d.locator('textarea.devs-input').fill('too short')
    await expect(go, 'nine characters are not a reason').toBeDisabled()
    await expect(go, 'it names the agent it cascades to').toContainText(/cascade 1/i, { timeout: 15_000 })
    await d.locator('textarea.devs-input').fill(`${PREFIX}: the suite's own throwaway account`)
    await go.click()
    await expect(d, 'the door closes').toHaveCount(0, { timeout: 20_000 })
    expect((await detail()).is_suspended, 'the registry holds it suspended').toBe(true)
    const st = await asSubject(subject.token)
    expect([401, 403], `the developer's own token is refused (${st})`).toContain(st)
    await expect(row.locator('.devs-sb'), 'the row reads suspended').toHaveText('suspended', { timeout: 15_000 })
    return `suspended with its one agent; the developer's token answers ${st}`
  })

  await steps.run('reinstate-gives-the-account-back', 'ui:admin', async () => {
    await row.locator('.devs-row-actions button').filter({ hasText: /reinstate/i }).click()
    await confirmDialog(page)
    await expect.poll(async () => (await detail()).is_suspended, { timeout: 20_000, message: 'the registry lifts it' }).toBe(false)
    subject.token = await api.login(subject.email, subject.password)
    expect(await asSubject(subject.token), 'a fresh login works').toBe(200)
    await expect(row.locator('.devs-sb'), 'the row reads active').toHaveText('active', { timeout: 15_000 })
    return 'reinstated; the developer signs in again'
  })

  await steps.run('the-reset-door-sends-the-reset-mail', 'ui:admin', async () => {
    const absent = await mailCatcherAbsent()
    const before = absent ? new Set<string>() : await inbox(subject.email)
    await row.locator('.devs-row-actions button').filter({ hasText: /reset/i }).click()
    const d = door(page, /force password reset/i)
    await d.locator('.devs-btn-cyan').click()
    await toast(page, 'success', /reset/i)
    await expect(d, 'the door closes').toHaveCount(0)
    if (absent) return new NotMeasuredHere(`the console said it sent; the mail itself: ${absent}`)
    const mail = await nextMail(subject.email, /reset/i, before)
    return `the reset mail arrived ("${String((mail as any).subject || (mail as any).Subject || '').slice(0, 60)}")`
  })

  await steps.run('a-quota-set-in-its-door-is-the-registrys', 'ui:admin', async () => {
    await row.locator('.devs-row-actions button').filter({ hasText: /quota/i }).click()
    const count = page.locator('.dq-input').first()
    await expect(count, 'the quota door read the quota').toBeVisible({ timeout: 15_000 })
    const was = Number(await count.inputValue())
    const next = was === 7 ? 8 : 7
    await count.fill(String(next))
    const saved = page.waitForResponse((r) => new URL(r.url()).pathname === `/api/v1/admin/developers/${id}/quota` && r.request().method() === 'PATCH')
    await page.locator('.dq-btn--primary').click()
    expect((await saved).status(), 'the registry took it').toBeLessThan(300)
    const q = (await api.json('GET', `/api/v1/admin/developers/${id}/quota`, { token: adminToken })).body || {}
    expect(Number(q.max_bundle_count), 'the registry\'s quota').toBe(next)
    // the door closes itself on a save; Cancel only if it stayed open
    if (!await page.locator('.dq-input').first().waitFor({ state: 'detached', timeout: 10_000 }).then(() => true, () => false)) {
      await page.locator('.dq-btn--ghost').click()
    }
    return `bundle count ${was} -> ${next}, read back`
  })

  await steps.run('the-drawer-shows-the-agent-and-the-key', 'ui:admin', async () => {
    await row.locator('.devs-name').click()
    const drawer = page.locator('.devs-drawer-overlay')
    await expect(drawer).toBeVisible()
    const tab = (name: RegExp) => drawer.locator('.devs-drawer-tab').filter({ hasText: name })
    const d = await detail()
    const agentList = (d.agents || []) as any[]
    const keys = (d.api_keys || []) as any[]
    await tab(/agents/i).click()
    await expect(tab(/agents/i).locator('.devs-count'), 'the agents count').toHaveText(String(agentList.length))
    if (agentList[0]?.did) await expect(drawer, 'the agents tab lists the agent').toContainText(String(agentList[0].did).slice(-10), { timeout: 15_000 })
    await tab(/api keys|keys/i).click()
    await expect(tab(/api keys|keys/i).locator('.devs-count'), 'the keys count').toHaveText(String(keys.length))
    if (keys[0]?.key_prefix) await expect(drawer, 'the keys tab lists the key').toContainText(String(keys[0].key_prefix), { timeout: 15_000 })
    for (const other of [/profile/i, /auth/i, /roles/i, /activity/i, /mcp/i]) {
      await tab(other).click()
      await expect(drawer.locator('[data-testid="read-failed"], [data-read-failed]'), `the ${other} tab read`).toHaveCount(0)
    }
    await a11y(page, 'admin-developers-drawer')
    return `${agentList.length} agent and ${keys.length} key shown, as the registry holds; the other tabs read`
  })

  await steps.run('a-permission-granted-conveys-it-and-taken-back-does-not', 'ui:admin', async () => {
    const probe = async () => {
      const t = await api.login(subject.email, subject.password)
      subject.token = t
      return (await api.json('GET', '/api/v1/admin/broadcasts/overview', { token: t })).status
    }
    const before = await probe()
    expect(before, 'a developer without the flag is refused').toBe(403)
    const drawer = page.locator('.devs-drawer-overlay')
    await drawer.locator('.devs-drawer-tab').filter({ hasText: /permissions/i }).click()
    const box = drawer.locator('.devs-perm-row').filter({ hasText: 'admin_support' }).locator('input[type="checkbox"]')
    const save = drawer.locator('button').filter({ hasText: /save permissions/i })
    await box.check()
    await save.click()
    await expect.poll(async () => (await detail()).admin_support, { timeout: 15_000, message: 'the registry holds the flag' }).toBe(true)
    const granted = await probe()
    expect(granted, 'the flag conveys its read').toBe(200)
    // a read only admin_platform gives (the developer list itself is admin_support's: support looks developers up)
    const elsewhere = (await api.json('GET', '/api/v1/admin/release-channel/status', { token: subject.token })).status
    expect(elsewhere, 'and nothing beyond it (the release channel is admin_platform)').toBe(403)
    await box.uncheck()
    await save.click()
    await expect.poll(async () => (await detail()).admin_support, { timeout: 15_000, message: 'the registry drops it' }).toBe(false)
    const after = await probe()
    expect(after, 'taken back, the read is refused again').toBe(403)
    return `admin_support: ${before} -> ${granted} (the release channel still ${elsewhere}) -> ${after}`
  })

  await steps.run('revoke-api-keys-ends-the-key', 'ui:admin', async () => {
    if (!apiKey) return new NotMeasuredHere('the registry gave no key at creation')
    const keyStatus = async () => (await api.json('GET', '/api/v1/developers/me', { token: apiKey })).status
    expect(await keyStatus(), 'the key works before').toBe(200)
    const drawer = page.locator('.devs-drawer-overlay')
    await drawer.locator('.devs-drawer-footer button').filter({ hasText: /revoke api keys/i }).click()
    await door(page, /revoke all api keys/i).locator('.devs-btn-danger').click()
    await expect(door(page, /revoke all api keys/i), 'the door closes').toHaveCount(0, { timeout: 15_000 })
    const after = await keyStatus()
    expect([401, 403], `the key authenticates nothing (${after})`).toContain(after)
    return `the key answered 200, then ${after}`
  })

  await steps.run('soft-delete-wants-a-reason-and-the-typed-email', 'ui:admin', async () => {
    const drawer = page.locator('.devs-drawer-overlay')
    await drawer.locator('.devs-drawer-footer button').filter({ hasText: /soft delete/i }).click()
    const d = door(page, /soft delete developer/i)
    const go = d.locator('.devs-btn-danger')
    const inputs = d.locator('.devs-input')
    await inputs.nth(0).fill(`${PREFIX}: the suite's throwaway, done`)
    await inputs.nth(1).fill('not-the-email@example.invalid')
    await expect(go, 'a wrong email keeps it shut').toBeDisabled()
    await inputs.nth(1).fill(subject.email)
    await expect(go).toBeEnabled()
    await go.click()
    await expect(d, 'the door closes').toHaveCount(0, { timeout: 20_000 })
    await expect.poll(async () => !!(await detail()).deleted_at, { timeout: 15_000, message: 'the registry holds it deleted' }).toBe(true)
    const login = await api.json('POST', '/api/v1/auth/login', { form: { username: subject.email, password: subject.password } })
    expect(login.status, 'its login is refused').toBeGreaterThanOrEqual(400)
    return `deleted; its login answers ${login.status}`
  })
})
