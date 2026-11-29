/**
 * The sweep (§FESUITE): every developer this run registered first revokes its own agents, deletes the organizations it made in this run, then asks for its own
 * deletion (the product's paths: the owner's soft delete of each agent, then 202, the account pending deletion,
 * anonymised by the deletion worker after its grace period). Only accounts in this run's ledger, and only ones
 * carrying its prefix, are touched; the ledger then keeps the outcome and loses the password.
 *
 * Why the agents first (2026-10-02, agentvault2-0f's measurement): a pending deletion keeps the account for its 14-day
 * grace, and an agent's locked reputation bond kept that account a governance MEMBER the whole time (30 of
 * sbx-alpha's 41 members were swept fesuite accounts, which raised every member-mode quorum; a proposal failed on
 * exactly that arithmetic). A revoked agent's bond no longer qualifies (services/membership.py reads the agent's
 * status), and its cards leave discovery. Releasing the bond cannot do it: the owner's unlock is the maturity unlock,
 * and a bond posted minutes earlier answers 409.
 *
 * A 409 from request-deletion is a REFUSAL, never "already requested" (an account already pending answers its
 * acknowledgement again): account_deletion.py refuses one with a pending fiat purchase or an active dispute. The sweep
 * read it as done, so both parties of every 33-disputes run stayed behind with their dispute open (11 open disputes
 * between fesuite agents on sbx-alpha, 2026-10-02) and, the ledger's passwords scrubbed, out of reach. Now a dispute
 * between two of THIS run's agents is dismissed by the frame admin and the deletion asked once more. DISMISSED pays
 * nothing (crud_disputes.process_compensation compensates only a ruling for the complainant); a dispute linked to a
 * contract, or with a party this run did not make, is left alone and named. What still refuses is counted as not swept.
 *
 * What an agent holds goes back to the frame's treasury before its owner deletes it (agentvault2-5b, 2026-10-25, the rule
 * of the MCP tester's Throwaways.close(), V0638 71de4e40): every developer's first agent is paid the genesis grant from
 * the treasury, and the owner's delete is a soft delete that keeps it. Measured 2026-10-24, 2,381,532 on sbx-beta and
 * 866,802 on sbx-alpha sat in revoked agents since 09-04, mostly this suite's and the federation suite's. The owner reads
 * the balances (POST /developers/me/agents/balances, 50 at a time; an entry carrying `error` is UNREAD, since the route
 * answers "0" beside it) and the frame admin returns exactly the amount read (POST /teg/treasury/receive, booked as a
 * transfer, delta 0). What could not be returned is said on the account's line, never as a red. An agent a lifecycle
 * deleted itself is listed as revoked and cannot be read here: it is counted, not returned.
 */
import { request, type APIRequestContext } from '@playwright/test'
import { API_URL, PREFIX, adminCredentials } from './support/env'
import { isOurs, readLedger, scrubLedger } from './support/accounts'

const listOf = (b: any, ...keys: string[]): any[] => {
  if (Array.isArray(b)) return b
  for (const k of keys) if (Array.isArray(b?.[k])) return b[k]
  return []
}

export default async function globalTeardown(): Promise<void> {
  const ledger = readLedger()
  const devs = ledger.filter((r) => r.kind === 'developer' && r.password && isOurs(String(r.name || '')))
  if (!devs.length) return
  // the agents this run made: a dispute is ours to dismiss only when BOTH its parties are among them
  const runDids = new Set(ledger.filter((r) => r.kind === 'agent' && r.did).map((r) => String(r.did)))
  const ctx = await request.newContext({ baseURL: API_URL })
  const outcomes = new Map<string, string>()
  let adminAuth: Record<string, string> | null | undefined
  const asAdmin = async (): Promise<Record<string, string> | null> => {
    if (adminAuth !== undefined) return adminAuth
    const admin = adminCredentials()
    // the shared admin logs in over the API and never signs out (a sign-out would end every tool's session on it)
    const r = admin ? await ctx.post('/api/v1/auth/login', { form: { username: admin.email, password: admin.password }, failOnStatusCode: false }) : null
    const t = r && r.status() === 200 ? (await r.json().catch(() => null))?.access_token : null
    adminAuth = t ? { authorization: `Bearer ${t}` } : null
    return adminAuth
  }
  const dismissOurDisputes = async (auth: Record<string, string>, dids: string[]): Promise<string[]> => {
    const said: string[] = []
    for (const did of dids) {
      const r = await ctx.get(`/api/v1/disputes/agent/${encodeURIComponent(did)}`, { headers: auth, failOnStatusCode: false })
      const rows = r.status() === 200 ? listOf(await r.json().catch(() => null), 'disputes', 'items', 'results') : []
      for (const d of rows) {
        if (!/^(OPEN|VOTING)$/i.test(String(d?.status || ''))) continue
        const ours = runDids.has(String(d?.complainant_did || '')) && runDids.has(String(d?.defendant_did || ''))
        if (!ours || d?.contract_id || d?.contract_ref) {
          said.push(`dispute #${d?.id} left (${ours ? 'linked to a contract' : 'a party this run did not make'})`)
          continue
        }
        const admin = await asAdmin()
        if (!admin) { said.push(`dispute #${d?.id} left (no admin credentials)`); continue }
        const ruled = await ctx.put(`/api/v1/admin/disputes/${encodeURIComponent(String(d.id))}/ruling?ruling=DISMISSED`, { headers: admin, failOnStatusCode: false })
        said.push(`dispute #${d.id} ${ruled.status() === 200 ? 'dismissed' : `not dismissed (${ruled.status()})`}`)
      }
    }
    return said
  }
  // the owner reads, the frame admin returns exactly what was read; the line says what stayed behind
  const returnBalances = async (auth: Record<string, string>, dids: string[]): Promise<string> => {
    let returned = 0
    let units = 0
    const left: string[] = []
    for (let i = 0; i < dids.length; i += 50) {
      const chunk = dids.slice(i, i + 50)
      const r = await ctx.post('/api/v1/developers/me/agents/balances', { headers: auth, data: { agent_dids: chunk }, failOnStatusCode: false })
      const balances: any = r.status() === 200 ? (await r.json().catch(() => null))?.balances : null
      for (const did of chunk) {
        const e = balances?.[did]
        if (!e || typeof e !== 'object' || e.error) {
          left.push(`…${did.slice(-8)} unread (${String(e?.error || `balances ${r.status()}`).slice(0, 40)})`)
          continue
        }
        const read = String(e.balance ?? '').trim()
        const held = Number(read)   // "1E+3" reads as 1000; the amount sent back is the string as read
        if (!read || !Number.isFinite(held)) { left.push(`…${did.slice(-8)} unread (the read said ${JSON.stringify(e.balance)})`); continue }
        if (held <= 0) continue
        const admin = await asAdmin()
        if (!admin) { left.push(`…${did.slice(-8)} ${read} held, not returned (no admin credentials)`); continue }
        const back = await ctx.post('/api/v1/teg/treasury/receive', {
          headers: admin,
          data: { source_agent_did: did, amount: read, reason: 'fesuite_fixture_retired', reference_id: `fesuite-retire-${did.slice(-12)}` },
          failOnStatusCode: false,
        })
        if (back.status() === 200) { returned += 1; units += held }
        else left.push(`…${did.slice(-8)} ${read} held, not returned (treasury receive ${back.status()})`)
      }
    }
    return `balances returned ${returned}${returned ? ` (${+units.toFixed(6)})` : ''}${left.length ? `, not ${left.length}: ${left.slice(0, 3).join(', ')}${left.length > 3 ? ', …' : ''}` : ''}`
  }
  // The organizations this account made in this run (name or slug carrying the run's prefix), deleted by their owner as the
  // product deletes one (DELETE /organizations/{id}: a soft delete, the owner only; 409 while its treasury holds something).
  // A lifecycle that stopped before its own delete step left them listed on Firms (24 on sbx-alpha after a 03:xxZ run,
  // session-code's measurement 2026-11-08 seq 2403). A refusal is said on the account's line, never a red.
  const deleteOurOrganizations = async (auth: Record<string, string>): Promise<string> => {
    const r = await ctx.get('/api/v1/organizations', { headers: auth, failOnStatusCode: false })
    if (r.status() !== 200) return `organizations unlisted ${r.status()}`
    const ours = listOf(await r.json().catch(() => null))
      .filter((o) => o?.id && o?.is_active !== false && (isOurs(String(o?.name || '')) || isOurs(String(o?.slug || ''))))
    if (!ours.length) return ''
    let deleted = 0
    const refused: string[] = []
    for (const o of ours) {
      const d = await ctx.delete(`/api/v1/organizations/${encodeURIComponent(String(o.id))}`, { headers: auth, failOnStatusCode: false })
      if (d.status() === 200 || d.status() === 204) deleted += 1
      else refused.push(String(d.status()))
    }
    return `organizations deleted ${deleted}/${ours.length}${refused.length ? ` (refused ${refused.join(',')})` : ''}`
  }

  const requestDeletion = (c: APIRequestContext, auth: Record<string, string>, password: string) => c.post('/api/v1/account/request-deletion', {
    headers: auth,
    data: { password, confirmation: 'DELETE MY ACCOUNT' },
    failOnStatusCode: false,
  })
  try {
    for (const d of devs) {
      const email = String(d.email)
      const login = await ctx.post('/api/v1/auth/login', { form: { username: email, password: String(d.password) }, failOnStatusCode: false })
      const token = login.status() === 200 ? (await login.json().catch(() => null))?.access_token : null
      if (!token) {
        // A lifecycle that deleted or locked its own account leaves nothing to sweep, and says so in the ledger.
        outcomes.set(email, `login ${login.status()}`)
        continue
      }
      const auth = { authorization: `Bearer ${token}` }
      const listed = await ctx.get('/api/v1/developers/me/agents', { headers: auth, failOnStatusCode: false })
      const body: any = listed.status() === 200 ? await listed.json().catch(() => null) : null
      const agents: any[] = listOf(body, 'agents', 'items')
      const dids = agents.map((a) => String(a?.did || '')).filter(Boolean)
      // before any delete: a revoked agent's balance can no longer be read through the owner's batch route
      const live = agents.filter((a) => a?.did && a?.status !== 'revoked').map((a) => String(a.did))
      const money = listed.status() === 200 && live.length
        ? await returnBalances(auth, live).catch((e) => `balances not returned (${String(e?.name || 'an error')})`)   // a failed return never stops the deletes
        : ''
      let revoked = 0
      let already = 0
      const refused: string[] = []
      for (const a of agents) {
        const did = String(a?.did || '')
        if (!did) continue
        if (a?.status === 'revoked') { already += 1; continue }
        const r = await ctx.delete(`/api/v1/developers/me/agents/${encodeURIComponent(did)}`, { headers: auth, failOnStatusCode: false })
        if (r.status() === 204 || r.status() === 200) revoked += 1
        else refused.push(String(r.status()))
      }
      const parts = [listed.status() === 200
        ? `agents revoked ${revoked}/${agents.length - already}${already ? `, ${already} already revoked` : ''}${refused.length ? ` (refused ${refused.join(',')})` : ''}`
        : `agents unlisted ${listed.status()}`]
      if (money) parts.push(money)
      const orgs = await deleteOurOrganizations(auth).catch((e) => `organizations not deleted (${String(e?.name || 'an error')})`)
      if (orgs) parts.push(orgs)
      let del = await requestDeletion(ctx, auth, String(d.password))
      if (del.status() === 409) {
        const why = String((await del.json().catch(() => null))?.detail || '')
        if (/dispute/i.test(why)) {
          parts.push(...await dismissOurDisputes(auth, dids))
          del = await requestDeletion(ctx, auth, String(d.password))
        }
        if (del.status() === 409) parts.push(`refused: ${String((await del.json().catch(() => null))?.detail || why).slice(0, 90)}`)
      }
      // the deletion's status closes the line: the count below reads it there
      outcomes.set(email, `${parts.join('; ')}; request-deletion ${del.status()}`)
    }
  } finally {
    await ctx.dispose()
    scrubLedger(outcomes)
  }
  const bad = [...outcomes.values()].filter((v) => !/ (200|202)$/.test(v)).length
  process.stdout.write(`[fesuite] sweep (${PREFIX}): ${outcomes.size} account(s), ${outcomes.size - bad} deletion requested${bad ? `, ${bad} not (see created.jsonl)` : ''}\n`)
}
