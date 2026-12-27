/**
 * The agent's Access panel and the spend approvals queue, as an owner meets them (§FESUITE, 2026-10-10; his batch: "the
 * agent access panel: roles, spend limits, delegation, spend approvals"). A member with two agents opens the first one's
 * page, ACCESS tab:
 *   - a role chosen on the panel and saved is the role the registry holds;
 *   - a per-transaction cap saved on the panel binds the agent's own spend: a transfer over it is refused, nothing moves,
 *     and the panel's denials name it;
 *   - the cap emptied and an approval threshold set: the cap is gone, and a spend over the threshold parks instead of
 *     failing. The ask waits in Settings → Approvals; Approve lets the agent's retry of the same spend through once (the
 *     money moves); Deny keeps the next one blocked;
 *   - a delegation grant of the owner's own authority made on the panel is held by the registry, and revoked; the form
 *     names the owner, fixed, and offers no agent principal (the registry takes a dev grant only of the caller's own
 *     authority, "Can only delegate your own dev authority", and an agent principal only from a super admin);
 *   - a refused save (a rate limit of 0) keeps the panel and the edits and says the refused field in words.
 * Read back through the API as the owner and, for spends, as the agents (their own tokens, the TEG's balances). The
 * binding halves are measured only where the frame enforces agent RBAC (both sandbox frames, 2026-10-10).
 * Red on V0589 by design at "the-cap-emptied-and-a-threshold-set" (an emptied number field was sent as "", which the
 * server refuses), "a-delegation-grant-made-on-the-panel-is-held-and-revoked" (the form asked for any developer's id and
 * left it empty) and "a-refused-save-keeps-the-panel" (the panel replaced itself with the refusal as JSON); green on an
 * image with fe/batch-v0590.
 */
import { randomUUID } from 'node:crypto'
import { test, expect } from '../support/fixtures'
import { NotMeasuredHere } from '../support/steps'
import { agentBalance, agentToken, createAgentApi, registerDeveloper, seedSession } from '../support/accounts'
import { openRoute, settle } from '../support/ui'

const enc = encodeURIComponent
const esc = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

test('agent_access_roles_limits_and_approvals', async ({ page, context, steps, api, capture }) => {
  test.setTimeout(10 * 60_000)
  const dev = await registerDeveloper(api, 'accessdev')
  const a = await createAgentApi(api, dev, 'access-a')
  const b = await createAgentApi(api, dev, 'access-b')
  const ta = await agentToken(api, a)
  const tb = await agentToken(api, b)
  await seedSession(context, dev.token)
  // this lifecycle's own refusals, asked by the page on purpose
  capture.allow(/^PUT \/api\/v1\/agents\/[^/]+\/authz$/, [422], 'a rate limit of 0 is refused by design (the refused-save step)')

  const authz = async () => {
    const r = await api.json('GET', `/api/v1/agents/${enc(a.did)}/authz`, { token: dev.token })
    if (r.status !== 200) throw new Error(`the access read answered ${r.status}`)
    return r.body as { mode: string, roles: string[], effective_permissions: string[], spend_policy: Record<string, any> | null }
  }
  const send = (amount: number) => api.json('POST', '/api/v1/teg/transfer', {
    token: ta, body: { receiver_agent_id: b.did, amount: String(amount) }, headers: { 'Idempotency-Key': randomUUID() },
  })
  const said = (r: { body: any }) => JSON.stringify(r.body?.detail ?? r.body ?? '').slice(0, 300)
  const panel = page.locator('[data-testid="ad-access-panel"]')
  const field = (label: string) => panel.locator('label.aap-field').filter({ hasText: label }).locator('input')
  const openAccess = async () => {
    await openRoute(page, `/agent/${enc(a.did)}`)
    await page.locator('.agd-tab').filter({ hasText: /^access$/i }).click()
    await expect(panel.locator('.aap-mode'), 'the Access panel read the agent').toBeVisible({ timeout: 30_000 })
  }
  const saveAndWait = async () => {
    await panel.locator('.aap-actions .aap-btn--primary').click()
    await expect(panel.locator('.aap-actions .aap-ok'), 'the panel says Saved').toBeVisible({ timeout: 20_000 })
  }
  const pendingAsks = async () => {
    const r = await api.json('GET', '/api/v1/agents/authz/spend-approvals?status_filter=pending', { token: dev.token })
    return ((r.body?.approvals || []) as any[]).filter((x) => x.agent_did === a.did)
  }
  // V0662 console polish item 5 (640357b9b): a role the console words differently reads in its words ("locks units" for
  // staker), its API name on the hover as `<name>: its name in the API` (services/agent/roleLabel.ts). A role is found by
  // its name in either place, never by one spelling of the words.
  const roleChip = (sel: string, role: string, exact: boolean) =>
    panel.locator(`${sel}[title^="${role}:"]`).or(panel.locator(sel).filter({ hasText: new RegExp(`^${esc(role)}${exact ? '$' : ''}`) }))
  let mode = ''
  let held: string[] = []
  let added = ''

  try {
    await steps.run('the-genesis-grant-arrives', 'ui:agent', async () => {
      await expect.poll(() => agentBalance(api, ta), { timeout: 45_000 }).toBeGreaterThan(5)
      return `the first agent holds ${await agentBalance(api, ta)}`
    })

    await steps.run('the-access-tab-shows-what-the-registry-holds', 'ui:developer', async () => {
      const z = await authz()
      mode = z.mode
      held = [...z.roles]
      await openAccess()
      for (const r of held) {
        await expect(roleChip('.aap-chips .aap-chip', r, false).first(),
          `the held role ${r} is on the panel`).toBeVisible()
      }
      return `agent RBAC ${mode}; roles ${held.join(', ') || 'none'}, as the registry holds them`
    })

    await steps.run('a-role-chosen-and-saved-is-held', 'ui:developer', async () => {
      const cat = await api.json('GET', '/api/v1/agents/authz/catalog', { token: dev.token })
      const assignable: string[] = cat.body?.assignable_roles || []
      added = ['governor', 'service-provider', ...assignable].find((r) => assignable.includes(r) && !held.includes(r)) || ''
      if (!added) return new NotMeasuredHere(`no assignable role the agent does not hold (catalog: ${assignable.join(', ')})`)
      await roleChip('.aap-role-picker .aap-role-opt', added, true).click()
      await saveAndWait()
      await expect.poll(async () => (await authz()).roles, { timeout: 15_000, message: 'the registry holds the role' }).toContain(added)
      return `${added} chosen and saved; the registry holds ${(await authz()).roles.join(', ')}`
    })

    await steps.run('a-cap-saved-binds-the-agents-own-spend', 'ui:agent', async () => {
      if (mode !== 'enforce') return new NotMeasuredHere(`agent RBAC is ${mode} on this frame: a cap does not bind`)
      await field('Max per transaction').fill('2')
      await saveAndWait()
      await expect.poll(async () => Number((await authz()).spend_policy?.max_per_tx), { timeout: 15_000 }).toBe(2)
      const before = await agentBalance(api, ta)
      const r = await send(3)
      expect(r.status, `a spend of 3 over the cap of 2: ${said(r)}`).toBe(403)
      expect(said(r), 'the refusal names the cap').toMatch(/per_tx_cap/)
      expect(await agentBalance(api, ta), 'nothing moved').toBe(before)
      await openAccess()
      await expect(panel.locator('.aap-deny-row').filter({ hasText: /spend deny/i }).first(),
        'the panel\'s denials name the refused spend').toBeVisible({ timeout: 20_000 })
      return 'a cap of 2 saved on the panel; a spend of 3 refused (per_tx_cap), nothing moved, the denial on the panel'
    })

    await steps.run('the-cap-emptied-and-a-threshold-set', 'ui:developer', async () => {
      if (mode !== 'enforce') return new NotMeasuredHere(`agent RBAC is ${mode} on this frame`)
      await field('Max per transaction').fill('')
      await field('Require approval above').fill('1')
      await saveAndWait()
      await expect.poll(async () => {
        const p = (await authz()).spend_policy || {}
        return [p.max_per_tx ?? null, p.require_approval_above == null ? null : Number(p.require_approval_above)]
      }, { timeout: 15_000, message: 'the cap is gone and the threshold held' }).toEqual([null, 1])
      return 'the cap emptied on the panel is gone; an approval threshold of 1 is held'
    })

    await steps.run('approve-lets-the-same-spend-through-once', 'ui:developer', async () => {
      if (mode !== 'enforce') return new NotMeasuredHere(`agent RBAC is ${mode} on this frame`)
      const aBefore = await agentBalance(api, ta)
      const bBefore = await agentBalance(api, tb)
      const parked = await send(2)
      expect(parked.status, `a spend of 2 over the threshold: ${said(parked)}`).toBe(403)
      expect(said(parked), 'the refusal says it waits for an approval').toMatch(/approval_pending/)
      await openRoute(page, '/settings?tab=approvals')
      const row = page.locator(`.spa-row:has(.spa-did[title="${a.did}"]):has(.spa-status--pending)`)
      await expect(row, 'the parked ask is in the queue').toHaveCount(1, { timeout: 20_000 })
      await row.locator('.spa-btn--ok').click()
      await expect(page.locator('.spa-msg--ok'), 'the queue says it approved').toContainText(/approved/i, { timeout: 15_000 })
      const again = await send(2)
      expect(again.status, `the approved retry: ${said(again)}`).toBe(200)
      await expect.poll(() => agentBalance(api, tb), { timeout: 30_000, message: 'the money arrived' }).toBeGreaterThanOrEqual(bBefore + 2)
      expect(await agentBalance(api, ta), 'the money left').toBeLessThanOrEqual(aBefore - 2)
      const third = await send(2)
      expect(third.status, 'one approval lets one spend through').toBe(403)
      return `parked (approval_pending), approved in Settings → Approvals, the retry settled (2 moved), the next one parked again`
    })

    await steps.run('deny-keeps-it-blocked', 'ui:developer', async () => {
      if (mode !== 'enforce') return new NotMeasuredHere(`agent RBAC is ${mode} on this frame`)
      await openRoute(page, '/settings?tab=approvals')
      const row = page.locator(`.spa-row:has(.spa-did[title="${a.did}"]):has(.spa-status--pending)`)
      await expect(row, 'the next ask is in the queue').toHaveCount(1, { timeout: 20_000 })
      await row.locator('.spa-btn--no').click()
      await expect(page.locator('.spa-msg--ok'), 'the queue says it denied').toContainText(/denied/i, { timeout: 15_000 })
      const after = await send(2)
      expect(after.status, `a spend after the deny: ${said(after)}`).toBe(403)
      return 'denied in Settings → Approvals; the agent\'s next spend is refused again'
    })

    await steps.run('a-delegation-grant-made-on-the-panel-is-held-and-revoked', 'ui:developer', async () => {
      // a dev grant delegates the authority of the developer it names, honoured when the agent's token carries a matching
      // act; the registry takes only the caller's own (a grant to a second developer is refused by design)
      const me = await api.json('GET', '/api/v1/developers/me', { token: dev.token })
      const gid = String(me.body?.id ?? '')
      if (!gid) throw new Error(`the owner's own read carried no id (${me.status})`)
      const held = (await authz()).effective_permissions
      if (!held.length) return new NotMeasuredHere('the agent holds no permission to delegate')
      await openAccess()
      const form = panel.locator('.aap-grantform')
      await form.locator('select').selectOption('dev')
      // since V0620 the picker offers only what a developer may delegate (the registry's delegatable set for a dev
      // principal), no longer every permission: the grant names one the agent holds AND the panel offers
      const offeredPerms = (await form.locator('.aap-permpick .aap-permopt').allInnerTexts()).map((x) => x.trim())
      const perm = held.find((p: string) => offeredPerms.includes(p))
      if (!perm) return new NotMeasuredHere(`the panel offers no permission this agent holds (offered: ${offeredPerms.join(', ') || 'none'})`)
      const ref = form.locator('input.aap-in--sm').first()
      await expect(ref, 'the form names the owner: a dev grant delegates your own authority').toHaveValue(gid, { timeout: 10_000 })
      expect(await ref.getAttribute('readonly'), 'and a member cannot name another developer').not.toBeNull()
      const offered = await form.locator('select option').evaluateAll((os) => os.map((o) => (o as HTMLOptionElement).value))
      expect(offered, 'no agent principal (admin-only) offered to a member').toEqual(['dev', 'org'])
      await form.locator('.aap-permpick .aap-permopt').filter({ hasText: new RegExp(`^${esc(perm)}$`) }).click()
      await form.locator(':scope > button.aap-btn--sm').click()
      const grantRow = panel.locator('.aap-row').filter({ has: page.locator('.aap-row-principal', { hasText: new RegExp(`^dev:${esc(gid)}$`) }) })
      await expect(grantRow.first(), 'the grant is on the panel').toBeVisible({ timeout: 20_000 })
      const grants = async () => {
        const r = await api.json('GET', `/api/v1/agents/${enc(a.did)}/delegations`, { token: dev.token })
        return ((r.body?.grants || []) as any[]).filter((g) => g.principal === `dev:${gid}` && !g.revoked)
      }
      expect((await grants()).length, 'the registry holds the grant').toBe(1)
      await grantRow.first().locator('.aap-row-x').click()
      await expect.poll(async () => (await grants()).length, { timeout: 15_000, message: 'the grant revoked' }).toBe(0)
      return `a grant of the owner's own ${perm} (dev:${gid}) made on the panel, held, and revoked; the form named the owner, fixed`
    })

    await steps.run('a-refused-save-keeps-the-panel', 'ui:developer', async () => {
      // V0689 89-LH: the field "Rate limit" is "Payments per hour" now; it still writes rate_per_hour, which takes 1 or more
      await openAccess()
      await field('Payments per hour').fill('0')
      await panel.locator('.aap-actions .aap-btn--primary').click()
      const refusal = panel.locator('.aap-actions [data-testid="aap-refused"]')
      await expect(refusal, 'the refusal is said beside Save').toBeVisible({ timeout: 15_000 })
      const words = (await refusal.innerText()).trim()
      expect(words, 'in words, naming the field').toMatch(/rate per hour/i)
      expect(words, 'never JSON').not.toMatch(/[{}[\]]/)
      await expect(panel.locator('.aap-role-picker'), 'the panel is still there').toBeVisible()
      expect(await field('Payments per hour').inputValue(), 'the value typed is kept').toBe('0')
      return `0 payments per hour refused: "${words.slice(0, 120)}"; the panel and the edit kept`
    })
  } finally {
    // the agent as found, over the API (whatever step stopped the walk)
    await api.json('PUT', `/api/v1/agents/${enc(a.did)}/authz`, { token: dev.token, body: {
      roles: held.length ? held : undefined,
      spend_policy: { max_per_tx: null, max_per_day: null, allowed_currencies: null, counterparty_mode: 'any',
        counterparty_allow: null, require_approval_above: null, rate_per_hour: null, geo_allow: null } } }).catch(() => null)
    for (const ask of await pendingAsks().catch(() => [] as any[])) {
      await api.json('POST', `/api/v1/agents/authz/spend-approvals/${enc(ask.id)}/deny`, { token: dev.token }).catch(() => null)
    }
  }
  await settle(page)
})
