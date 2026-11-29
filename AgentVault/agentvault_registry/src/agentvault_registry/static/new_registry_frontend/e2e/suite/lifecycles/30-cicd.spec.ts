/**
 * An agent's CI/CD through the page (§FESUITE; the MCP tester's pipeline_full_crud): build a pipeline with a stage and a
 * step, see its webhook secret once, edit it (the edit changes THAT pipeline, it used to add a second one), tag a
 * version that is not stable, activate it, delete the pipeline through the shared confirm dialog. Every state is read
 * back from the API. The deployments tab must not dial the agent's relay until asked, and when asked it says what the
 * registry answered (§FESUITE 2026-10-09: every answer but a 200 read "No relay answered for this agent", the 422 the
 * registry gives every agent the suite makes included; fe/cicd-relay-outcome).
 */
import { test, expect } from '../support/fixtures'
import { createAgentApi, registerDeveloper, seedSession } from '../support/accounts'
import { PREFIX, uniqueName } from '../support/env'
import { confirmDialog, openRoute, settle, toast } from '../support/ui'
import { listOf, readBack, steady } from '../support/social'

test('cicd_pipeline_and_version', async ({ page, context, steps, api, a11y, capture }) => {
  test.setTimeout(5 * 60_000)
  const dev = await registerDeveloper(api, 'cicddev')
  const agent = await createAgentApi(api, dev, 'cicd')
  await seedSession(context, dev.token)
  const name = uniqueName('pipe')
  const renamed = `${name}-v2`
  const pipelines = async () => listOf((await readBack(api, `/api/v1/agents/${agent.did}/pipelines`, dev.token)).body, 'pipelines')
  const versions = async () => listOf((await readBack(api, `/api/v1/agents/${agent.did}/versions`, dev.token)).body, 'versions')
  const tab = (id: string) => page.locator(`[role="tab"][data-tab="${id}"]`)

  await steps.run('open-the-agents-ci-cd', 'ui:developer', async () => {
    expect(await openRoute(page, `/agent/${agent.did}/ci-cd`)).toBe(`/agent/${agent.did}/ci-cd`)
    await expect(tab('builder')).toHaveAttribute('aria-selected', 'true')
    await steady(page)
    await a11y(page, 'cicd-builder')
    return 'the builder tab is open'
  })

  await steps.run('build-a-pipeline-and-see-its-secret-once', 'ui:developer', async () => {
    await page.locator('#cicd-pipeline-name').fill(name)
    await page.locator('#cicd-trigger-type').selectOption('push')
    await page.locator('#cicd-webhook-url').fill(`https://${PREFIX}-ci.invalid/hook`)
    await page.getByRole('button', { name: /add first stage/i }).click()
    await page.getByRole('button', { name: /add step/i }).first().click()
    await page.getByLabel('Step 1 name').fill('Run tests')
    await page.getByLabel('Step 1 command').fill('npm test')
    await page.getByRole('button', { name: /^.?\s*save pipeline$/i }).click()
    await toast(page, 'success', /pipeline created/i)
    const panel = page.locator('[data-testid="cicd-webhook-secret"]')
    await expect(panel, 'the secret is shown in the page, once').toBeVisible()
    const secretLen = (await panel.locator('code').innerText()).trim().length
    expect(secretLen, 'a real secret, not a placeholder').toBeGreaterThan(16)
    await steady(page)
    await a11y(page, 'cicd-webhook-secret')
    await page.locator('[data-testid="cicd-secret-saved"]').click()
    await expect(panel).toHaveCount(0)
    const rows = await pipelines()
    expect(rows.map((p) => p.pipeline_name), 'the API lists the pipeline').toContain(name)
    return `pipeline created with a ${secretLen}-character secret (not recorded)`
  })

  await steps.run('edit-changes-that-pipeline', 'ui:developer', async () => {
    await tab('pipelines').click()
    const card = page.locator('[data-testid="cicd-pipeline"]').filter({ hasText: name })
    await expect(card).toHaveCount(1)
    await steady(page)
    await a11y(page, 'cicd-pipelines')
    await card.locator('[data-action="edit"]').click()
    await expect(page.locator('[data-testid="cicd-editing"]')).toContainText(name)
    await page.locator('#cicd-pipeline-name').fill(renamed)
    await page.getByRole('button', { name: /save changes/i }).click()
    await toast(page, 'success', /pipeline updated/i)
    await expect(page.locator('[data-testid="toast"]').filter({ hasText: /webhook secret replaced/i }),
      'an edit that keeps the URL keeps the secret').toHaveCount(0)
    const rows = await pipelines()
    expect(rows.length, 'still one pipeline, not a copy').toBe(1)
    expect(rows[0].pipeline_name).toBe(renamed)
    return `renamed in place to ${renamed}`
  })

  await steps.run('tag-a-version-not-stable', 'ui:developer', async () => {
    await tab('versions').click()
    await page.getByRole('button', { name: /create version/i }).click()
    const dialog = page.locator('[role="dialog"][aria-labelledby="cicd-version-title"]')
    await expect(dialog).toBeVisible()
    await steady(page)
    await a11y(page, 'cicd-create-version')
    await dialog.locator('#cicd-version-number').fill('1.0.0')
    await dialog.locator('#cicd-version-notes').fill(`${PREFIX} release`)
    await dialog.getByRole('button', { name: /create version/i }).click()
    await toast(page, 'success', /version 1\.0\.0 created/i)
    await expect(dialog).toHaveCount(0)
    const v = (await versions()).find((x) => x.version === '1.0.0')
    expect(v, 'the API lists the version').toBeTruthy()
    expect(v.is_stable, '"Mark as stable" was left unchecked').toBe(false)
    return 'version 1.0.0, not stable'
  })

  await steps.run('activate-the-version', 'ui:developer', async () => {
    const row = page.locator('[data-testid="cicd-version"][data-version="1.0.0"]')
    await row.locator('[data-action="activate"]').click()
    await toast(page, 'success', /version 1\.0\.0 activated/i)
    await expect(row).toContainText(/active/i)
    const v = (await versions()).find((x) => x.version === '1.0.0')
    expect(v?.is_active, 'the API says it is the active version').toBe(true)
    return 'active, read back'
  })

  await steps.run('delete-the-pipeline', 'ui:developer', async () => {
    await tab('pipelines').click()
    await page.locator('[data-testid="cicd-pipeline"]').filter({ hasText: renamed }).locator('[data-action="delete"]').click()
    await confirmDialog(page)
    await toast(page, 'success', /pipeline deleted/i)
    await expect(page.locator('[data-testid="cicd-pipeline"]')).toHaveCount(0)
    expect((await pipelines()).map((p) => p.pipeline_name), 'the API no longer lists it').not.toContain(renamed)
    return 'deleted through the shared dialog, read back'
  })

  await steps.run('deployments-tab-asks-before-dialling', 'ui:developer', async () => {
    const relayCalls: string[] = []
    const onReq = (r: { url(): string }) => { if (/\/relay\/status$/.test(r.url())) relayCalls.push(r.url()) }
    page.on('request', onReq)
    await tab('deployments').click()
    await expect(page.locator('[data-testid="cicd-relay-check"]')).toBeVisible()
    await settle(page)
    await steady(page)
    await a11y(page, 'cicd-deployments')
    page.off('request', onReq)
    expect(relayCalls, 'no relay call until the person asks').toEqual([])
    return 'the relay is asked for, not polled'
  })

  // Pressed. The registry answers for THIS agent's card: the suite gives every agent a .invalid host, so its SSRF guard
  // refuses to dial it (422, "does not resolve"); an agent whose card names no address is its 404 "No relay configured".
  // Whatever it answered, the page says that: "No relay answered" only over the registry's "No relay configured", a
  // refusal or a silent relay in the registry's own words, a failed read as a read-failed notice; a 200 shows the card.
  await steps.run('relay-check-says-what-the-registry-answered', 'ui:developer', async () => {
    capture.allow(/^GET \/api\/v1\/[^ ]+\/relay\/status$/, [404, 422], 'the relay check on an agent with no reachable relay (the registry says why)')
    const answered = page.waitForResponse((r) => /\/relay\/status$/.test(new URL(r.url()).pathname), { timeout: 30_000 })
    await page.locator('[data-testid="cicd-relay-check"]').click()
    const r = await answered
    const status = r.status()
    const body = await r.json().catch(() => null)
    const detail = typeof body?.detail === 'string' ? body.detail : ''
    if (status === 200) {
      await expect(page.locator('.relay-card')).toBeVisible({ timeout: 10_000 })
      return 'a relay answered: its card shows'
    }
    const said = page.locator('[data-relay-outcome], [data-testid="cicd-relay-failed"], [data-testid="cicd-relay-none"]').first()
    await expect(said).toBeVisible({ timeout: 10_000 })
    const text = (await said.innerText()).replace(/\s+/g, ' ').trim()
    const kind = await said.getAttribute('data-relay-outcome')
    if (status === 404 && /no relay configured/i.test(detail)) {
      expect(text, 'the registry said "No relay configured"').toMatch(/No relay answered/)
    } else {
      expect(text, `the page said "no relay" over the registry's ${status} "${detail}"`).not.toMatch(/No relay answered/)
      if (status === 422) expect(kind, 'a refused address reads as refused').toBe('refused')
      else if (status === 502) expect(kind, 'a silent relay reads as silent').toBe('silent')
      else expect(await page.locator('[data-testid="cicd-relay-failed"]').count(), 'a failed read says it failed').toBe(1)
      if ((status === 422 || status === 502) && detail) expect(text, "the registry's own words").toContain(detail.slice(0, 60))
    }
    await a11y(page, 'cicd-relay-said')
    return `the registry answered ${status}${detail ? ` "${detail.slice(0, 120)}"` : ''}; the page said "${text.slice(0, 160)}"`
  })
})
