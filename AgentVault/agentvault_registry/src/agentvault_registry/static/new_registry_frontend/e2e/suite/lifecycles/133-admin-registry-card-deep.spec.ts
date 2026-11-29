/**
 * Admin → Registry card, every section the editor saves (§FESUITE, agentvault2-5b, 2026-10-15; his list of views for deep
 * tests, through agentvault2-61). 87 edits the description and puts it back; this edits one field in each of the other
 * sections at once (tags, the operator's timezone, a commitment, a link), checks the public card carries all four and is
 * signed again with a key the registry publishes, then puts every field back through the editor and checks the WHOLE
 * card is as it was. Then the refusals: a link that is not http(s) is refused and changes nothing, and half a coordinate
 * pair is refused before anything is sent. The place search fills the coordinates (where the frame searches places).
 * Rotating the signing key is a federation event for every peer that caches the key: NOT MEASURED from a page test.
 * The frame admin is shared: logged in over the API, never signed out; whatever the page leaves changed, the finally
 * block puts back through the API.
 */
import type { Page } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { NotMeasuredHere } from '../support/steps'
import { seedSession } from '../support/accounts'
import { RUN_ID, adminCredentials } from '../support/env'
import { firstOf, openRoute } from '../support/ui'

/** the card's sections the editor saves */
const SECTIONS = ['display_name', 'description', 'tags', 'operator', 'visual', 'links', 'commitments']

function moved(a: any, b: any, at = ''): string[] {
  // absent and null say the same (the editor writes nulls for the fields it leaves empty)
  if ((a === undefined || a === null || a === '') && (b === undefined || b === null || b === '')) return []
  if (JSON.stringify(a) === JSON.stringify(b)) return []
  if (a && b && typeof a === 'object' && typeof b === 'object' && !Array.isArray(a) && !Array.isArray(b)) {
    const keys = new Set([...Object.keys(a), ...Object.keys(b)])
    return [...keys].flatMap((k) => moved(a[k], b[k], at ? `${at}.${k}` : k))
  }
  return [`${at}: ${JSON.stringify(a)?.slice(0, 60)} -> ${JSON.stringify(b)?.slice(0, 60)}`]
}

/** Save, wait for the save to finish (the button comes back), then read what the editor said. */
const saved = async (page: Page) => {
  await page.locator('.rc-btn-save').click()
  await expect(page.locator('.rc-btn-save'), 'the save finishes').toBeEnabled({ timeout: 30_000 })
  if (await page.locator('.rce-status-error').isVisible()) return `refused: ${(await page.locator('.rce-status-error').innerText()).trim().slice(0, 160)}`
  if (await page.locator('.rce-status-success').isVisible()) return 'saved'
  return 'no outcome shown'
}

test('admin_registry_card_every_section', async ({ page, context, steps, api, a11y, capture }) => {
  test.setTimeout(8 * 60_000)
  const admin = adminCredentials()
  if (!admin) {
    steps.notMeasured('admin-card-sections', 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
    test.skip(true, 'no admin credentials')
  }
  const token = await api.login(admin!.email, admin!.password)
  await seedSession(context, token)
  const read = async () => (await api.json('GET', '/api/v1/admin/registry-card', { token })).body || {}
  const pub = async () => (await api.json('GET', '/.well-known/registry-card.json')).body || {}
  const before = await read()
  const snapshot = Object.fromEntries(SECTIONS.map((k) => [k, before[k]]))
  const pubBefore = await pub()
  const original = {
    tags: (before.tags || []) as string[],
    timezone: String(before.operator?.timezone || ''),
    support: before.commitments?.support_response_hours ?? null,
    docs: String(before.links?.docs || ''),
  }
  const tag = `fesuite-${RUN_ID.slice(-6)}`.toLowerCase()
  const edited = {
    tags: [...original.tags, tag],
    timezone: original.timezone === 'Europe/Berlin' ? 'Asia/Singapore' : 'Europe/Berlin',
    support: original.support === 48 ? 47 : 48,
    docs: `https://docs.example.org/${tag}`,
  }
  let dirty = false

  const fillAll = async (v: typeof edited | typeof original) => {
    await page.locator('#rc-desc-tags-tags-label').fill(v.tags.join(', '))
    await page.locator('#rc-operator-timezone').fill(v.timezone)
    await page.locator('#rc-commitments-support-response').fill(v.support == null ? '' : String(v.support))
    await page.locator('#rc-link-docs').fill(v.docs)
  }

  try {
    await steps.run('the-editor-reads-the-card', 'ui:admin', async () => {
      expect(await openRoute(page, '/admin/registry-card')).toBe('/admin/registry-card')
      await expect(page.locator('#rc-desc-tags-description'), 'the editor read the card').toHaveValue(String(before.description || ''), { timeout: 20_000 })
      await expect(page.locator('#rc-desc-tags-tags-label')).toHaveValue(original.tags.join(', '))
      await expect(page.locator('#rc-operator-timezone')).toHaveValue(original.timezone)
      await expect(page.locator('#rc-link-docs')).toHaveValue(original.docs)
      const kid = String(before.signature?.kid || '')
      if (kid) await expect(page.locator('.rc-section').filter({ hasText: kid }), 'the signing key it shows').toHaveCount(1)
      await a11y(page, 'admin-registry-card')
      return `read: ${original.tags.length} tags, timezone ${original.timezone || 'none'}, support ${original.support ?? 'none'} h, docs ${original.docs ? 'set' : 'none'}; key ${kid || 'none'}`
    })

    await steps.run('one-field-in-each-section-reaches-the-public-card', 'ui:admin', async () => {
      dirty = true
      await fillAll(edited)
      expect(await saved(page), 'the editor saves').toBe('saved')
      const p = await pub()
      expect({ tags: p.tags, timezone: p.operator?.timezone, support: p.commitments?.support_response_hours, docs: p.links?.docs },
        'the public card carries every edit').toEqual({ tags: edited.tags, timezone: edited.timezone, support: edited.support, docs: edited.docs })
      expect(JSON.stringify(p.signature), 'the card is signed again').not.toBe(JSON.stringify(pubBefore.signature))
      let jwks = await api.json('GET', '/.well-known/registry-jwks.json')
      if (jwks.status !== 200) jwks = await api.json('GET', '/registry-jwks.json')
      const kids = ((jwks.body?.keys || []) as any[]).map((k) => String(k.kid))
      expect(kids, `the signing key is one the registry publishes (${jwks.status})`).toContain(String(p.signature?.kid))
      return `tags +${tag}, timezone ${edited.timezone}, support ${edited.support} h, docs set; signed again with ${p.signature?.kid}`
    })

    await steps.run('put-back-the-whole-card-is-as-it-was', 'ui:admin', async () => {
      await page.locator('.rc-btn-reload').click()
      await expect(page.locator('#rc-operator-timezone'), 'the editor reads the edit back').toHaveValue(edited.timezone, { timeout: 15_000 })
      await fillAll(original)
      expect(await saved(page), 'the editor saves').toBe('saved')
      const after = await read()
      const diff = SECTIONS.flatMap((k) => moved(snapshot[k], after[k], k))
      if (!diff.length) dirty = false
      expect(diff, 'every section the editor saves is as it was').toEqual([])
      return 'put back: every section the editor saves is unchanged'
    })

    await steps.run('a-link-that-is-not-http-is-refused', 'ui:admin', async () => {
      await page.locator('.rc-btn-reload').click()
      await expect(page.locator('#rc-link-docs')).toHaveValue(original.docs, { timeout: 15_000 })
      capture.allow(/^PUT \/api\/v1\/admin\/registry-card$/, 422, 'the javascript: link this step asks the registry to refuse')
      await page.locator('#rc-link-docs').fill('javascript:alert(1)')
      const outcome = await saved(page)
      if (outcome === 'saved') dirty = true
      expect(outcome, 'the editor says it was refused').toMatch(/^refused/)
      expect(String((await pub()).links?.docs || ''), 'the public card is unchanged').toBe(original.docs)
      await page.locator('.rc-btn-reload').click()
      await expect(page.locator('#rc-link-docs'), 'Reload drops the draft').toHaveValue(original.docs, { timeout: 15_000 })
      return outcome
    })

    await steps.run('half-a-coordinate-pair-is-refused-before-sending', 'ui:admin', async () => {
      const lat = page.locator('#rc-location-latitude')
      const lng = page.locator('#rc-location-longitude')
      const had = (await lat.inputValue()) !== ''
      if (had) await lat.fill('')
      else { await lat.fill('10'); await lng.fill('') }
      let sent = 0
      const count = (r: any) => { if (new URL(r.url()).pathname === '/api/v1/admin/registry-card' && r.method() === 'PUT') sent++ }
      page.on('request', count)
      const outcome = await saved(page)
      page.off('request', count)
      expect(outcome, 'the editor asks for both or neither').toMatch(/both latitude and longitude/i)
      expect(sent, 'nothing was sent').toBe(0)
      await page.locator('.rc-btn-reload').click()
      return outcome
    })

    await steps.run('the-place-search-fills-the-coordinates', 'ui:admin', async () => {
      await expect(page.locator('#rc-link-docs')).toHaveValue(original.docs, { timeout: 15_000 })
      await page.locator('.rc-loc-search input').fill('Berlin')
      await page.getByTestId('rc-geo-search').click()
      const i = await firstOf(page, [page.locator('.rc-loc-result').first(), page.getByTestId('rc-geo-none'),
        page.getByTestId('rc-geo-off'), page.getByTestId('rc-geo-failed')], 30_000)
      if (i === 2) return new NotMeasuredHere('this frame does not search places (the page says so)')
      expect(i, 'a search for Berlin finds a place').toBe(0)
      await page.locator('.rc-loc-result').first().click()
      const lat = Number(await page.locator('#rc-location-latitude').inputValue())
      const lng = Number(await page.locator('#rc-location-longitude').inputValue())
      expect(lat, 'Berlin\'s latitude').toBeGreaterThan(52)
      expect(lat).toBeLessThan(53)
      expect(lng, 'Berlin\'s longitude').toBeGreaterThan(13)
      expect(lng).toBeLessThan(14)
      await expect(page.locator('#rc-location-location-label'), 'and a label').not.toHaveValue('')
      await page.locator('.rc-btn-reload').click()
      return `filled ${lat.toFixed(3)}, ${lng.toFixed(3)} (not saved: Reload dropped it)`
    })

    await steps.run('rotating-the-signing-key', 'ui:admin', async () =>
      new NotMeasuredHere('a rotation is a federation event for every peer that caches this frame\'s key: never from a page test'))
  } finally {
    if (dirty) {
      const put = await api.json('PUT', '/api/v1/admin/registry-card', { token, body: {
        // the operator block merges a subset (the editor's own way); links and commitments go back whole
        tags: original.tags,
        operator: { timezone: original.timezone || null },
        commitments: before.commitments || {},
        links: before.links || {},
      } })
      if (put.status >= 300) throw new Error(`the card could not be put back (${put.status}): ${JSON.stringify(put.body).slice(0, 200)}`)
    }
  }
})
