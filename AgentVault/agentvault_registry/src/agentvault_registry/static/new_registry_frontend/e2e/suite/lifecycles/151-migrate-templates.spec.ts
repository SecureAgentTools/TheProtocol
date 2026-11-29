/**
 * Migrate a system (V0664 M8, order gwo_ff0de5e27453113ac5ff230f; the contract's "What a person sees" 2, 3 and the
 * hints of 1): a visitor with no session meets the template gallery at #/migrate and a free template's page with its
 * files and its "Try it free" commands; a paid template's files stay locked to the visitor; a member acting as an agent
 * sees Buy on it. The hints that point at Migrate follow the registry's workflow_templates_enabled: shown while it is on,
 * gone while it reads off (the off read is the registry-config answer with only that field changed, so the console's own
 * handling is what is measured; no frame of the sandbox runs with the library off).
 *
 * The templates are this lifecycle's own: a bonded agent of one developer publishes a free one and one at a price
 * (publishing passes the reputation bond gate), from the SDK's own kit skeleton (support/migrateKit.ts). Nothing is
 * bought here; the money of a purchase and a fork is the M8 drive's, measured on the ledger. At the end both templates
 * are set private, so the gallery is left as it was found.
 */
import { test, expect } from '../support/fixtures'
import { agentBalance, seedSession } from '../support/accounts'
import { bondFrom, partyWith, seedVault, stillFrame, waitActing } from '../support/commerce'
import { uniqueName } from '../support/env'
import { MIGRATE_KIT } from '../support/migrateKit'
import { openRoute } from '../support/ui'

const PRICE = 3

test('migrate_templates_for_a_visitor_and_a_member', async ({ page, context, steps, api, a11y, capture }) => {
  test.setTimeout(6 * 60_000)
  const cfg = (await api.json('GET', '/api/v1/public/registry-config')).body || {}
  if (cfg.workflow_templates_enabled !== true) {
    steps.notMeasured('migrate-templates', 'ui:public', `workflow_templates_enabled reads ${JSON.stringify(cfg.workflow_templates_enabled)} on this frame: the library is off, so its pages are not served`)
    return
  }
  // a visitor's read of a paid template's files is refused by design (402: buy it first)
  capture.allow(/\/api\/v1\/workflow-templates\/[^/]+\/versions\/\d+(\/kit)?$/, 402, 'a paid template keeps its files from whoever has not bought it')

  const pub = await partyWith(api, 'mgpub', 2)
  const [W, U] = pub.agents
  const buyer = await partyWith(api, 'mgbuy', 1)
  const [B] = buyer.agents
  const made: string[] = []

  const publish = async (title: string, price: number): Promise<string> => {
    const body: any = { slug: uniqueName('mg').toLowerCase().replace(/[^a-z0-9-]/g, '-').slice(0, 60), title,
      summary: 'A fesuite lifecycle template (invented rows only)', visibility: 'public',
      pricing_model: price ? 'purchase' : 'free', price: price || 0, files: MIGRATE_KIT }
    const c = await api.json('POST', '/api/v1/workflow-templates', { token: U.token, body })
    if (c.status !== 201) throw new Error(`create answered ${c.status}: ${JSON.stringify(c.body).slice(0, 240)}`)
    const tid = String(c.body.template_id || c.body.id)
    made.push(tid)
    const p = await api.json('POST', `/api/v1/workflow-templates/${tid}/versions/1/publish`, { token: U.token })
    if (p.status >= 300) throw new Error(`publish answered ${p.status}: ${JSON.stringify(p.body).slice(0, 240)}`)
    return tid
  }

  let freeId = ''
  let paidId = ''
  const freeTitle = uniqueName('Customers to a new table')
  const paidTitle = uniqueName('Customers, the paid copy')

  try {
    await steps.run('a-bonded-agent-publishes-two-templates', 'ui:developer', async () => {
      await expect.poll(() => agentBalance(api, W.token), { timeout: 45_000, message: 'the wallet holds its grant' }).toBeGreaterThan(250)
      await bondFrom(api, pub.dev, U.did, W.did)
      freeId = await publish(freeTitle, 0)
      paidId = await publish(paidTitle, PRICE)
      return `bonded; free ${freeId}, paid ${paidId} at ${PRICE}`
    })

    await steps.run('a-visitor-meets-the-gallery', 'ui:public', async () => {
      await openRoute(page, '/migrate')
      await expect(page.locator('[data-testid="mg-steps"]'), 'the three steps are on the page').toBeVisible({ timeout: 30_000 })
      await expect(page.locator('[data-testid="mg-gallery"]')).toBeVisible({ timeout: 30_000 })
      await expect(page.locator(`[data-testid="mg-card-${freeId}"]`), 'the free template is in the gallery').toBeVisible({ timeout: 30_000 })
      await expect(page.locator(`[data-testid="mg-card-${paidId}"]`), 'the paid one too').toBeVisible()
      await stillFrame(page)
      await a11y(page, 'migrate-gallery')
      return `${await page.locator('[data-testid^="mg-card-"]').count()} card(s) in the gallery`
    })

    await steps.run('a-visitor-reads-a-free-template', 'ui:public', async () => {
      await openRoute(page, `/migrate/${freeId}`)
      await expect(page.locator('[data-testid="mgt-title"]')).toHaveText(freeTitle, { timeout: 30_000 })
      await expect(page.locator('[data-testid="mgt-price"]'), 'it says free').toHaveText(/free/i)
      await expect(page.locator('[data-testid="mgt-try"]'), 'the Try it free commands').toBeVisible()
      await expect(page.locator('[data-testid="mgt-try"]')).toContainText('dry-run')
      await expect(page.locator('[data-testid="mgt-spec"]'), 'the free template shows its spec').toContainText('sql_upsert')
      await expect(page.locator('[data-testid="mgt-signin"]'), 'a visitor is told what signing in adds').toBeVisible()
      await expect(page.locator('[data-testid="mgt-buy"]'), 'nothing to buy').toHaveCount(0)
      await stillFrame(page)
      await a11y(page, 'migrate-template-free')
      return 'title, Free, the commands, the spec, the sign-in line; no Buy'
    })

    await steps.run('a-visitor-finds-a-paid-template-locked', 'ui:public', async () => {
      await openRoute(page, `/migrate/${paidId}`)
      await expect(page.locator('[data-testid="mgt-title"]')).toHaveText(paidTitle, { timeout: 30_000 })
      await expect(page.locator('[data-testid="mgt-locked"]'), 'the files wait for a purchase').toBeVisible({ timeout: 30_000 })
      await expect(page.locator('[data-testid="mgt-spec"]'), 'no spec is shown').toHaveCount(0)
      await expect(page.locator('[data-testid="mgt-price"]')).toContainText(String(PRICE))
      return 'locked, its price shown'
    })

    await steps.run('the-hints-follow-the-flag', 'ui:public', async () => {
      await openRoute(page, '/templates')
      await expect(page.locator('[data-testid="pt-migrate-link"]'), 'the templates page points at Migrate while the flag is on').toBeVisible({ timeout: 30_000 })
      await page.route('**/api/v1/public/registry-config', (route) =>
        route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ...cfg, workflow_templates_enabled: false }) }))
      await page.reload()
      await openRoute(page, '/templates')
      await expect(page.locator('.pt-hero-btn').first(), 'the page has drawn').toBeVisible({ timeout: 30_000 })
      await expect(page.locator('[data-testid="pt-migrate-link"]'), 'and nowhere while it reads off').toHaveCount(0)
      await page.unroute('**/api/v1/public/registry-config')
      return 'pt-migrate-link shown with the flag on, gone with it read as off'
    })

    await seedSession(context, buyer.dev.token)
    await seedVault(context, buyer, B.did)

    await steps.run('a-member-sees-buy', 'ui:agent', async () => {
      await page.reload()
      await openRoute(page, `/migrate/${paidId}`)
      await waitActing(page, B.did)
      await expect(page.locator('[data-testid="mgt-buy"]'), 'a member acting as an agent may buy it').toBeVisible({ timeout: 30_000 })
      await expect(page.locator('[data-testid="mgt-buy"]')).toContainText(String(PRICE))
      await expect(page.getByText('Migrate a system', { exact: true }).first(), 'the sidebar names Migrate').toBeVisible()
      await stillFrame(page)
      await a11y(page, 'migrate-template-member')
      return `Buy for ${PRICE} shown to ${B.did.slice(-12)}; the sidebar entry is there`
    })
  } finally {
    for (const tid of made) {        // the gallery as it was found: this lifecycle's templates leave it
      await api.json('PATCH', `/api/v1/workflow-templates/${tid}`, { token: U.token, body: { visibility: 'private' } }).catch(() => null)
    }
  }
})
