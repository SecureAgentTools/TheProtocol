/**
 * The admin's release channel page, driven (§FESUITE, agentvault2-5b, 2026-10-15; his list of views for deep tests,
 * through agentvault2-61). 71 reads it once; this presses what it offers. The frame admin is shared: logged in over the
 * API, never signed out.
 *   - What the page says is what the registry says (GET /admin/release-channel/status): the version this registry runs
 *     (and, without a kit, the public registry card's software version), the channel's verdict, the public pull, the
 *     newest release.
 *   - Check now runs a check: the last check moves and the page shows the new verdict. Where the checker is off the
 *     button is disabled and the card says why (the check NOT MEASURED).
 *   - A rollout window: Save waits for a time; a window a month out with a note is saved, and the page and the status
 *     agree on it (the version, the instant in UTC, the note, who set it); the host command names the scheduled version;
 *     cleared, it is gone from both. A window someone else set is never touched (NOT MEASURED).
 *   - On a phone: nothing wider than the screen, and every control comes free for a finger.
 */
import { test, expect } from '../support/fixtures'
import { NotMeasuredHere } from '../support/steps'
import { seedSession } from '../support/accounts'
import { PREFIX, adminCredentials } from '../support/env'
import { openRoute } from '../support/ui'
import { sideScroll } from '../support/pages'
import { expectReachable } from '../support/hygiene'

const STATUS = '/api/v1/admin/release-channel/status'
const SCHEDULE = '/api/v1/admin/release-channel/schedule'

type Status = Record<string, any>

/** The page's own verdict rule (AdminReleaseChannel.vue), from a status the registry answered. */
function verdictOf(s: Status): string {
  if (!s.enabled) return 'disabled'
  if (s.last_outcome !== 'ok') return s.last_outcome || 'never'
  if (s.comparable === false) return 'unknown'
  return s.update_available ? 'behind' : 'current'
}

/** The page's own rule for what a window can be scheduled for (AdminReleaseChannel.vue since V0635): the releases newer
 *  than this registry. The newest is not one of them once this registry runs it, and the rail refuses those too (the
 *  rule before V0635 added the newest to the list as well, an older one included). */
function candidatesOf(s: Status): string[] {
  return (s.newer || []).map((r: any) => String(r.version))
}

test('admin_release_channel_driven', async ({ page, context, steps, api, a11y }) => {
  test.setTimeout(6 * 60_000)
  const admin = adminCredentials()
  if (!admin) {
    steps.notMeasured('admin-release-channel', 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
    test.skip(true, 'no admin credentials')
  }
  const token = await api.login(admin!.email, admin!.password)
  await seedSession(context, token)
  const status = async (): Promise<Status> => {
    const r = await api.json('GET', STATUS, { token })
    if (r.status !== 200) throw new Error(`the release channel status (${r.status}): ${JSON.stringify(r.body).slice(0, 160)}`)
    return r.body || {}
  }
  const note = `${PREFIX} window`
  let ours = false

  try {
    await steps.run('the-page-says-what-the-registry-says', 'ui:admin', async () => {
      expect(await openRoute(page, '/admin/release-channel')).toBe('/admin/release-channel')
      await expect(page.getByTestId('rc-running'), 'the running card').toBeVisible({ timeout: 20_000 })
      const s = await status()
      const running = String(s.running?.kit_version || s.running?.software_version || '')
      await expect(page.getByTestId('rc-running').locator('.rc-value'), 'the version it runs').toHaveText(running || 'unknown')
      const card = await api.json('GET', '/.well-known/registry-card.json')
      const sw = String(card.body?.identity?.software_version || '')
      if (!s.running?.kit_version) expect(running, 'without a kit, the running version is the public card\'s').toBe(sw)
      const verdict = verdictOf(s)
      await expect(page.getByTestId('rc-verdict'), 'the channel\'s verdict').toHaveAttribute('data-verdict', verdict)
      await expect(page.getByTestId('rc-pull').locator('.rc-value'), 'the public pull').toHaveText(s.public_pull ? 'on' : 'off')
      if (s.latest?.version) await expect(page.getByTestId('rc-latest'), 'the newest release').toContainText(String(s.latest.version))
      else await expect(page.getByTestId('rc-latest'), 'no newest release, no card').toHaveCount(0)
      await a11y(page, 'admin-release-channel')
      return `runs ${running || 'unknown'}${s.running?.kit_version ? ' (kit)' : ` (the card says ${sw})`}; verdict ${verdict}; ` +
        `public pull ${s.public_pull ? 'on' : 'off'}; newest ${s.latest?.version || 'none'}; ${candidatesOf(s).length} to schedule`
    })

    await steps.run('check-now-runs-a-check', 'ui:admin', async () => {
      const before = await status()
      const button = page.getByTestId('rc-check')
      if (!before.enabled) {
        await expect(button, 'no check where the checker is off').toBeDisabled()
        await expect(page.getByTestId('rc-verdict'), 'the card says why').toContainText(/checker is off/i)
        return new NotMeasuredHere('the checker is off on this registry (RELEASE_CHANNEL_CHECK_ENABLED): the button is disabled and the card says so')
      }
      const asked = page.waitForResponse((r) => new URL(r.url()).pathname === '/api/v1/admin/release-channel/check'
        && r.request().method() === 'POST', { timeout: 90_000 })
      await button.click()
      const resp = await asked
      expect(resp.status(), 'the registry ran the check').toBe(200)
      const after = await status()
      const t0 = Date.parse(before.last_check_at || '1970-01-01T00:00:00Z')
      expect(Date.parse(after.last_check_at || ''), 'the last check moved').toBeGreaterThan(t0)
      await expect(page.getByTestId('rc-verdict'), 'the page shows the new verdict').toHaveAttribute('data-verdict', verdictOf(after))
      await expect(button, 'the button is back').toBeEnabled({ timeout: 15_000 })
      await expect(page.getByTestId('rc-error'), 'no error line').toHaveCount(0)
      return `checked at ${after.last_check_at}: ${after.last_outcome}${after.last_error ? ` (${String(after.last_error).slice(0, 80)})` : ''}; verdict ${verdictOf(after)}`
    })

    await steps.run('a-rollout-window-saved-and-cleared', 'ui:admin', async () => {
      const s = await status()
      if (s.schedule) {
        return new NotMeasuredHere(`a window is already set (${s.schedule.version}, ${s.schedule.at}): someone else's, never touched`)
      }
      if (!candidatesOf(s).length) {
        await expect(page.getByTestId('rc-schedule'), 'the page says so').toContainText(/nothing to schedule/i)
        return new NotMeasuredHere(s.latest?.version
          ? `the channel lists no release newer than this registry (the newest, ${s.latest.version}, is not): the page says there is nothing to schedule`
          : 'the channel lists no release for this registry: the page says there is nothing to schedule')
      }
      const save = page.getByTestId('rc-save')
      await page.getByTestId('rc-at').fill('')
      await expect(save, 'Save waits for a time').toBeDisabled()
      // a month out, on a whole minute, in the browser's own time (a datetime-local field is local time)
      const when = await page.evaluate(() => {
        const d = new Date(Date.now() + 30 * 86_400_000)
        d.setSeconds(0, 0)
        const p = (n: number) => String(n).padStart(2, '0')
        return { local: `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`,
          iso: d.toISOString().replace(/\.\d{3}Z$/, 'Z') }
      })
      const version = await page.getByTestId('rc-version').inputValue()
      expect(candidatesOf(s), 'the version offered is one the channel lists').toContain(version)
      await page.getByTestId('rc-at').fill(when.local)
      await page.getByTestId('rc-note').fill(note)
      await expect(save, 'Save is offered').toBeEnabled()
      const put = page.waitForResponse((r) => new URL(r.url()).pathname === SCHEDULE && r.request().method() === 'PUT')
      ours = true
      await save.click()
      expect((await put).status(), 'the registry took the window').toBe(200)
      const held = (await status()).schedule || {}
      expect({ version: held.version, at: held.at, note: held.note }, 'the registry holds the window as asked').toEqual({ version, at: when.iso, note })
      expect(String(held.set_by || '').toLowerCase(), 'set by the admin who saved it').toBe(admin!.email.toLowerCase())
      const shown = page.getByTestId('rc-scheduled')
      await expect(shown, 'the page shows the window').toContainText(version)
      await expect(shown, 'with its note').toContainText(note)
      const command = await page.getByTestId('rc-command').innerText().catch(() => '')
      if ((await status()).rollout_command) expect(command, 'the host command names the scheduled version').toContain(version)
      const del = page.waitForResponse((r) => new URL(r.url()).pathname === SCHEDULE && r.request().method() === 'DELETE')
      await page.getByTestId('rc-clear').click()
      expect((await del).status(), 'the registry cleared it').toBe(200)
      expect((await status()).schedule ?? null, 'the window is gone from the registry').toBeNull()
      ours = false
      await expect(shown, 'and from the page').toHaveCount(0)
      return `saved ${version} for ${when.iso} with a note; the page, the status and the host command agreed; cleared from both`
    })
  } finally {
    if (ours) {
      const s = await status().catch(() => null)
      if (s?.schedule?.note === note) await api.json('DELETE', SCHEDULE, { token })
    }
  }
})

test('admin_release_channel_on_a_phone @phone-only', async ({ page, context, steps, api, a11y }) => {
  test.setTimeout(3 * 60_000)
  const admin = adminCredentials()
  if (!admin) {
    steps.notMeasured('admin-release-channel-phone', 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
    test.skip(true, 'no admin credentials')
  }
  await seedSession(context, await api.login(admin!.email, admin!.password))
  await steps.run('the-page-fits-a-phone', 'ui:admin', async () => {
    expect(await openRoute(page, '/admin/release-channel')).toBe('/admin/release-channel')
    await expect(page.getByTestId('rc-running'), 'the running card').toBeVisible({ timeout: 20_000 })
    const side = await sideScroll(page)
    expect(side, 'nothing wider than the screen').toBeLessThanOrEqual(1)
    const reached: string[] = []
    for (const id of ['rc-check', 'rc-version', 'rc-at', 'rc-note', 'rc-save', 'rc-clear']) {
      const c = page.getByTestId(id)
      if (!await c.count()) continue
      await c.first().scrollIntoViewIfNeeded()
      await expectReachable(page, c, id)
      reached.push(id)
    }
    await a11y(page, 'admin-release-channel')
    return `fits ${page.viewportSize()?.width} px; reachable: ${reached.join(', ') || 'none shown'}`
  })
})
