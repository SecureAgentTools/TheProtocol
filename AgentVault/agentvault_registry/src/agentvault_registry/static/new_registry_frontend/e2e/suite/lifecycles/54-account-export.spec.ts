/**
 * "Download my data", held to what the Privacy Policy promises (§FESUITE; Privacy § 6, Art. 20 GDPR: "Settings offers
 * a download of your account data as one JSON document"; §LEGALKIT's GET /developers/me/export). A person with an
 * agent, an organization, a webhook, a support ticket and an API key presses the button on Settings' Security tab, the
 * browser saves the file, and the file is read three ways:
 *   - whole: the profile, the agent, the organization membership, the webhook, the ticket, the key (by its public
 *     prefix) and the record of the terms accepted at registration are all in it;
 *   - without a secret: none of the secrets this run holds for the person (the password, the session token, the API
 *     key, the agent's client secret, the webhook's signing secret, the recovery keys) and no password hash appear
 *     anywhere in its text (the export's own promise: "Hashed material, tokens and secrets are never in it");
 *   - only theirs: nothing of a second person on the same frame (their address, their agent, their key's prefix).
 * The file is deleted after it is read; nothing of its content is recorded but what the checks name.
 */
import fs from 'node:fs'
import path from 'node:path'
import crypto from 'node:crypto'
import { test, expect } from '../support/fixtures'
import { createAgentApi, ledger, registerDeveloper, seedSession, type CreatedAgent, type Developer } from '../support/accounts'
import { OUT_DIR, PREFIX, uniqueName } from '../support/env'
import { openRoute, settle } from '../support/ui'

interface Person {
  dev: Developer
  agent: CreatedAgent
  orgId: string
  hookUrl: string
  hookSecret: string
  ticketSubject: string
  keyPlain: string
  keyPrefix: string
  keyName: string
}

const list = (b: any, ...keys: string[]): any[] => {
  if (Array.isArray(b)) return b
  for (const k of keys) if (Array.isArray(b?.[k])) return b[k]
  return []
}

/** One person with one of everything the export lists, made over the API; the secrets stay in memory. */
async function person(api: Parameters<typeof registerDeveloper>[0], kind: string): Promise<Person> {
  const dev = await registerDeveloper(api, kind)
  const agent = await createAgentApi(api, dev, 'fesuite-export')

  const orgName = uniqueName('org')
  const o = await api.json('POST', '/api/v1/organizations', { token: dev.token, body: { name: orgName, description: 'account export fixture' } })
  if (o.status >= 300 || !o.body?.id) throw new Error(`organization create answered ${o.status}`)
  ledger('organization', { id: o.body.id, name: orgName, owner: dev.email })

  const hookUrl = `https://${PREFIX}-${crypto.randomBytes(3).toString('hex')}.example.test/hook`
  const ev = await api.json('GET', '/api/v1/webhooks/events/supported', { token: dev.token })
  const events: string[] = list(ev.body, 'events', 'supported_events').map((e: any) => (typeof e === 'string' ? e : e.event || e.name)).filter(Boolean)
  const h = await api.json('POST', '/api/v1/webhooks', { token: dev.token, body: { url: hookUrl, events: events.slice(0, 1) } })
  if (h.status >= 300 || !h.body?.id) throw new Error(`webhook create answered ${h.status}`)

  const ticketSubject = uniqueName('ticket')
  const t = await api.json('POST', '/api/v1/support/tickets', { token: dev.token, body: { subject: ticketSubject, message: 'account export fixture' } })
  if (t.status >= 300 || !t.body?.id) throw new Error(`ticket create answered ${t.status}`)

  const keyName = uniqueName('key')
  const k = await api.json('POST', '/api/v1/auth/api-keys', { token: dev.token, body: { key_name: keyName } })
  const keyPlain = String(k.body?.plain_api_key ?? k.body?.api_key ?? '')
  const keyPrefix = String(k.body?.api_key_info?.key_prefix ?? k.body?.key_prefix ?? '')
  if (k.status >= 300 || !keyPlain || !keyPrefix) throw new Error(`api key create answered ${k.status} without a key and its prefix`)

  return { dev, agent, orgId: String(o.body.id), hookUrl, hookSecret: String(h.body?.secret ?? ''), ticketSubject, keyPlain, keyPrefix, keyName }
}

test('account_export_is_whole_secret_free_and_only_theirs', async ({ page, context, steps, api, a11y }) => {
  test.setTimeout(6 * 60_000)
  let a = null as Person | null
  let b = null as Person | null
  await steps.run('setup-two-people', 'ui:developer', async () => {
    a = await person(api, 'export')
    b = await person(api, 'exportb')
    return `${a.dev.name} and ${b.dev.name}, each with an agent, an organization, a webhook, a ticket and a key`
  })
  if (!a || !b) throw new Error('the two people were not made')
  const me: Person = a
  const other: Person = b

  let text = ''
  let doc: any = null
  await steps.run('download-my-data', 'ui:developer', async () => {
    await seedSession(context, me.dev.token)
    await openRoute(page, '/settings?tab=security')
    const button = page.locator('[data-testid="st-export-data"]')
    await expect(button, 'the "Download my data" button on the Security tab').toBeVisible()
    await a11y(page, 'settings-security-your-data')
    const [download] = await Promise.all([page.waitForEvent('download', { timeout: 60_000 }), button.click()])
    // saveAs works for a browser in another network namespace too (path() does not); the file holds a throwaway's
    // data and is deleted as soon as it is read
    const file = path.join(OUT_DIR, `account-export-${crypto.randomBytes(4).toString('hex')}.json`)
    fs.mkdirSync(OUT_DIR, { recursive: true })
    await download.saveAs(file)
    try { text = fs.readFileSync(file, 'utf8') } finally { fs.rmSync(file, { force: true }) }
    await settle(page)
    await expect(page.locator('.st-danger-error'), 'the page reported the export as failed').toHaveCount(0)
    doc = JSON.parse(text)
    return `${download.suggestedFilename()}: ${text.length} characters of JSON, export_version ${doc.export_version}`
  })

  await steps.check('the-export-is-whole', 'ui:developer', async () => {
    const missing: string[] = []
    if (doc?.profile?.email !== me.dev.email) missing.push('the profile\'s address')
    if (doc?.profile?.name !== me.dev.name) missing.push('the profile\'s name')
    if (!list(doc?.agents).some((x: any) => x?.did === me.agent.did)) missing.push('the agent')
    if (!list(doc?.organization_memberships).some((x: any) => String(x?.organization_id) === me.orgId)) missing.push('the organization membership')
    if (!list(doc?.webhooks).some((x: any) => x?.url === me.hookUrl)) missing.push('the webhook')
    if (!list(doc?.support_tickets).some((x: any) => x?.subject === me.ticketSubject)) missing.push('the support ticket')
    // a key is known by its name (stored as its description): every key's stored prefix is the same "avreg_"
    // (crud/developer.py API_KEY_PREFIX), so a prefix names no key (fes-20261003T021612Z-4325 read the other person's
    // "prefix" in this export: it was this person's own)
    if (!list(doc?.api_keys).some((x: any) => x?.description === me.keyName)) missing.push('the API key (by its name)')
    // the acceptance record, against the registry's own answer for the same account (GET /legal/acceptances)
    const held = await api.json('GET', '/api/v1/legal/acceptances', { token: me.dev.token })
    expect(held.status, 'the account\'s own acceptance record').toBe(200)
    const row = (x: any) => `${x?.document}|${x?.version}|${x?.accepted_at}`
    const registry = list(held.body?.acceptances).map(row).sort()
    const exported = list(doc?.legal_acceptances).map(row).sort()
    if (JSON.stringify(exported) !== JSON.stringify(registry)) missing.push(`the acceptance record (${exported.length} exported, ${registry.length} held)`)
    expect(missing, 'what the person gave that the export leaves out').toEqual([])
    return `profile, agent, membership, webhook, ticket, key and all ${registry.length} acceptance(s) the registry holds for the account`
  })

  await steps.check('the-export-holds-no-secret', 'ui:developer', async () => {
    const secrets: Array<[string, string]> = [
      ['the password', me.dev.password],
      ['the session token', me.dev.token],
      ['the API key', me.keyPlain],
      ['the agent\'s client secret', me.agent.clientSecret],
      ['the webhook\'s signing secret', me.hookSecret],
      ...me.dev.recoveryKeys.map((k, i) => [`recovery key ${i + 1}`, k] as [string, string]),
    ]
    const found = secrets.filter(([, v]) => v && v.length >= 8 && text.includes(v)).map(([what]) => what)
    // hashed material by its shape: bcrypt, argon2, a bare 64-hex digest under a name that says what it hashes
    if (/\$2[aby]\$\d\d\$|\$argon2(id|i|d)\$/.test(text)) found.push('a password hash')
    if (/"(hashed_password|password_hash|key_hash|hashed_key|totp_secret|two_fa_secret|backup_codes|recovery_key_hashes|client_secret|secret)"\s*:\s*"[^"]/.test(text)) found.push('a field that names a secret, with a value')
    expect(found, 'secrets in the export (its promise: "Hashed material, tokens and secrets are never in it")').toEqual([])
    return `none of the ${secrets.filter(([, v]) => v).length} secrets this run holds for the person, and no hash, in ${text.length} characters`
  })

  await steps.check('the-export-holds-only-theirs', 'ui:developer', async () => {
    const theirs: Array<[string, string]> = [
      ['the other person\'s address', other.dev.email],
      ['the other person\'s agent', other.agent.did],
      ['the other person\'s webhook', other.hookUrl],
      ['the other person\'s ticket', other.ticketSubject],
      ['the other person\'s key name', other.keyName],
    ]
    const found = theirs.filter(([, v]) => v && text.includes(v)).map(([what]) => what)
    expect(found, 'another person\'s data in this person\'s export').toEqual([])
    return 'nothing of the second person on the same frame'
  })

  steps.assertChecks()
})
