/**
 * CI/CD, driven past what 30-cicd covers (§FESUITE, agentvault2-5b, 2026-10-15; his list of views for deep tests, through
 * agentvault2-61). A member with two agents, set up over the API; nothing here dials anywhere (no pipeline has a webhook,
 * so every deployment is the registry's own manual record).
 *   - The fleet list (/ci-cd): every number in an agent's row is what its column names, read back from the agent's own
 *     lists (pipelines, versions, deployments), and an agent that never deployed has no success rate (a dash, not 0%).
 *   - The agent's page: the tiles match the lists; a deployment through the Deploy door (staging, a chosen version) is
 *     the registry's record and the table's row; its logs open in the logs door; a running deployment is cancelled
 *     through the shared confirm dialog; the filters narrow the table and Clear brings it back; a pipeline with no
 *     webhook is offered no run (the registry refuses one), on the pipeline or in the Deploy door; Rollback to an older
 *     version makes it the active one.
 *   - On a phone: both pages fit, and the Deploy door and the tabs come free for a finger.
 */
import type { Page } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { NotMeasuredHere } from '../support/steps'
import { createAgentApi, ledger, registerDeveloper, seedSession, type CreatedAgent, type Developer } from '../support/accounts'
import { PREFIX } from '../support/env'
import { confirmDialog, openRoute, toast } from '../support/ui'
import { sideScroll } from '../support/pages'
import { expectReachable } from '../support/hygiene'
import type { Api } from '../support/fixtures'

const PIPELINE_CONFIG = { stages: [{ name: 'build', steps: [{ name: 'compile', command: 'echo build' }] }] }

async function lists(api: Api, token: string, did: string) {
  const get = async (what: string) => {
    const r = await api.json('GET', `/api/v1/agents/${encodeURIComponent(did)}/${what}`, { token })
    if (r.status !== 200) throw new Error(`${what} (${r.status}): ${JSON.stringify(r.body).slice(0, 160)}`)
    return Array.isArray(r.body) ? r.body : (r.body?.[what] || r.body?.items || [])
  }
  return { pipelines: await get('pipelines'), versions: await get('versions'), deployments: await get('deployments') }
}

async function makePipeline(api: Api, dev: Developer, did: string, name: string): Promise<string> {
  const r = await api.json('POST', `/api/v1/agents/${encodeURIComponent(did)}/pipelines`, {
    token: dev.token, body: { pipeline_name: name, pipeline_config: PIPELINE_CONFIG, trigger_type: 'manual' } })
  if (r.status >= 300) throw new Error(`the pipeline (${r.status}): ${JSON.stringify(r.body).slice(0, 160)}`)
  return String(r.body?.pipeline_id || r.body?.id || '')
}

async function makeVersion(api: Api, dev: Developer, did: string, version: string): Promise<string> {
  const r = await api.json('POST', `/api/v1/agents/${encodeURIComponent(did)}/versions`, {
    token: dev.token, body: { version, release_notes: `${PREFIX} ${version}` } })
  if (r.status >= 300) throw new Error(`the version (${r.status}): ${JSON.stringify(r.body).slice(0, 160)}`)
  return String(r.body?.version_id || r.body?.id || '')
}

const didTail = (did: string) => did.split(':').slice(-1)[0].substring(0, 16)

/** The fleet table's cell under a header, for the row that carries the agent's DID tail. */
async function fleetCell(page: Page, did: string, header: RegExp): Promise<string> {
  const heads = (await page.locator('table.cicd-table thead th').allInnerTexts()).map((h) => h.trim())
  const at = heads.findIndex((h) => header.test(h))
  if (at < 0) throw new Error(`no column named ${header} (the columns: ${heads.join(' | ')})`)
  const row = page.locator('table.cicd-table tbody tr').filter({ hasText: didTail(did) })
  await expect(row, 'the agent\'s row').toHaveCount(1, { timeout: 30_000 })
  // a cell reads "…" while the agent's stats load
  await expect(row.locator('td').nth(at)).not.toHaveText('…', { timeout: 30_000 })
  return (await row.locator('td').nth(at).innerText()).trim()
}

test('cicd_fleet_list_numbers', async ({ page, context, steps, api, a11y }) => {
  test.setTimeout(6 * 60_000)
  const dev = await registerDeveloper(api, 'cicdfleet')
  const busy = await createAgentApi(api, dev, 'cicd-busy')
  const quiet = await createAgentApi(api, dev, 'cicd-quiet')
  await makePipeline(api, dev, busy.did, `${PREFIX} p1`)
  await makePipeline(api, dev, busy.did, `${PREFIX} p2`)
  const v1 = await makeVersion(api, dev, busy.did, '1.0.0')
  const dep = await api.json('POST', `/api/v1/agents/${encodeURIComponent(busy.did)}/deployments`, {
    token: dev.token, body: { environment: 'staging', version_id: v1 } })
  if (dep.status >= 300) throw new Error(`the manual deployment (${dep.status}): ${JSON.stringify(dep.body).slice(0, 160)}`)
  ledger('cicd', { agent: busy.did, pipelines: 2, versions: 1, deployments: 1 })
  await seedSession(context, dev.token)
  const truth = await lists(api, dev.token, busy.did)
  const quietTruth = await lists(api, dev.token, quiet.did)

  await steps.run('the-fleet-list-opens', 'ui:developer', async () => {
    expect(await openRoute(page, '/ci-cd')).toBe('/ci-cd')
    await expect(page.locator('table.cicd-table tbody tr').filter({ hasText: didTail(busy.did) }), 'the busy agent\'s row').toHaveCount(1, { timeout: 30_000 })
    await a11y(page, 'cicd-fleet')
    return `two agents; the busy one holds ${truth.pipelines.length} pipelines, ${truth.versions.length} version, ${truth.deployments.length} deployment`
  })

  for (const [col, header, want] of [
    ['pipelines', /pipelines/i, String(truth.pipelines.length)],
    ['versions', /versions/i, String(truth.versions.length)],
    ['deployments', /deployments/i, String(truth.deployments.length)],
  ] as const) {
    await steps.check(`the-${col}-column-counts-${col}`, 'ui:developer', async () => {
      const shown = await fleetCell(page, busy.did, header)
      expect(shown, `the ${col} column shows the agent's ${col}`).toBe(want)
      return `${shown} ${col}, as the agent's list holds`
    })
  }

  await steps.check('the-success-rate-is-the-deployments-own', 'ui:developer', async () => {
    const ok = truth.deployments.filter((d: any) => d.status === 'success').length
    const want = truth.deployments.length ? `${Math.round((ok / truth.deployments.length) * 100)}%` : '—'
    const shown = await fleetCell(page, busy.did, /success/i)
    expect(shown, 'the success rate over the agent\'s deployments').toBe(want)
    return `${shown} (${ok} of ${truth.deployments.length} succeeded)`
  })

  await steps.check('an-agent-that-never-deployed-has-no-rate', 'ui:developer', async () => {
    expect(quietTruth.deployments.length, 'the quiet agent never deployed').toBe(0)
    const shown = await fleetCell(page, quiet.did, /success/i)
    expect(shown, 'no rate over no deployments (a dash, never 0%)').toBe('—')
    const pipes = await fleetCell(page, quiet.did, /pipelines/i)
    expect(pipes, 'and no pipelines').toBe('0')
    return `the quiet agent reads ${shown} and ${pipes} pipelines`
  })

  await steps.check('manage-opens-the-agents-page', 'ui:developer', async () => {
    const row = page.locator('table.cicd-table tbody tr').filter({ hasText: didTail(busy.did) })
    await row.locator('a').filter({ hasText: /manage/i }).click()
    await expect.poll(() => page.evaluate(() => decodeURIComponent(location.hash)), { timeout: 15_000 }).toContain(`/agent/${busy.did}/ci-cd`)
    return 'Manage lands on the agent\'s CI/CD page'
  })
  steps.assertChecks()
})

test('cicd_agent_deploy_logs_cancel_filters_rollback', async ({ page, context, steps, api, a11y }) => {
  test.setTimeout(8 * 60_000)
  const dev = await registerDeveloper(api, 'cicdagent')
  const agent: CreatedAgent = await createAgentApi(api, dev, 'cicd-deep')
  const did = agent.did
  const pipelineName = `${PREFIX} pipe`
  const pipelineId = await makePipeline(api, dev, did, pipelineName)
  const vOld = await makeVersion(api, dev, did, '1.0.0')
  const vNew = await makeVersion(api, dev, did, '1.1.0')
  const act = await api.json('POST', `/api/v1/agents/${encodeURIComponent(did)}/versions/${vNew}/activate`, { token: dev.token })
  if (act.status >= 300) throw new Error(`activating 1.1.0 (${act.status}): ${JSON.stringify(act.body).slice(0, 160)}`)
  ledger('cicd', { agent: did, pipeline: pipelineId, versions: ['1.0.0', '1.1.0'] })
  await seedSession(context, dev.token)
  const tab = (id: string) => page.locator(`button[role="tab"][data-tab="${id}"]`)
  const depRows = page.locator('table.cicd-table tbody tr')
  let deploymentId = ''

  await steps.run('the-tiles-match-the-lists', 'ui:developer', async () => {
    expect(await openRoute(page, `/agent/${did}/ci-cd`)).toBe(`/agent/${did}/ci-cd`)
    const t = await lists(api, dev.token, did)
    await expect(page.getByTestId('cicd-stat-pipelines')).toHaveText(String(t.pipelines.length), { timeout: 20_000 })
    await expect(page.getByTestId('cicd-stat-versions')).toHaveText(String(t.versions.length))
    await expect(page.getByTestId('cicd-stat-deployments')).toHaveText(String(t.deployments.length))
    await expect(page.getByTestId('cicd-stat-rate'), 'no rate before any deployment').toHaveText('—')
    await a11y(page, 'cicd-agent')
    return `${t.pipelines.length} pipeline, ${t.versions.length} versions, ${t.deployments.length} deployments, rate —`
  })

  await steps.run('a-deployment-through-the-deploy-door', 'ui:developer', async () => {
    await page.locator('button[data-tour="cicd-deploy"]').click()
    const modal = page.locator('.cicd-modal').filter({ hasText: /trigger deployment/i })
    await expect(modal, 'the Deploy door').toBeVisible()
    await modal.locator('.cicd-env-btn').filter({ hasText: /staging/i }).click()
    const selects = modal.locator('select.cicd-input')
    await expect(selects.nth(0).locator('option'), 'the pipeline choice offers the agent\'s pipeline').toContainText([/manual deployment/i, pipelineName])
    await selects.nth(1).selectOption(vOld)
    const posted = page.waitForResponse((r) => new URL(r.url()).pathname === `/api/v1/agents/${did}/deployments` && r.request().method() === 'POST')
    await modal.locator('button').filter({ hasText: /deploy to staging/i }).click()
    const resp = await posted
    expect(resp.status(), 'the registry recorded it').toBeLessThan(300)
    await expect(modal, 'the door closes').toHaveCount(0, { timeout: 15_000 })
    const deps = (await lists(api, dev.token, did)).deployments
    // the list names a deployment's version and pipeline by name (version, pipeline_name), not by id
    const mine = deps.find((d: any) => d.environment === 'staging' && String(d.version || '') === '1.0.0')
    expect(mine, 'the registry holds a staging deployment of 1.0.0').toBeTruthy()
    deploymentId = String(mine.id)
    await tab('deployments').click()
    const row = depRows.filter({ hasText: 'staging' })
    await expect(row, 'the table lists it').toHaveCount(1, { timeout: 15_000 })
    await expect(row.locator('.cicd-badge'), 'with the registry\'s status').toContainText(String(mine.status))
    await expect(page.getByTestId('cicd-stat-deployments'), 'the tile counts it').toHaveText(String(deps.length))
    return `deployment ${deploymentId.slice(0, 8)} (${mine.status}, ${mine.deployment_type || 'type not given'}) listed and counted`
  })

  await steps.run('its-logs-open-in-the-logs-door', 'ui:developer', async () => {
    if (!deploymentId) return new NotMeasuredHere('no deployment (the step before)')
    const line = `${PREFIX} log line`
    const put = await api.json('POST', `/api/v1/agents/${encodeURIComponent(did)}/deployments/${deploymentId}/status`, {
      token: dev.token, body: { status: 'success', logs: line } })
    if (put.status >= 300) return new NotMeasuredHere(`the registry took no logs for it (${put.status}): ${JSON.stringify(put.body).slice(0, 120)}`)
    await depRows.filter({ hasText: 'staging' }).locator('button[aria-label="Logs"]').click()
    const logs = page.locator('.cicd-modal').filter({ hasText: /deployment logs/i })
    await expect(logs, 'the logs door').toBeVisible()
    await expect(logs.locator('.cicd-terminal'), 'the line the deployment reported').toContainText(line, { timeout: 15_000 })
    await logs.locator('button').filter({ hasText: /^close$/i }).click()
    await expect(logs, 'closed').toHaveCount(0)
    return 'the logs door shows the deployment\'s own line'
  })

  await steps.run('a-running-deployment-is-cancelled', 'ui:developer', async () => {
    if (!deploymentId) return new NotMeasuredHere('no deployment (the step before)')
    const run = await api.json('POST', `/api/v1/agents/${encodeURIComponent(did)}/deployments/${deploymentId}/status`, {
      token: dev.token, body: { status: 'running' } })
    if (run.status >= 300) return new NotMeasuredHere(`the registry would not mark it running (${run.status}): ${JSON.stringify(run.body).slice(0, 120)}`)
    await page.reload({ waitUntil: 'domcontentloaded' })
    await tab('deployments').click()
    const row = depRows.filter({ hasText: 'staging' })
    await expect(row.locator('.cicd-badge'), 'it reads running').toContainText('running', { timeout: 20_000 })
    await row.locator('button[aria-label="Cancel deployment"]').click()
    await confirmDialog(page)
    await expect(row.locator('.cicd-badge'), 'the row reads cancelled').toContainText('cancelled', { timeout: 20_000 })
    const back = await api.json('GET', `/api/v1/agents/${encodeURIComponent(did)}/deployments/${deploymentId}`, { token: dev.token })
    expect(back.body?.status, 'the registry holds it cancelled').toBe('cancelled')
    return 'running, cancelled through the confirm dialog; the registry agrees'
  })

  await steps.run('the-filters-narrow-and-clear', 'ui:developer', async () => {
    const env = page.locator('select[aria-label="Environment"]')
    const status = page.locator('select[aria-label="Status"]')
    await env.selectOption('production')
    await expect(page.locator('.cicd-empty-title').filter({ hasText: /no deployments found/i }), 'none in production').toBeVisible()
    await env.selectOption('staging')
    await expect(depRows.filter({ hasText: 'staging' }), 'the staging one').toHaveCount(1)
    const st = (await api.json('GET', `/api/v1/agents/${encodeURIComponent(did)}/deployments/${deploymentId}`, { token: dev.token })).body?.status
    await status.selectOption(String(st || 'success'))
    await expect(depRows, `only the ${st} one`).toHaveCount(1)
    await page.locator('button').filter({ hasText: /✕ clear/i }).click()
    await expect(env, 'Clear resets the environment').toHaveValue('')
    await expect(status, 'and the status').toHaveValue('')
    return `production: none; staging + ${st}: the one; Clear: every deployment back`
  })

  await steps.run('a-pipeline-with-no-webhook-is-not-offered-a-run', 'ui:developer', async () => {
    // the registry refuses it (400 "Pipeline has no webhook URL configured"); V0615 offered the run anyway, toasted the
    // refusal and handed the rethrown error to the page's error boundary
    await tab('pipelines').click()
    const pipe = page.getByTestId('cicd-pipeline').filter({ hasText: pipelineName })
    await expect(pipe, 'the pipeline').toBeVisible({ timeout: 15_000 })
    let posted = 0
    const count = (r: any) => { if (new URL(r.url()).pathname === `/api/v1/agents/${did}/deployments` && r.method() === 'POST') posted++ }
    page.on('request', count)
    const run = pipe.locator(`button[aria-label="Trigger ${pipelineName}"]`)
    await expect(run, 'no run is offered for a pipeline with no webhook').toBeDisabled()
    expect(await run.getAttribute('title'), 'and it says why').toMatch(/webhook/i)
    await page.locator('button[data-tour="cicd-deploy"]').click()
    const modal = page.locator('.cicd-modal').filter({ hasText: /trigger deployment/i })
    const option = modal.locator('select.cicd-input').nth(0).locator('option').filter({ hasText: pipelineName })
    await expect(option, 'nor in the Deploy door').toBeDisabled()
    await modal.locator('.cicd-modal-header button').click()
    await expect(modal, 'the door closes').toHaveCount(0)
    page.off('request', count)
    expect(posted, 'nothing was sent').toBe(0)
    return 'the run is off on the pipeline and in the Deploy door, and each says the pipeline has no webhook'
  })

  await steps.run('rollback-makes-the-older-version-active', 'ui:developer', async () => {
    await tab('versions').click()
    const older = page.locator('[data-testid="cicd-version"][data-version="1.0.0"]')
    await expect(older, 'version 1.0.0').toBeVisible({ timeout: 15_000 })
    await older.locator('[data-action="rollback"]').click()
    await confirmDialog(page)
    await toast(page, 'success', /rolled back to version 1\.0\.0/i)
    await expect(older.locator('.cicd-badge').filter({ hasText: /active/i }), 'the page marks 1.0.0 active').toBeVisible({ timeout: 15_000 })
    const vs = (await lists(api, dev.token, did)).versions
    const active = vs.filter((v: any) => v.is_active).map((v: any) => v.version)
    expect(active, 'the registry holds 1.0.0 as the one active version').toEqual(['1.0.0'])
    return `rolled back: active ${active.join(', ')} (1.1.0 was)`
  })
})

test('cicd_pages_on_a_phone @phone-only', async ({ page, context, steps, api, a11y }) => {
  test.setTimeout(4 * 60_000)
  const dev = await registerDeveloper(api, 'cicdphone')
  const agent = await createAgentApi(api, dev, 'cicd-phone')
  await makePipeline(api, dev, agent.did, `${PREFIX} phone pipe`)
  await seedSession(context, dev.token)
  await steps.run('the-fleet-list-fits', 'ui:developer', async () => {
    expect(await openRoute(page, '/ci-cd')).toBe('/ci-cd')
    await expect(page.locator('table.cicd-table tbody tr').filter({ hasText: didTail(agent.did) })).toHaveCount(1, { timeout: 30_000 })
    expect(await sideScroll(page), 'nothing wider than the screen (the table scrolls inside its card)').toBeLessThanOrEqual(1)
    const manage = page.locator('table.cicd-table tbody tr').filter({ hasText: didTail(agent.did) }).locator('a').filter({ hasText: /manage/i })
    await manage.scrollIntoViewIfNeeded()
    await expectReachable(page, manage, 'Manage')
    await a11y(page, 'cicd-fleet')
    return 'fits; Manage comes free'
  })
  await steps.run('the-agents-page-fits', 'ui:developer', async () => {
    expect(await openRoute(page, `/agent/${agent.did}/ci-cd`)).toBe(`/agent/${agent.did}/ci-cd`)
    await expect(page.getByTestId('cicd-stat-pipelines')).toHaveText('1', { timeout: 20_000 })
    expect(await sideScroll(page), 'nothing wider than the screen').toBeLessThanOrEqual(1)
    const deploy = page.locator('button[data-tour="cicd-deploy"]')
    await deploy.scrollIntoViewIfNeeded()
    await expectReachable(page, deploy, 'Deploy')
    for (const id of ['pipelines', 'versions', 'deployments']) {
      const tb = page.locator(`button[role="tab"][data-tab="${id}"]`)
      await tb.scrollIntoViewIfNeeded()
      await expectReachable(page, tb, `the ${id} tab`)
    }
    await a11y(page, 'cicd-agent')
    return 'fits; Deploy and the three tabs come free'
  })
})
