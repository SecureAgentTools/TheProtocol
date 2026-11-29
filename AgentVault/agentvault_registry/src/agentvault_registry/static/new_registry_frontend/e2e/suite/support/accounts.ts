/**
 * The run's own accounts (§FESUITE): every developer the suite needs, it registers itself under the run's prefix, and
 * every one of them is written to the run's ledger the moment it exists, so the sweep can find it even when the run
 * dies half-way. The suite never borrows a person's account and never shares an account between the browser and its
 * own API calls in a way that logs either out (POST /auth/logout revokes a developer's tokens everywhere).
 *
 * Passwords are generated per account and never printed.
 */
import crypto from 'node:crypto'
import fs from 'node:fs'
import path from 'node:path'
import type { BrowserContext, Page } from '@playwright/test'
import type { Api } from './fixtures'
import { OUT_DIR, PREFIX, adminCredentials, uniqueName } from './env'

export interface Developer {
  name: string
  email: string
  password: string
  token: string
  /** Shown once at registration; kept in memory for the recovery-key lifecycle, never written anywhere. */
  recoveryKeys: string[]
}

export const SESSION_KEY = 'sovereign_auth_token'
/** The throwaway domain every suite address is made in (a lifecycle that types an address uses it too). */
export const MAIL_DOMAIN = 'throwaway-pl.example.com'

/** At least 12 characters with upper, lower, digit and a special character (the registry's rule). */
export function newPassword(): string {
  const al = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789'
  const sp = '!@%^&*'
  const b = crypto.randomBytes(24)
  let p = ''
  for (let i = 0; i < 18; i++) p += al[b[i] % al.length]
  return `${p}${sp[b[18] % sp.length]}Q${sp[b[19] % sp.length]}7a`
}

/** The ledger of what this run created: one JSON line per object, read by the sweep. */
export function ledger(kind: string, record: Record<string, unknown>): void {
  fs.mkdirSync(OUT_DIR, { recursive: true })
  const line = JSON.stringify({ at: new Date().toISOString(), kind, ...record }) + '\n'
  // 0600: until the sweep scrubs them, the throwaway accounts' passwords are in this file.
  fs.appendFileSync(path.join(OUT_DIR, 'created.jsonl'), line, { mode: 0o600 })
}

/** After the sweep: the ledger keeps what was created and what became of it, never a password. */
export function scrubLedger(outcomes: Map<string, string>): void {
  const f = path.join(OUT_DIR, 'created.jsonl')
  if (!fs.existsSync(f)) return
  const lines = readLedger().map((r) => {
    const { password: _drop, ...rest } = r
    const key = String(r.email || r.did || r.name || '')
    return JSON.stringify(outcomes.has(key) ? { ...rest, swept: outcomes.get(key) } : rest)
  })
  fs.writeFileSync(f, lines.join('\n') + (lines.length ? '\n' : ''), { mode: 0o600 })
}

export function readLedger(): Array<Record<string, any>> {
  const f = path.join(OUT_DIR, 'created.jsonl')
  if (!fs.existsSync(f)) return []
  return fs.readFileSync(f, 'utf8').split('\n').filter(Boolean).map((l) => JSON.parse(l))
}

// Kept per registry (the request context an Api talks through): a lifecycle that registers on a peer as well (92's
// delegate) asks THAT registry whether it wants an invite code. One cache for the run made the peer inherit the
// target's answer and its admin token: on sbxalphaop (invites required) the delegate's code was minted at sbx-alpha
// with the operator's admin token and answered 401 (fes-20261011T112403Z-4714), where sbx-alpha needs no code at all.
const inviteGates = new WeakMap<object, Promise<boolean>>()
const inviteAdminTokens = new WeakMap<object, Promise<string>>()

/** Where registration needs an invite code (beta_invite_required: the sandbox's operators), the run's admin mints a
 *  single-use one per account, as a person is handed one; elsewhere none is asked. */
async function inviteFor(api: Api, kind: string): Promise<string | undefined> {
  let gate = inviteGates.get(api.ctx)
  if (!gate) {
    gate = api.json('GET', '/api/v1/auth/registration-config').then((r) => r.body?.beta_invite_required === true, () => false)
    inviteGates.set(api.ctx, gate)
  }
  if (!(await gate)) return undefined
  const admin = adminCredentials()
  if (!admin) throw new Error('registration here needs an invite code, and the run has no admin to mint one (FESUITE_ADMIN_EMAIL)')
  // the run's admin is the TARGET's: at another registry that asks for codes this login fails and says so
  let adminToken = inviteAdminTokens.get(api.ctx)
  if (!adminToken) {
    adminToken = api.login(admin.email, admin.password)
    inviteAdminTokens.set(api.ctx, adminToken)
  }
  const r = await api.json('POST', '/api/v1/admin/invite-codes/generate', {
    token: await adminToken, body: { count: 1, max_uses: 1, note: `${PREFIX} ${kind}` },
  })
  const code = r.body?.codes?.[0]?.code
  if (r.status >= 300 || !code) throw new Error(`minting an invite code answered ${r.status}`)
  return String(code)
}

/** A fresh developer registered over the API (setup for a lifecycle that is not about registering). */
export async function registerDeveloper(api: Api, kind = 'dev'): Promise<Developer> {
  const name = uniqueName(kind)
  const email = `${name}@${MAIL_DOMAIN}`
  const password = newPassword()
  const invite = await inviteFor(api, kind)
  const r = await api.json('POST', '/api/v1/auth/register', {
    body: { name, email, password, tos_accepted: true, age_confirmed: true, ...(invite ? { invite_code: invite } : {}) },
  })
  if (r.status !== 200 && r.status !== 201) {
    throw new Error(`register answered ${r.status}: ${JSON.stringify(r.body).slice(0, 200)}`)
  }
  // Store the password ON the ledger (the run's private output) so the sweep can request the self-deletion; the
  // ledger stays in the run directory, never in a report.
  ledger('developer', { name, email, password, via: 'api' })
  const token = await api.login(email, password)
  const recoveryKeys: string[] = Array.isArray(r.body?.recovery_keys) ? r.body.recovery_keys : []
  return { name, email, password, token, recoveryKeys }
}

/** A developer session in a context without typing: the console restores a session from this key at boot. */
export async function seedSession(context: BrowserContext, token: string): Promise<void> {
  await context.addInitScript(([key, t]) => {
    try { if (!sessionStorage.getItem(key)) sessionStorage.setItem(key, t) } catch { /* the page will ask for a login */ }
  }, [SESSION_KEY, token] as const)
}

/**
 * The legal re-consent modal covers every control for an account registered over the API (it accepted no document
 * through the page), and for the frame admin while a new version of the terms awaits it. A person meets it once and
 * picks "later" (the console keeps that for the browser session; nothing is written to the account); so does the suite,
 * and it counts every press, so a lifecycle that must never meet the prompt can say so (reconsentPassed).
 */
const laterPressed = new WeakMap<Page, number>()
const answeredByHandler = new WeakSet<Page>()

/** How many times the suite answered the re-consent prompt with "Later" on this page (the helper and the handler). */
export function reconsentPassed(page: Page): number {
  return laterPressed.get(page) || 0
}

export async function passReconsent(page: Page): Promise<boolean> {
  // A page that carries the handler leaves the prompt to it (the next action or assertion answers it, counted): a click
  // of ours on "Later" is itself an action, so the handler pressed it first and our click then waited 20 s for a button
  // that had gone (43-admin-read, run fes-20261002T210944Z-b053, the prompt already open when openRoute looked)
  if (answeredByHandler.has(page)) return false
  const later = page.locator('[data-testid="legal-reconsent-later"]')
  if ((await later.count()) && (await later.first().isVisible().catch(() => false))) {
    await later.first().click()
    await later.first().waitFor({ state: 'hidden' })
    laterPressed.set(page, reconsentPassed(page) + 1)
    return true
  }
  return false
}

/**
 * The prompt opens once /developers/me has answered, which can be after openRoute's settle (a profile read already in
 * flight is not one that settle saw start): in run fes-20261002T205332Z-bf04 it opened over the MCP tester's tabs after
 * the one look passReconsent takes, and every click behind it timed out. Playwright's locator handler answers it
 * whenever it stands in front of an action or an assertion, at whatever moment it opened; each press is counted.
 */
export async function passReconsentWhenever(page: Page): Promise<void> {
  const later = page.locator('[data-testid="legal-reconsent-later"]')
  await page.addLocatorHandler(later, async () => {
    await later.first().click({ timeout: 5_000 })
    laterPressed.set(page, reconsentPassed(page) + 1)
  })
  answeredByHandler.add(page)
}

/**
 * V0662 (gwo_810dc610): answer the re-consent prompt NOW, for a check that reads the page without an action. The locator
 * handler above answers it only before an action or an assertion, and a whole-page check (the route sweeps) runs neither:
 * on sbx-alpha the prompt stood over every admin page of the nightly from 11-01 to 11-13 and axe checked the prompt alone
 * (15 rules, 0 violated, 42 of 42 admin rows). A press of ours races the handler's: whichever presses first, the prompt
 * is gone, and a press is counted once. True when the prompt stood and is gone now.
 */
export async function answerReconsentNow(page: Page): Promise<boolean> {
  const standing = () => page.evaluate(() => {
    const d = document.querySelector('[data-testid="legal-reconsent"]')
    return !!d && d.getBoundingClientRect().width > 0
  }).catch(() => false)
  if (!(await standing())) return false
  const before = reconsentPassed(page)
  await page.locator('[data-testid="legal-reconsent-later"]').first().click({ timeout: 5_000 }).catch(() => {})
  await page.waitForFunction(() => !document.querySelector('[data-testid="legal-reconsent"]'), null, { timeout: 5_000 }).catch(() => {})
  if (await standing()) return false
  if (reconsentPassed(page) === before) laterPressed.set(page, before + 1)
  return true
}

/** The run's prefix check: the sweep deletes only what carries it. */
export function isOurs(nameOrEmail: string): boolean {
  return nameOrEmail.toLowerCase().startsWith(PREFIX)
}

export interface CreatedAgent { did: string; clientId: string; clientSecret: string }

/**
 * An agent made over the API (setup for a lifecycle that is not about creating one): the bootstrap token, then
 * create_agent with an endpoint under tester.theprotocol.cloud, a name no DNS record answers (never dialled). V0650 (e)
 * refuses a special-use name on this rail (.local, .invalid, .test, .example, .localhost: 400), and the V0650 proof's
 * first console pass (fes-20261031T120309Z-9b3d) lost 74 steps to the old .invalid host. The secret stays in memory; the
 * ledger keeps the DID.
 */
export function agentHost(tag: string): string {
  return `https://${tag}-${crypto.randomBytes(3).toString('hex')}.tester.theprotocol.cloud`
}

export async function createAgentApi(api: Api, dev: Developer, hint = 'fesuite'): Promise<CreatedAgent> {
  const bt = await api.json('POST', '/api/v1/onboard/bootstrap/request-token', { token: dev.token, body: { agent_type_hint: hint } })
  const bootstrap = bt.body?.bootstrap_token
  if (bt.status !== 200 || !bootstrap) throw new Error(`bootstrap token answered ${bt.status}`)
  const host = agentHost(PREFIX)
  const r = await api.json('POST', '/api/v1/onboard/create_agent', {
    headers: { 'Bootstrap-Token': bootstrap },
    body: { agent_did_method: 'theprotocol', agent_host: host },
  })
  if (!r.body?.agent_did || !r.body?.client_secret) throw new Error(`create_agent answered ${r.status}`)
  ledger('agent', { did: r.body.agent_did, owner: dev.email, via: 'api' })
  return { did: r.body.agent_did, clientId: r.body.client_id, clientSecret: r.body.client_secret }
}

/**
 * The rows of GET /developers/me/agents the owner rail (POST …/session-token) can mint for: the registry mints only for
 * an agent whose status is "active" (routers/developers.py owner_mint_refusal). A deleted agent stays listed as revoked
 * and the list is newest first, so on the shared admin a run's own deleted agents lead it (sbx-beta 2026-10-24: the
 * newest ten all revoked, 403 each). A row with no status is still tried.
 */
export function actableAgentRows(rows: any[]): any[] {
  return rows.filter((x) => x?.did && (x.status == null || x.status === 'active'))
}

/** Make an owned agent the one the console acts as at its next load (the auth store restores activeAgentId). */
export async function seedActiveAgent(context: BrowserContext, did: string): Promise<void> {
  await context.addInitScript((d) => {
    try { if (!localStorage.getItem('activeAgentId')) localStorage.setItem('activeAgentId', d) } catch { /* storage blocked */ }
  }, did)
}

/** An agent's own token (the OAuth2 password form: client_id + client_secret), for read-back as that agent. */
export async function agentToken(api: Api, agent: CreatedAgent): Promise<string> {
  const r = await api.json('POST', '/api/v1/auth/agent/token', { form: { username: agent.clientId, password: agent.clientSecret } })
  const t = r.body?.access_token
  if (r.status !== 200 || !t) throw new Error(`agent token answered ${r.status}`)
  return t
}

/** An agent's liquid balance as its TEG reports it (balances may arrive in scientific notation: "1E+3"). */
export async function agentBalance(api: Api, token: string): Promise<number> {
  const r = await api.json('GET', '/api/v1/teg/balance', { token })
  if (r.status !== 200) throw new Error(`balance answered ${r.status}`)
  const b = r.body || {}
  const v = b.balance ?? b.liquid_balance ?? b.available_balance ?? b.available
  const n = Number(v)
  if (!Number.isFinite(n)) throw new Error('the balance read carried no number')
  return n
}

/** Where the console keeps the keys of agents it can act as (services/credentialVault.ts PLAIN_KEY). */
export const VAULT_KEY = 'agentvault_agent_credentials'

/**
 * Put agents' keys where the console keeps them, owned by the developer, exactly as entering them on My Agents leaves
 * them (09-wallet drives that door itself; a lifecycle about something else starts from its result). Seeds once: a
 * later write by the page is never overwritten.
 */
export async function seedVault(context: BrowserContext, api: Api, dev: Developer, agents: CreatedAgent[]): Promise<void> {
  const me = await api.json('GET', '/api/v1/developers/me', { token: dev.token })
  if (me.status !== 200 || me.body?.id === undefined) throw new Error(`developers/me answered ${me.status}`)
  const owner = String(me.body.id)
  const rows: Record<string, unknown> = {}
  for (const a of agents) {
    rows[a.did] = { did: a.did, client_id: a.clientId, client_secret: a.clientSecret, owner_developer_id: owner, created_at: new Date().toISOString() }
  }
  await context.addInitScript(([k, v]) => {
    try { if (!localStorage.getItem(k)) localStorage.setItem(k, v) } catch { /* storage blocked */ }
  }, [VAULT_KEY, JSON.stringify(rows)] as const)
}
