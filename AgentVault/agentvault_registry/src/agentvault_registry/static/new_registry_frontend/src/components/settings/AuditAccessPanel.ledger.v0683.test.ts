import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import en from '@/i18n/locales/en.json'
import de from '@/i18n/locales/de.json'
import { ledgerQuestion, questionProblems, questionWords } from '@/services/api/auditGrants'

/**
 * V0683 83-GR: a ledger read takes a question. Its button opens the read's form (nothing is read yet); the form names what is missing or too wide and
 * sends only the read's own keys; any other read is read at once, with no question. The read log shows each read's question beside it, to the audited
 * party too. The translator is the REAL bundle of the language. RED before: the ledger read's button read at once with no question, and the log showed none.
 */
const flat = (o: any, p = ''): Record<string, string> => Object.entries(o).reduce((a, [k, v]) => (typeof v === 'object' && v ? { ...a, ...flat(v, p ? `${p}.${k}` : k) } : { ...a, [p ? `${p}.${k}` : k]: String(v) }), {})
const BUNDLES: Record<string, Record<string, string>> = { en: flat(en), de: flat(de) }
const h = vi.hoisted(() => ({ loc: 'en', list: vi.fn(), get: vi.fn(), read: vi.fn(), detail: vi.fn() }))
vi.mock('@/composables/useI18n', () => {
  const fill = (s: string, p: Record<string, unknown> = {}) => s.replace(/\{(\w+)\}/g, (_m, k) => String(p[k] ?? `{${k}}`))
  return { useI18n: () => ({ t: (k: string, fb: string) => BUNDLES[h.loc][k] ?? fb, tp: (k: string, fb: string, p: Record<string, unknown>) => fill(BUNDLES[h.loc][k] ?? fb, p) }) }
})
vi.mock('@/services/api/auditGrants', async (orig) => ({ ...(await orig<any>()), auditGrantsApi: { list: h.list, detail: h.detail, issue: vi.fn(), revoke: vi.fn(), read: h.read } }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: h.get, post: vi.fn() }, default: { get: h.get, post: vi.fn() } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ user: { developer_id: 9, is_admin: false } }) }))

import AuditAccessPanel from './AuditAccessPanel.vue'

const READS = ['account', 'transactions', 'openings', 'ledger_search', 'ledger_trace', 'ledger_findings'].map((name) => ({ name, reads: name }))
const grant = (id: string, extra: Record<string, unknown> = {}) => ({
  id, scope_kind: 'developer', scope_ref: '1', grantee_developer_id: 9, purpose: 'the annual audit', reference: null, granted_by_developer_id: 1,
  granted_by_name: 'Ada', scope_name: 'Ada', created_at: '2026-12-01T10:00:00Z', expires_at: '2026-12-20T10:00:00Z', revoked_at: null, revoke_reason: null,
  read_count: 0, last_read_at: null, state: 'live', reads_available: READS, reads_version: 2, ...extra,
})

async function open(loc: string, about: any[], held: any[]) {
  h.loc = loc
  h.list.mockReset().mockResolvedValue({ about_me: about, held })
  const w = mount(AuditAccessPanel, { global: { stubs: { Icon: true, JsonViewer: true } } })
  await flushPromises()
  return w
}
beforeEach(() => {
  h.get.mockReset().mockResolvedValue({ data: [] })
  h.read.mockReset().mockResolvedValue({ grant_id: 'g1', read: 'x', served_at: '2026-12-08T03:00:00Z', data: { events: [] } })
  h.detail.mockReset()
})

describe('a ledger read held', () => {
  it('opens its form first and reads nothing until the question is asked', async () => {
    const w = await open('en', [], [grant('g1')])
    expect(w.find('[data-testid="aap-ask-form"]').exists()).toBe(false)
    await w.find('[data-testid="aap-read-ledger_search"]').trigger('click')
    expect(h.read).not.toHaveBeenCalled()
    expect(w.find('[data-testid="aap-ask-form"]').text()).toContain('The question')
    const start = '2026-12-01T10:00', end = '2026-12-02T10:00'
    await w.find('[data-testid="aap-q-start"]').setValue(start)
    await w.find('[data-testid="aap-q-end"]').setValue(end)
    await w.find('[data-testid="aap-q-types"]').setValue('TokensTransferred')
    await w.find('[data-testid="aap-q-limit"]').setValue('20')
    await w.find('[data-testid="aap-ask-form"]').trigger('submit')
    await flushPromises()
    expect(h.read).toHaveBeenCalledWith('g1', 'ledger_search', {
      start: new Date(start).toISOString(), end: new Date(end).toISOString(), event_type: 'TokensTransferred', limit: '20', order: 'desc' })
  })

  it('names what is too wide and sends nothing', async () => {
    const w = await open('en', [], [grant('g1')])
    await w.find('[data-testid="aap-read-ledger_search"]').trigger('click')
    await w.find('[data-testid="aap-q-start"]').setValue('2026-10-01T10:00')
    await w.find('[data-testid="aap-q-end"]').setValue('2026-12-01T10:00')
    await w.find('[data-testid="aap-q-limit"]').setValue('500')
    await w.find('[data-testid="aap-ask-form"]').trigger('submit')
    await flushPromises()
    expect(h.read).not.toHaveBeenCalled()
    const p = w.find('[data-testid="aap-q-problems"]').text()
    expect(p).toContain('a window of at most 31 days')
    expect(p).toContain('1 to 200 a page')
  })

  it('asks a trace for its transaction and sends only that', async () => {
    const w = await open('en', [], [grant('g1')])
    await w.find('[data-testid="aap-read-ledger_trace"]').trigger('click')
    expect(w.find('[data-testid="aap-q-start"]').exists()).toBe(false)
    await w.find('[data-testid="aap-ask-form"]').trigger('submit')
    await flushPromises()
    expect(h.read).not.toHaveBeenCalled()
    expect(w.find('[data-testid="aap-q-problems"]').text()).toContain('a transaction id')
    await w.find('[data-testid="aap-q-tx"]').setValue(' tx-1 ')
    await w.find('[data-testid="aap-ask-form"]').trigger('submit')
    await flushPromises()
    expect(h.read).toHaveBeenCalledWith('g1', 'ledger_trace', { transaction_id: 'tx-1' })
  })

  it('reads a read that takes no question at once, with none', async () => {
    const w = await open('en', [], [grant('g1')])
    await w.find('[data-testid="aap-read-account"]').trigger('click')
    await flushPromises()
    expect(h.read).toHaveBeenCalledWith('g1', 'account')
    expect(w.find('[data-testid="aap-ask-form"]').exists()).toBe(false)
  })

  it('carries the form in German', async () => {
    const w = await open('de', [], [grant('g1')])
    await w.find('[data-testid="aap-read-ledger_findings"]').trigger('click')
    const f = w.find('[data-testid="aap-ask-form"]').text()
    expect(f).toContain('Die Frage')
    expect(f).toContain('Lesen')
    expect(w.find('[data-testid="aap-q-tx"]').exists()).toBe(false)
  })
})

describe('the read log', () => {
  it('shows each read\'s question beside it to the audited party', async () => {
    h.detail.mockResolvedValue({ ...grant('g2'), reads: [
      { read_name: 'ledger_search', endpoint: '/x', rows_returned: 3, reader_developer_id: 9, read_at: '2026-12-08T03:00:00Z',
        question: { start: '2026-12-01T00:00:00+00:00', end: '2026-12-02T00:00:00+00:00', event_type: ['TokensTransferred'], limit: 20 } },
      { read_name: 'account', endpoint: '/y', rows_returned: 1, reader_developer_id: 9, read_at: '2026-12-08T03:01:00Z', question: null }] })
    const w = await open('en', [grant('g2')], [])
    await w.find('[data-testid="audit-access-about"] .aap-btn--quiet').trigger('click')
    await flushPromises()
    const items = w.findAll('[data-testid="audit-access-reads"] li')
    expect(items[0].find('[data-testid="aap-read-question"]').text()).toContain('asked: start 2026-12-01T00:00:00+00:00 · end 2026-12-02T00:00:00+00:00 · event_type TokensTransferred · limit 20')
    expect(items[1].find('[data-testid="aap-read-question"]').exists()).toBe(false)
  })
})

describe('the question helpers', () => {
  const now = new Date('2026-12-08T00:00:00Z')
  it('keep the read\'s own keys and leave the empty ones out', () => {
    expect(ledgerQuestion('ledger_findings', { start: '2026-12-01T00:00:00Z', transaction_id: 'tx', party: 'did:x' })).toEqual({ start: '2026-12-01T00:00:00.000Z' })
    expect(ledgerQuestion('ledger_search', { event_type: '  ', limit: 20, order: 'asc' })).toEqual({ limit: '20', order: 'asc' })
    expect(ledgerQuestion('account', { limit: 5 })).toEqual({})
  })
  it('name the window, the page and the trace\'s transaction', () => {
    expect(questionProblems('ledger_search', {}, now)).toEqual([])
    expect(questionProblems('ledger_search', { start: '2026-11-07T00:00:00Z' }, now)).toEqual([])
    expect(questionProblems('ledger_search', { start: '2026-11-06T23:00:00Z' }, now)).toEqual(['window'])
    expect(questionProblems('ledger_findings', { start: '2026-11-30T00:00:00Z' }, now)).toEqual(['window'])
    expect(questionProblems('ledger_findings', { start: '2026-12-02T00:00:00Z', end: '2026-12-01T00:00:00Z' }, now)).toEqual(['window'])
    expect(questionProblems('ledger_search', { limit: 0 }, now)).toEqual(['limit'])
    expect(questionProblems('ledger_search', { limit: '200' }, now)).toEqual([])
    expect(questionProblems('ledger_trace', {}, now)).toEqual(['transaction'])
  })
  it('write a logged question in one line', () => {
    expect(questionWords({ transaction_id: 'tx-1' })).toBe('transaction_id tx-1')
    expect(questionWords(null)).toBe('')
  })
})
