// V0689 89-CP: the disputes first, the figures that filter them, what comes next, and a file as evidence with the cap of ten a side.
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

const h = vi.hoisted(() => ({ readAll: vi.fn(), send: vi.fn(), one: vi.fn(), queue: vi.fn() }))
vi.mock('@/services/api/disputes', async (orig) => ({
  ...(await orig<Record<string, unknown>>()),
  disputesApi: { readAll: h.readAll, submitEvidenceFile: h.send, getDispute: h.one, rulerQueue: h.queue },
}))
vi.mock('@/composables/useCurrency', async () => {
  const { ref } = await import('vue')
  return { useCurrency: () => ({ localCurrency: ref('ECU') }) }
})
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ activeAgent: { did: 'did:theprotocol:a' }, isAuthenticated: true,
  user: { id: 1 }, availableAgents: [] }) }))

import Disputes from './Disputes.vue'
import source from './Disputes.vue?raw'

const stubs = { Icon: true, DisputeTimeline: true, DisputeAnalytics: true, FileDisputeModal: true, ReadFailedNotice: true, teleport: true, RouterLink: true }
const piece = (i: number, by: string, extra: Record<string, unknown> = {}) => ({ id: String(i), submitted_by: by, type: 'text', content: `piece ${i}`, submitted_at: '2026-12-26T10:00:00Z', ...extra })
const row = (id: string, status: string, evidence: unknown[] = []) => ({ id, status, reason: 'quality', description: `dispute ${id}`, created_at: '2026-12-26T09:00:00Z',
  claimant_did: 'did:theprotocol:a', respondent_did: 'did:theprotocol:b', evidence })
const stats = { total_disputes: 3, open_disputes: 2, resolved_disputes: 1, resolution_rate: 33, average_resolution_time: 1, capped: false }

async function page(rows: unknown[]) {
  h.readAll.mockResolvedValue({ rows, stats })
  const w = mount(Disputes, { global: { stubs } })
  await flushPromises()
  return w
}
const tid = (w: ReturnType<typeof mount>, id: string) => w.find(`[data-testid="${id}"]`)

beforeEach(() => { setActivePinia(createPinia()); for (const f of Object.values(h)) f.mockReset() })

describe('the disputes page', () => {
  it('counts what waits for you and shows only that on a press', async () => {
    const w = await page([row('1', 'open'), row('2', 'open', [piece(1, 'did:theprotocol:a')]), row('3', 'resolved')])
    expect(tid(w, 'dsp-figure-waiting').text()).toContain('1')
    expect(tid(w, 'dsp-figure-open').text()).toContain('2')
    expect(tid(w, 'dsp-figure-decided').text()).toContain('1')
    await tid(w, 'dsp-figure-waiting').trigger('click')
    expect(w.findAll('.drc-card').map(c => c.text().includes('dispute 1'))).toEqual([true])
    await tid(w, 'dsp-figure-waiting').trigger('click')
    expect(w.findAll('.drc-card')).toHaveLength(3)
  })

  it('does not call a search or a figure that finds nothing "none filed", and offers no first dispute there', async () => {
    const w = await page([row('1', 'open')])
    await w.find('.drc-search').setValue('no such words')
    await flushPromises()
    expect(w.find('.drc-empty__title').text()).toBe('No disputes match this filter')
    expect(w.find('.drc-empty__cta').exists()).toBe(false)
    await w.find('.drc-search').setValue('')
    await tid(w, 'dsp-figure-decided').trigger('click')
    expect(w.find('.drc-empty__title').text()).toBe('No disputes match this filter')
    const none = await page([])
    expect(none.find('.drc-empty__title').text()).toBe('No disputes yet')
    expect(none.find('.drc-empty__cta').exists()).toBe(true)
  })

  it('says what comes next, and shows a file with its name and size', async () => {
    const w = await page([row('1', 'open', [piece(1, 'did:theprotocol:b', { type: 'file', content: '', file: { name: 'log.txt', bytes: 2048, available: true } })])])
    await w.find('.drc-card').trigger('click')
    expect(tid(w, 'dsp-next').text()).toContain('your side has said nothing yet')
    await w.find('[data-tab="evidence"]').trigger('click')
    expect(tid(w, 'dsp-ev-file').text()).toContain('log.txt')
    expect(tid(w, 'dsp-ev-file').text()).toContain('2.0 KB')
    expect(tid(w, 'dsp-ev-download').exists()).toBe(true)
  })

  it('tells the tenth piece before it is written, and sends a chosen file', async () => {
    const nine = Array.from({ length: 9 }, (_, i) => piece(i, 'did:theprotocol:a'))
    const w = await page([row('1', 'open', nine)])
    await w.find('.drc-card').trigger('click')
    await tid(w, 'dsp-next-add').trigger('click')
    expect(tid(w, 'dsp-ev-tenth').exists()).toBe(true)
    h.send.mockResolvedValue(piece(10, 'did:theprotocol:a'))
    h.one.mockResolvedValue(row('1', 'open', [...nine, piece(10, 'did:theprotocol:a')]))
    const input = tid(w, 'dsp-ev-pick')
    Object.defineProperty(input.element, 'files', { value: [new File(['hello'], 'log.txt', { type: 'text/plain' })], configurable: true })
    await input.trigger('change')
    await tid(w, 'dsp-ev-send').trigger('click')
    await flushPromises()
    expect(h.send).toHaveBeenCalledWith('1', expect.any(File), '', undefined)
    // ten written: the page offers no eleventh
    expect(tid(w, 'dsp-next-add').exists()).toBe(false)
  })

  it('refuses a file a room would refuse', async () => {
    const w = await page([row('1', 'open')])
    await w.find('.drc-card').trigger('click')
    await tid(w, 'dsp-next-add').trigger('click')
    const input = tid(w, 'dsp-ev-pick')
    Object.defineProperty(input.element, 'files', { value: [new File(['<svg/>'], 'x.svg', { type: 'image/svg+xml' })], configurable: true })
    await input.trigger('change')
    expect(tid(w, 'dsp-ev-refusal').text()).toContain('Only a picture')
    expect((tid(w, 'dsp-ev-send').element as HTMLButtonElement).disabled).toBe(true)
  })
})

describe('the head of the disputes page at phone width', () => {
  // beside the long title the switch between the cases and the figures went past the edge of the screen
  it('lets the title and the switch take a line each', () => {
    const rule = (selector: string) => source.slice(source.indexOf(`\n${selector} {`), source.indexOf('}', source.indexOf(`\n${selector} {`)))
    expect(rule('.drc-header')).toContain('flex-wrap: wrap;')
    expect(rule('.drc-tabs')).toContain('flex-wrap: wrap;')
  })
})

describe('the head and the empty state, in the look of the contracts tab', () => {
  const locales = import.meta.glob('../i18n/locales/*.json', { eager: true, import: 'default' }) as Record<string, any>

  it('keeps its heading off the top, with the air the contract page has', () => {
    expect(source).toMatch(/\.drc-view \{[^}]*padding: 16px 0 32px;/)
  })

  it('is headed by one word, with no line under it, and says when a dispute opens', async () => {
    const w = await page([])
    expect(w.find('.drc-title').text()).toBe('Disputes')
    expect(w.find('.drc-subtitle').exists()).toBe(false)
    expect(w.find('.drc-empty__sub').text()).toContain('A dispute opens when a part of a contract is rejected')
  })

  it('says it in all nine languages, with no long dash and no slashing in the texts it touched', () => {
    expect(Object.keys(locales)).toHaveLength(9)
    for (const [file, bundle] of Object.entries(locales)) {
      const d = bundle.disputesView
      expect(d.subtitle, file).toBeUndefined()
      const said = [d.title, d.empty.titleEmpty, d.empty.subEmpty, d.rulingModal.title, d.rulingModal.resolutionDismissed]
      for (const text of said) expect(text, file).toBeTruthy()
      expect(said.join(' '), file).not.toMatch(/[\u2013\u2014]|EigenTrust|[Ss]lashing/)
    }
    const de = locales['../i18n/locales/de.json'].disputesView.empty.subEmpty
    expect(de).toContain(' du ')
    expect(de).not.toContain(' Sie ')
  })

  it('draws outlined buttons and chips in Plex Sans, with no filled cyan', () => {
    const style = source.slice(source.indexOf('<style'))
    expect(style).not.toMatch(/background: *var\(--drc-cyan\); *color/)
    for (const rule of ['.drc-title', '.drc-tab', '.drc-pill', '.drc-btn', '.drc-file-btn', '.drc-status-pill']) {
      const found = style.match(new RegExp(`(?<!,\\n)^\\${rule} *\\{[^{}]*\\}`, 'm'))
      expect(found?.[0], rule).toContain("'IBM Plex Sans'")
      expect(found?.[0], rule).not.toContain('Mono')
      expect(found?.[0], rule).not.toContain('background: var(--drc-cyan)')
    }
  })
})
