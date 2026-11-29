import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * V0677 77-S5: the FX desk's line on the seam between two frames (TPSA-SEAM-1.0), mounted. The registry passes on the
 * auditor's signed rows for this frame's pairs (GET /admin/supply-auditor/seam); the integrity card shows one line per pair,
 * says so when the auditor publishes none or names no pair of this frame, and says its read failed (with Try again) when the
 * registry answers 502, never that the frame has no verdict. Mocked at the HTTP layer: the service and the view under test.
 */
const h = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: h.get, post: vi.fn(), put: vi.fn() } }))
vi.mock('@/services/api/fx', async (orig) => ({ ...(await orig<Record<string, unknown>>()), fetchFxConfig: vi.fn().mockResolvedValue(null) }))
vi.mock('@/composables/useFrames', async () => {
  const { ref } = await import('vue')
  return { useFrames: () => ({ localFx: ref(null), localCurrency: ref('ECU'), currencyForTrustDomain: () => 'ECU', knownCurrencyForTrustDomain: () => null }) }
})
vi.mock('@/stores/multiFrameSession', () => ({ useMultiFrameSession: () => ({ adminTokenFor: () => null }) }))
vi.mock('@/composables/useAdminFrames', async () => {
  const { ref } = await import('vue')
  return { useAdminFrames: () => ({ selectableFrames: ref([{ key: 'local', label: 'This frame' }]), resolveOption: (k: string) => ({ key: k, label: 'This frame' }) }) }
})

import AdminFx from './AdminFx.vue'

const opts = { global: { stubs: { Icon: true, JsonViewer: true, Teleport: true, teleport: true, RouterLink: true } } }
const answered = (status: number) => Object.assign(new Error(`Request failed with status code ${status}`), { response: { status } })
const PAIR = 'asia.theprotocol.cloud~eu.theprotocol.cloud'
const ROW = {
  id: 9, pair: PAIR, ts: '2026-11-27T10:00:00.000000Z', digest: 'd', prev_digest: 'p', signature: 's', kid: 'k',
  payload: JSON.stringify({ pair: PAIR, verdict: 'breach', mode: 'shadow', computed_at: '2026-11-27T10:00:00.000000Z', findings: [{}],
                            counts: { matched: 12, in_flight: 1, refunded: 0, late: 0, unequal: 1, orphan: 0, not_measured: 2 } }),
}
const ANSWER = { available: true, auditor: 'https://auditor.theprotocol.cloud', trust_domain: 'eu.theprotocol.cloud', mode: 'shadow', pairs: [ROW] }

const OTHER_PANELS = ['/admin/supply-auditor/cross-frame-audit', '/teg/fx/route/status', '/teg/fx/router-keeper', '/teg/fx/reserve-keeper']

function routes(seam: () => unknown) {
  h.get.mockImplementation(async (url: string) => {
    if (url === '/admin/supply-auditor/seam') {
      const r = seam()
      if (r instanceof Error) throw r
      return { data: r }
    }
    // the desk's other panels answer as a registry without them (404: hidden), so this test reads the seam line alone
    if (OTHER_PANELS.includes(url)) throw answered(404)
    if (url === '/teg/fx/rate') return { data: { available: true, local_currency: 'ECU', peer_currency: 'ACU', rate: 1 } }
    if (url === '/admin/events/search') return { data: { events: [] } }
    if (url === '/teg/fx/dead-letters') return { data: { rows: [] } }
    return { data: {} }
  })
}
const find = (w: ReturnType<typeof mount>, id: string) => w.find(`[data-testid="${id}"]`)

describe('the FX desk\'s seam line', () => {
  beforeEach(() => { h.get.mockReset() })

  it('shows the pair\'s verdict as published, its counts, and links the signed row on the auditor', async () => {
    routes(() => ANSWER)
    const w = mount(AdminFx, opts)
    await flushPromises()
    const line = find(w, 'fx-seam-row')
    expect(line.exists()).toBe(true)
    expect(line.attributes('data-verdict')).toBe('breach')
    expect(line.attributes('href')).toBe(`https://auditor.theprotocol.cloud/api/auditor/seam/${encodeURIComponent(PAIR)}`)
    expect(line.text()).toContain('BREACH')
    expect(line.text()).toContain('asia.theprotocol.cloud')
    expect(line.text()).toContain('12 matched')
    expect(line.text()).toContain('1 unequal or orphan')
    expect(line.text()).toContain('mode shadow')
    expect(find(w, 'fx-seam-unread').exists()).toBe(false)
    w.unmount()
  })

  it('an auditor that publishes none, and one that names no pair of this frame, each say so', async () => {
    routes(() => ({ available: false, reason: 'the auditor publishes no seam verdicts (an auditor before V0677)' }))
    let w = mount(AdminFx, opts)
    await flushPromises()
    expect(find(w, 'fx-seam-none').exists()).toBe(true)
    expect(find(w, 'fx-seam-row').exists()).toBe(false)
    w.unmount()
    routes(() => ({ ...ANSWER, mode: 'off', pairs: [] }))
    w = mount(AdminFx, opts)
    await flushPromises()
    expect(find(w, 'fx-seam-nopair').text()).toContain('auditor mode off')
    w.unmount()
  })

  it('a 502 says the read failed, never no verdict; Try again reads again and the answer replaces the notice', async () => {
    let fail = true
    routes(() => (fail ? answered(502) : ANSWER))
    const w = mount(AdminFx, opts)
    await flushPromises()
    expect(find(w, 'fx-seam-unread').exists()).toBe(true)
    expect(find(w, 'fx-seam-none').exists()).toBe(false)
    expect(find(w, 'fx-seam-nopair').exists()).toBe(false)
    fail = false
    await w.find('[data-testid="fx-seam-unread"] [data-testid="read-failed-retry"]').trigger('click')
    await flushPromises()
    expect(find(w, 'fx-seam-unread').exists()).toBe(false)
    expect(find(w, 'fx-seam-row').exists()).toBe(true)
    w.unmount()
  })
})
