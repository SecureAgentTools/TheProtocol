/**
 * Contract templates through the Contracts page (§FESUITE; the MCP tester's template rows). Publishing a template is a
 * grant-only authority (contract.template.publish), never a birth role and never delegatable: a fresh agent opens the
 * Templates tab, finds what the frame offers, tries to author one and is refused in words that name the authority.
 * Nothing is created (read back). One refusal says one thing: the form's sentence, not a second generic alarm.
 * And a contract's amount on the page's strip reads as a number (V0642): a draft agreement-only contract reads "0" in
 * the frame's unit, never the server's Decimal string "0E-10"; the draft moves nothing and is withdrawn after.
 */
import { test, expect } from '../support/fixtures'
import { seedSession } from '../support/accounts'
import { partyWith, seedVault, stillFrame, waitActing } from '../support/commerce'
import { uniqueName } from '../support/env'
import { openRoute } from '../support/ui'

test('contract_templates_are_a_granted_authority', async ({ page, context, steps, api, a11y, capture }) => {
  test.setTimeout(4 * 60_000)
  const author = await partyWith(api, 'tplauthor', 1)
  const [A] = author.agents
  const slug = uniqueName('tpl').toLowerCase().replace(/[^a-z0-9-]/g, '-').slice(0, 60)
  const mine = async () => {
    const r = await api.json('GET', '/api/v1/contracts/templates?mine=true&limit=50', { token: A.token })
    return (r.body?.items || []) as any[]
  }

  await seedSession(context, author.dev.token)
  await seedVault(context, author, A.did)

  await steps.run('the-templates-tab', 'ui:agent', async () => {
    await openRoute(page, '/guild/contracts')
    await waitActing(page, A.did)
    await page.locator('[data-tour="contracts-tab-templates"]').click()
    const listed = (await api.json('GET', '/api/v1/contracts/templates?limit=5', { token: A.token })).body?.items || []
    if (!listed.length) await expect(page.locator('[data-tour="tpl-new-empty"]'), 'an empty catalogue offers authoring').toBeVisible({ timeout: 30_000 })
    await stillFrame(page)
    await a11y(page, 'contract-templates')
    return `${listed.length} template(s) on this frame`
  })

  await steps.run('authoring-is-refused-in-words', 'ui:agent', async () => {
    capture.allow(/POST \/api\/v1\/contracts\/templates$/, 403, 'a fresh agent holds no contract.template.publish (grant-only, never a birth role)')
    const door = page.locator('[data-tour="tpl-new-empty"], [data-tour="tpl-new"]').first()
    await door.click()
    await page.getByRole('textbox', { name: /slug/i }).fill(slug)
    await page.getByRole('textbox', { name: /^title/i }).fill(`Template ${slug}`)
    await page.locator('[data-tour="tpl-create-submit"]').click()
    const hint = page.locator('[data-tour="tpl-create-hint"]')
    await expect(hint, 'the form says why').toBeVisible({ timeout: 30_000 })
    await expect(hint).toContainText(/contract\.template\.publish|permission/i)
    expect(await mine(), 'nothing was created').toEqual([])
    return (await hint.innerText()).slice(0, 120)
  })

  await steps.check('one-refusal-one-message', 'ui:agent', async () => {
    // The form already named the refusal; the global API handler's generic "Access Denied" toast is a second,
    // vaguer message for the same event.
    await expect(page.locator('[data-testid="toast"][data-kind="error"]').filter({ hasText: /access denied/i }),
      'no second, generic alarm for a refusal the form explains').toHaveCount(0)
    return 'one message'
  })

  await steps.run('a-contract-amount-reads-as-a-number', 'ui:agent', async () => {
    // agentvault2-69's EU gallery (V0638): the page's strip printed a v2 contract's total_amount as the server sends it,
    // str(Decimal), so an agreement-only contract read "0E-10 ECU" and a 2-unit one "2.0000000000". V0642 reads it as a
    // number (fix/contract-amounts). A draft with no total moves nothing and offers nothing; it is withdrawn after.
    const title = `Amounts ${slug}`
    const made = await api.json('POST', '/api/v1/contracts/v2', { token: A.token, body: { title, draft: true } })
    expect(made.status, `a draft v2 contract (${JSON.stringify(made.body).slice(0, 160)})`).toBe(200)
    const cid = String(made.body?.id || '')
    expect(cid, 'the draft has an id').toMatch(/^ctr_/)
    try {
      // V0677 77-W4: the draft is a row on the work desk's Contracts tab, its amount in the row's amount cell
      await openRoute(page, '/guild/contracts')
      await waitActing(page, A.did)
      const row = page.locator(`[data-testid="wd-row-contract:${cid}"]`)   // the desk keys a contract's row contract:<id> (services/work_items)
      await expect(row, 'the draft is a row on the Contracts tab').toHaveCount(1, { timeout: 30_000 })
      const amt = (await row.locator('td.num').innerText()).trim()
      expect(amt, 'an agreement-only total reads 0 in the frame\'s unit, never the server\'s Decimal string')
        .toMatch(/^0 [A-Z]{2,8}$/)
      return `the strip reads "${amt}"`
    } finally {
      const w = await api.json('POST', `/api/v1/contracts/v2/${encodeURIComponent(cid)}/cancel`, { token: A.token })
      if (w.status !== 200) console.warn(`[26] the draft ${cid} was not withdrawn: HTTP ${w.status}`)
    }
  })
  steps.assertChecks()
})
