import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import fs from 'node:fs'
import path from 'node:path'
import en from '@/i18n/locales/en.json'
import { partnerHomeOf } from '@/services/api/auditGrants'

/**
 * V0686 86-AG: an audit grant to an auditor whose home belongs to ANOTHER network. The form says so before the grant is given and names the
 * network; the grant's card and its read log say the same afterwards, and a grant this registry has paused says why and that nothing was revoked.
 * A registry of this network, and a grant to one, read exactly as before. The strings are in all nine bundles (the English, German and the seven
 * others), each carrying its placeholders.
 */
const KEYS = ['otherNetworkForm', 'otherNetworkClosed', 'otherNetworkCard', 'grantPaused', 'readUnderTreaty'] as const
const NINE = ['en', 'de', 'es', 'fr', 'ja', 'ko', 'pt', 'ru', 'zh'] as const
const bundle = (l: string) => JSON.parse(fs.readFileSync(path.resolve(__dirname, `../../i18n/locales/${l}.json`), 'utf8')).auditAccess as Record<string, string>

const h = vi.hoisted(() => ({ list: vi.fn(), detail: vi.fn() }))
vi.mock('@/composables/useI18n', () => {
  const fill = (s: string, p: Record<string, unknown> = {}) => s.replace(/\{(\w+)\}/g, (_m, k) => String(p[k] ?? `{${k}}`))
  const flat: Record<string, string> = {}
  for (const [k, v] of Object.entries((en as any).auditAccess)) flat[`auditAccess.${k}`] = v as string
  return { useI18n: () => ({ t: (k: string, fb: string) => flat[k] ?? fb, tp: (k: string, fb: string, p: Record<string, unknown>) => fill(flat[k] ?? fb, p) }) }
})
vi.mock('@/services/api/auditGrants', async (orig) => ({
  ...(await orig<any>()),
  auditGrantsApi: { list: h.list, detail: h.detail, issue: vi.fn(), revoke: vi.fn(), read: vi.fn() },
}))
vi.mock('@/services/api/client', () => ({ apiClient: { get: vi.fn().mockResolvedValue({ data: [] }), post: vi.fn() }, default: { get: vi.fn().mockResolvedValue({ data: [] }), post: vi.fn() } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ user: { developer_id: 1, is_admin: false } }) }))

import AuditAccessPanel from './AuditAccessPanel.vue'

const STAMP = { home_root: 'partner-root.test', host_root: 'host-root.test', treaty: 'ab'.repeat(32), governing_policy: 'host_frame' }
const grant = (id: string, over: Record<string, unknown> = {}) => ({
  id, scope_kind: 'developer', scope_ref: '1', grantee_developer_id: null, grantee_remote_registry: 'asia-registry', grantee_remote_identity: '7',
  purpose: 'the external review', reference: null, granted_by_developer_id: 1, created_at: '2026-12-10T10:00:00Z', expires_at: '2026-12-30T10:00:00Z',
  revoked_at: null, revoke_reason: null, read_count: 1, last_read_at: null, state: 'live', reads_available: [], ...over,
})
const HOMES = [{ name: 'asia-registry', other_network: 'partner-root.test', open: true }, { name: 'closed-registry', other_network: 'other-root.test', open: false }]
const stubs = { Icon: true, JsonViewer: true, ReadFailedNotice: true }

async function open(list: Record<string, unknown>) {
  h.list.mockResolvedValue(list)
  const w = mount(AuditAccessPanel, { global: { stubs } })
  await flushPromises()
  return w
}
const typeRegistry = async (w: any, name: string) => {
  await w.find('[data-testid="audit-access-remote"]').setValue(true)
  await w.find('[data-testid="audit-access-remote-registry"]').setValue(name)
}
beforeEach(() => { h.list.mockReset(); h.detail.mockReset() })

describe('the form, before the grant is given', () => {
  it('names the network when the typed registry is a frame of a partner root', async () => {
    const w = await open({ about_me: [], held: [], partner_homes: HOMES })
    expect(w.find('[data-testid="audit-access-other-network"]').exists()).toBe(false)
    await typeRegistry(w, ' ASIA-registry ')            // trimmed, case ignored
    const s = w.find('[data-testid="audit-access-other-network"]')
    expect(s.exists()).toBe(true)
    expect(s.text()).toContain('asia-registry belongs to another network (partner-root.test)')
    expect(s.text()).toContain('they stop if the treaty is severed')
    expect(s.text()).toContain('nothing is revoked')
    expect(w.find('[data-testid="audit-access-other-network-closed"]').exists()).toBe(false)
  })

  it('says this registry opens no new grant for it when its switch is not on', async () => {
    const w = await open({ about_me: [], held: [], partner_homes: HOMES })
    await typeRegistry(w, 'closed-registry')
    expect(w.find('[data-testid="audit-access-other-network"]').text()).toContain('other-root.test')
    expect(w.find('[data-testid="audit-access-other-network-closed"]').text()).toBe('This registry opens no new grant for an auditor of another network now.')
  })

  it('says nothing for a registry of this network, for an empty name, or when the list names no partner', async () => {
    const w = await open({ about_me: [], held: [], partner_homes: HOMES })
    await typeRegistry(w, 'eu-registry')
    expect(w.find('[data-testid="audit-access-other-network"]').exists()).toBe(false)
    await w.find('[data-testid="audit-access-remote-registry"]').setValue('')
    expect(w.find('[data-testid="audit-access-other-network"]').exists()).toBe(false)
    const old = await open({ about_me: [], held: [] })       // a registry that sends no partner_homes (an older one)
    await typeRegistry(old, 'asia-registry')
    expect(old.find('[data-testid="audit-access-other-network"]').exists()).toBe(false)
  })

  it('says nothing while the auditor is on this registry (the box is not ticked)', async () => {
    const w = await open({ about_me: [], held: [], partner_homes: HOMES })
    await w.find('[data-testid="audit-access-remote"]').setValue(true)
    await w.find('[data-testid="audit-access-remote-registry"]').setValue('asia-registry')
    await w.find('[data-testid="audit-access-remote"]').setValue(false)
    expect(w.find('[data-testid="audit-access-other-network"]').exists()).toBe(false)
  })
})

describe('the grant\'s card and its read log', () => {
  it('the card names the other network; a grant the switch has paused says so and that nothing was revoked', async () => {
    const w = await open({ about_me: [
      grant('g1', { cross_root: STAMP, other_network: 'partner-root.test', paused: false, paused_why: null }),
      grant('g2', { cross_root: STAMP, other_network: 'partner-root.test', paused: true, paused_why: 'switched off' }),
      grant('g3'),
    ], held: [], partner_homes: HOMES })
    const cards = w.findAll('[data-testid="audit-access-about"]')
    expect(cards[0].find('[data-testid="audit-access-grant-network"]').text()).toContain('belongs to another network: partner-root.test.')
    expect(cards[0].find('[data-testid="audit-access-grant-paused"]').exists()).toBe(false)
    const paused = cards[1].find('[data-testid="audit-access-grant-paused"]')
    expect(paused.text()).toContain('Nothing was revoked')
    expect(paused.text()).toContain('reads again when it is switched back on')
    expect(cards[2].find('[data-testid="audit-access-grant-network"]').exists()).toBe(false)    // the old shape: no sentence
  })

  it('the read log says which treaty each read ran under, and only on a read that did', async () => {
    h.detail.mockResolvedValue({ ...grant('g1'), reads: [
      { read_name: 'account', endpoint: '/x', rows_returned: 3, reader_developer_id: null, read_at: '2026-12-11T10:00:00Z', cross_root: STAMP, other_network: 'partner-root.test' },
      { read_name: 'agents', endpoint: '/y', rows_returned: 1, reader_developer_id: null, read_at: '2026-12-10T10:00:00Z' },
    ] })
    const w = await open({ about_me: [grant('g1', { cross_root: STAMP, other_network: 'partner-root.test' })], held: [], partner_homes: HOMES })
    await w.find('.aap-actions .aap-btn--quiet').trigger('click')
    await flushPromises()
    const lines = w.findAll('[data-testid="audit-access-reads"] li')
    expect(lines).toHaveLength(2)
    expect(lines[0].find('[data-testid="aap-read-network"]').text()).toContain('under the treaty with partner-root.test')
    expect(lines[1].find('[data-testid="aap-read-network"]').exists()).toBe(false)
  })
})

describe('partnerHomeOf', () => {
  it('matches a name by trim and case, and answers null for nothing', () => {
    expect(partnerHomeOf('  Asia-Registry ', HOMES)?.other_network).toBe('partner-root.test')
    expect(partnerHomeOf('', HOMES)).toBeNull()
    expect(partnerHomeOf(null, HOMES)).toBeNull()
    expect(partnerHomeOf('asia-registry', undefined)).toBeNull()
    expect(partnerHomeOf('asia', HOMES)).toBeNull()           // a prefix is not the name
    expect(partnerHomeOf('Sandbox Beta', [{ name: 'sandbox-beta', other_network: 'x', open: true }])?.other_network).toBe('x')    // a space for a hyphen
    expect(partnerHomeOf('sandboxbeta', [{ name: 'Sandbox Beta', other_network: 'x', open: true }])?.other_network).toBe('x')     // the compact form
  })
})

describe('the words, in all nine languages', () => {
  it('every bundle carries every key, each with the placeholders the English has and no English left over in the others', () => {
    const E = bundle('en')
    for (const l of NINE) {
      const b = bundle(l)
      for (const k of KEYS) {
        expect(typeof b[k], `${l}.${k}`).toBe('string')
        const want = [...E[k].matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort()
        const got = [...b[k].matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort()
        expect(got, `${l}.${k} placeholders`).toEqual(want)
        if (l !== 'en') expect(b[k], `${l}.${k} is still the English`).not.toBe(E[k])
      }
    }
  })
})
