/**
 * V0677 77-R6: the proven-work panel in its two lists (77-R2's split): the work for others, and beside it the in-house and not-stated
 * work, never hidden; an agent whose work is all in-house reads its work, never "no verified guild work". RED before: no lists, and the
 * all-in-house agent read as empty (and auto-hid on the agent's page).
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { ref } from 'vue'

const h = vi.hoisted(() => ({ fetchTrackRecord: vi.fn(), fetchReceipt: vi.fn() }))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }))
vi.mock('@/composables/useEngageDoors', () => ({ useEngageDoors: () => ({ doors: ref([]), draft: ref(null) }) }))
vi.mock('@/services/api/contractsV2', () => ({ contractsV2Api: {} }))
vi.mock('@/services/api/trackRecord', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/api/trackRecord')>()),
  fetchTrackRecord: h.fetchTrackRecord,
  fetchReceipt: h.fetchReceipt,
}))

import TrackRecordPanel from './TrackRecordPanel.vue'
import { RECORD_ROW } from '@/services/guild/otherNetwork.fixture'

const part = (jobs: number, volume: any[] = []) => ({ jobs, local_jobs: jobs, traveled_jobs: 0, volume })
const summary = (jobs: number, split?: any) => ({ avg_stars: null, cross_registry_jobs: 0, disputes: { total: 0 }, jobs_verified: jobs,
  on_time: { met: 0, of: 0 }, repeat_poster_jobs: 0, volume: [], ...(split ? { split } : {}) })

async function panel(s: any, props: Record<string, unknown> = {}) {
  h.fetchTrackRecord.mockResolvedValue({ summary: s, attested_by: { registry: 'eu' }, liveness: null, recent: [] })
  const w = mount(TrackRecordPanel, { props: { did: 'did:theprotocol:a1', ...props } })
  await flushPromises()
  return w
}

describe('the proven-work panel\'s two lists', () => {
  beforeEach(() => { h.fetchTrackRecord.mockReset() })

  it('work for others and, beside it, in-house and not stated', async () => {
    const w = await panel(summary(4, { rule: 'related_party/1', for_others: part(4), in_house: part(2, [{ currency: 'ECU', total: '30', jobs: 2 }]),
      not_stated: part(1) }))
    try {
      expect(w.get('[data-testid="work-split-for-others"]').text()).toContain('4 jobs')
      expect(w.get('[data-testid="work-split-in-house-n"]').text()).toContain('2 in-house')
      expect(w.get('[data-testid="work-split-in-house-n"]').text()).toContain('30 ECU')
      expect(w.get('[data-testid="work-split-not-stated-n"]').text()).toContain('1 not stated')
    } finally { w.unmount() }
  })

  it('all in-house: its work reads, never "no verified guild work", and the agent\'s page does not hide it', async () => {
    const all = summary(0, { rule: 'r', for_others: part(0), in_house: part(3), not_stated: part(0) })
    const w = await panel(all, { autoHide: true })
    try {
      expect(w.find('.trp-empty').exists()).toBe(false)
      expect(w.get('[data-testid="work-split-in-house-n"]').text()).toContain('3 in-house')
    } finally { w.unmount() }
  })

  it('no split (off, or a registry before R2): the panel as it was, no lists', async () => {
    const w = await panel(summary(2))
    try { expect(w.find('[data-testid="work-split-lists"]').exists()).toBe(false) } finally { w.unmount() }
    const none = await panel(summary(0))
    try { expect(none.find('.trp-empty').exists()).toBe(true) } finally { none.unmount() }
  })
})

describe('work done on another registry (V0687 87-TG)', () => {
  it('names the network of a host on another one, and a host of this network as before', async () => {
    h.fetchTrackRecord.mockResolvedValue({ summary: summary(2), attested_by: { registry: 'eu' }, liveness: null,
      recent: [RECORD_ROW, { ...RECORD_ROW, order_id: 'gwo_sister', host_registry: 'https://asia.example.org', host_root: null }] })
    const w = mount(TrackRecordPanel, { props: { did: 'did:theprotocol:a1' } })
    await flushPromises()
    try {
      const hosts = w.findAll('.trp-row-host').map((x) => x.text())
      expect(hosts[0]).toMatch(/, on another network \(partner\.example\.net\)$/)
      expect(hosts[1]).not.toContain('network')
    } finally { w.unmount() }
  })
})
