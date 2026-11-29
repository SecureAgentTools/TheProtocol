/**
 * Pocket Frame's phone pairing (§POCKETPAIR, V0618: agentvault2-61's fix/pocket-pairing-scope 83573def; this lifecycle
 * agentvault2-5b, 2026-10-15). "Pair this phone" mints the phone's key on the canonical rail (POST /auth/api-keys), scoped
 * to 'mcp:tools' (since V0622, SEC-10, with the phone's own 'pocket:device' beside it) and expiring after 90 days, and shows
 * it once as the pairing code. A fresh developer, sandbox only:
 *   - the pairing code carries an avreg_ key, the page says when it expires, and the registry holds that key under the
 *     phone's name with the pairing's narrow scopes (['mcp:tools'], or since V0622 ['mcp:tools', 'pocket:device']) and an
 *     expiry about 90 days out;
 *   - the phone registers its push device with that key (POST /api/v1/devices/register, as the POCKET FRAME app does):
 *     the answer says the device is paired, and its row reads "paired key";
 *   - the paired key makes no other key: /auth/api-keys refuses it for want of 'keys:manage', /developers/me/apikeys
 *     refuses any scoped key, and the developer holds no new key after both;
 *   - removing the phone (its row's Remove, confirmed) revokes its key: the answer says so, the row is gone (a removal
 *     deletes it), and the key answers 401;
 *   - a second phone's key revoked from API Keys disables its device: that row stays, reads "key revoked", and is off.
 * Every key this lifecycle made is revoked at its end and every device it registered removed. The pairing code holds a
 * live key: it is read to act as the phone and never printed.
 */
import { test, expect } from '../support/fixtures'
import type { Page } from '@playwright/test'
import { registerDeveloper, seedSession } from '../support/accounts'
import { uniqueName } from '../support/env'
import { openRoute } from '../support/ui'

const KEYS = '/api/v1/auth/api-keys'
const MINE = '/api/v1/devices/mine'
const REGISTER = '/api/v1/devices/register'
const DAY = 86_400_000

// GET /auth/api-keys answers ApiKeyRead rows: the name a key was minted with is its `description`
type Key = { id: string | number; description?: string | null; scopes?: string[] | null; expires_at?: string | null; is_active?: boolean }
type Device = { id: string | number; label?: string | null; paired_key?: boolean; paired_key_active?: boolean; enabled?: boolean }

function listOf<T>(body: any, ...names: string[]): T[] {
  if (Array.isArray(body)) return body
  for (const n of names) if (Array.isArray(body?.[n])) return body[n]
  return []
}
const nameOf = (k: Key) => String(k.description ?? '')
const pairCard = (page: Page) => page.locator('section.pf-card').filter({ has: page.getByRole('heading', { name: /pair this phone/i }) })
const deviceRow = (page: Page, label: string) => page.locator('.pf-devlist .pf-dev').filter({ has: page.locator('.pf-dev-title', { hasText: label }) })

test('pocket_frame_pairing', async ({ page, context, steps, api, a11y }) => {
  test.setTimeout(6 * 60_000)
  const dev = await registerDeveloper(api, 'pairing')
  await seedSession(context, dev.token)
  const keys = async () => listOf<Key>((await api.json('GET', KEYS, { token: dev.token })).body, 'api_keys', 'keys', 'items')
  const devices = async () => listOf<Device>((await api.json('GET', MINE, { token: dev.token })).body, 'devices', 'items')
  const madeKeys = new Set<string>()
  const madeDevices = new Set<string>()

  /** Pair a phone from the page; the key comes out of the pairing code, as the phone reads it (never printed). */
  async function pair(label: string): Promise<{ apiKey: string; key: Key }> {
    expect(await openRoute(page, '/pocket-frame')).toBe('/pocket-frame')
    const card = pairCard(page)
    await card.getByRole('textbox', { name: 'Device label' }).fill(label)
    await card.getByRole('button', { name: /pair phone/i }).click()
    const pre = card.locator('.pf-pair-result .pf-pre')
    await expect(pre, 'the pairing code').toHaveCount(1, { timeout: 30_000 })
    const payload = JSON.parse((await pre.textContent()) || '{}')
    const apiKey = String(payload.api_key || '')
    expect(apiKey.startsWith('avreg_'), 'the pairing code carries an avreg_ key').toBe(true)
    expect(payload.label, 'the pairing code names the phone').toBe(label)
    const key = (await keys()).find((k) => nameOf(k) === `POCKET FRAME: ${label}`)
    expect(key, "the registry holds the key under the phone's name").toBeTruthy()
    madeKeys.add(String(key!.id))
    return { apiKey, key: key! }
  }

  /** The phone's own registration, as the POCKET FRAME app makes it, with the key it was paired with. */
  async function register(apiKey: string, label: string): Promise<Device> {
    const target = uniqueName('pair').replace(/[^A-Za-z0-9_-]/g, '').slice(0, 60)
    const r = await api.json('POST', REGISTER, { token: apiKey, body: { platform: 'android', rail: 'ntfy', target, label } })
    expect(r.status, `the phone registers with its paired key: ${JSON.stringify(r.body).slice(0, 160)}`).toBeLessThan(300)
    expect(r.body?.paired_key, 'the answer says the device is paired').toBe(true)
    const d = (await devices()).find((x) => x.label === label)
    expect(d, 'the device is listed for its owner').toBeTruthy()
    madeDevices.add(String(d!.id))
    return d!
  }

  const label1 = `${uniqueName('phone')} one`.slice(0, 60)
  const label2 = `${uniqueName('phone')} two`.slice(0, 60)
  let first: { apiKey: string; key: Key } | null = null

  try {
    await steps.run('pairing-mints-a-narrow-key-that-expires', 'ui:developer', async () => {
      first = await pair(label1)
      const expires = pairCard(page).getByTestId('pf-pair-expires')
      await expect(expires, 'the page says when the key expires').toBeVisible()
      // V0618-V0621: ['mcp:tools'] alone; since V0622 (SEC-10) the phone's own scope beside it, the one that registers its
      // push device. Either is the pairing's narrow key; anything else (a '*' key, a missing scope) is not.
      const scopes = [...(first.key.scopes || [])].sort()
      expect([JSON.stringify(['mcp:tools']), JSON.stringify(['mcp:tools', 'pocket:device'])],
        `the phone's key holds the pairing's narrow scopes (it holds ${JSON.stringify(scopes)})`).toContain(JSON.stringify(scopes))
      const days = (Date.parse(String(first.key.expires_at || '')) - Date.now()) / DAY
      expect(days, 'it expires about 90 days out').toBeGreaterThan(89)
      expect(days).toBeLessThan(91)
      await a11y(page, 'pocket-frame-paired')
      return `a key scoped to ${scopes.join(' + ')}, expiring in ${Math.round(days)} days; the page says "${((await expires.textContent()) || '').trim()}"`
    })

    await steps.run('the-phone-registers-with-its-key', 'ui:developer', async () => {
      await register(first!.apiKey, label1)
      expect(await openRoute(page, '/pocket-frame')).toBe('/pocket-frame')
      const tag = deviceRow(page, label1).locator('.pf-tag[data-paired]')
      await expect(tag, 'the device row says it is paired').toHaveAttribute('data-paired', 'active', { timeout: 20_000 })
      await expect(tag).toHaveText('paired key')
      return 'the registration answered paired_key: true; the row reads "paired key"'
    })

    await steps.run('the-paired-key-makes-no-other-key', 'ui:developer', async () => {
      const before = (await keys()).length
      // the refusal is the mint rule's (V0618: 'keys:manage', and any scoped key on /developers/me/apikeys) or, since
      // V0619 (D6-514), the MCP key's own reach, which answers first: an mcp:tools key reaches the REST API through the
      // MCP tools only, and directly only the device registration. Either is a refusal of this key; anything else is not.
      const a = await api.json('POST', KEYS, { token: first!.apiKey, body: { key_name: `${label1} more` } })
      expect(a.status, '/auth/api-keys refuses the paired key').toBe(403)
      expect(JSON.stringify(a.body)).toMatch(/keys:manage|scoped to MCP/i)
      const b = await api.json('POST', '/api/v1/developers/me/apikeys', { token: first!.apiKey, body: { description: `${label1} more` } })
      expect(b.status, '/developers/me/apikeys refuses the paired key').toBe(403)
      expect(JSON.stringify(b.body)).toMatch(/scoped API key cannot create|scoped to MCP/i)
      expect((await keys()).length, 'the developer holds no new key').toBe(before)
      const why = /scoped to MCP/i.test(JSON.stringify(a.body)) ? "the MCP key's reach" : 'the mint rule'
      return `both mint rails answered 403 to the paired key (${why}); no key was made`
    })

    await steps.run('removing-the-phone-revokes-its-key', 'ui:developer', async () => {
      expect(await openRoute(page, '/pocket-frame')).toBe('/pocket-frame')
      const row = deviceRow(page, label1)
      await expect(row).toHaveCount(1, { timeout: 20_000 })
      await row.getByRole('button', { name: 'Remove device' }).click()
      const dialog = page.getByRole('dialog', { name: 'Remove push device?' })
      await expect(dialog, 'the confirmation says the key goes with the phone').toContainText(/revoke the key/i)
      const gone = page.waitForResponse((r) => /^\/api\/v1\/devices\/[^/]+$/.test(new URL(r.url()).pathname) && r.request().method() === 'DELETE')
      await dialog.getByRole('button', { name: 'Remove device' }).click()
      const resp = await gone
      expect(resp.status(), 'the registry removed the device').toBeLessThan(300)
      expect((await resp.json()).paired_key_revoked, 'and revoked its key').toBe(true)
      await expect(deviceRow(page, label1), 'the row is gone').toHaveCount(0, { timeout: 20_000 })
      const after = await api.json('GET', MINE, { token: first!.apiKey })
      expect(after.status, 'the removed phone\'s key no longer opens anything').toBe(401)
      return 'removed: paired_key_revoked true, the row gone, the key answers 401'
    })

    await steps.run('a-key-revoked-from-api-keys-disables-its-phone', 'ui:developer', async () => {
      const second = await pair(label2)
      const d = await register(second.apiKey, label2)
      const r = await api.json('DELETE', `${KEYS}/${second.key.id}`, { token: dev.token })
      expect(r.status, `the key is revoked from API Keys: ${JSON.stringify(r.body).slice(0, 160)}`).toBeLessThan(300)
      expect(Number(r.body?.devices_disabled), 'its device is disabled with it').toBeGreaterThanOrEqual(1)
      const held = (await devices()).find((x) => String(x.id) === String(d.id))
      expect(held, 'the device stays listed').toBeTruthy()
      expect({ enabled: held!.enabled, paired_key_active: held!.paired_key_active }).toEqual({ enabled: false, paired_key_active: false })
      expect(await openRoute(page, '/pocket-frame')).toBe('/pocket-frame')
      const tag = deviceRow(page, label2).locator('.pf-tag[data-paired]')
      await expect(tag, 'the row says its key was revoked').toHaveAttribute('data-paired', 'revoked', { timeout: 20_000 })
      await expect(tag).toHaveText('key revoked')
      return `revoked from API Keys: devices_disabled ${r.body?.devices_disabled}; the row stays, off, and reads "key revoked"`
    })
  } finally {
    // nothing this lifecycle made outlives it: every key revoked, every device removed
    for (const k of await keys().catch(() => [] as Key[])) {
      if (madeKeys.has(String(k.id)) && k.is_active !== false) await api.json('DELETE', `${KEYS}/${k.id}`, { token: dev.token }).catch(() => {})
    }
    for (const d of await devices().catch(() => [] as Device[])) {
      if (madeDevices.has(String(d.id))) await api.json('DELETE', `/api/v1/devices/${d.id}`, { token: dev.token }).catch(() => {})
    }
  }
})
