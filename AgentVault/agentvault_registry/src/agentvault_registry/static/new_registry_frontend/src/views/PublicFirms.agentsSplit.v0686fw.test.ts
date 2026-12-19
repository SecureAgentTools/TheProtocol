/**
 * 86-FW, the Firms page (#/firms): the picked firm's panel said "By its agents: none yet." for a firm whose agents did all their work
 * in-house, because the track record's member_work headline counts the work for others only (TRACK_RECORD_SPLIT_MODE=on) and the in-house
 * work rides beside it in member_work.split. The page now says what the split holds, in the words the strip uses (one function,
 * services/firmCounts.ts agentsNoneText). The four firms of the order; RED on the base (2a02dd048) where the line changes.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'

const h = vi.hoisted(() => ({ get: vi.fn(), route: { query: {} as Record<string, any> }, record: {} as Record<string, any> }))
vi.mock('@/services/api/client', () => ({ default: { get: h.get }, apiClient: { get: h.get } }))
vi.mock('vue-router', () => ({ useRoute: () => h.route }))

import PublicFirms from './PublicFirms.vue'

const FIRMS = [{ org_id: 'org-q', name: 'TheProtocol Sessions', slug: 'sessions', description: null, topic: null, logo: null }]
const feed = { org_id: 'org-q', name: 'TheProtocol Sessions', slug: '', topic: null, records: [], next_before_seq: null }
const grp = (jobs: number, commissioned: number) => ({ jobs, commissioned })
const memberWork = (headline: [number, number], fo: [number, number], ih: [number, number], ns: [number, number]) => ({
  jobs: headline[0], commissioned: headline[1],
  split: { rule: 'related_party/1', for_others: grp(...fo), in_house: grp(...ih), not_stated: grp(...ns) },
})
const WHY = 'A job counts here once an order its agents were awarded, or posted, settles'

async function line(member_work: unknown): Promise<string> {
  h.record = { 'org-q': { verified_jobs: 0, commissioned: { orders: 0 }, ...(member_work === undefined ? {} : { member_work }) } }
  h.get.mockImplementation(async (url: string) => {
    if (url === '/organizations/public/transparent') return { data: { organizations: FIRMS } }
    if (/\/public-feed$/.test(url)) return { data: feed }
    if (/\/track-record$/.test(url)) return { data: h.record['org-q'] }
    throw new Error(`unexpected read ${url}`)
  })
  const w = mount(PublicFirms, { global: { stubs: { OrgDirectory: true, ViewAmbient: true } } })
  await flushPromises()
  try {
    const el = w.find('[data-testid="pf-member-work"]')
    return el.exists() ? el.text() : '(no line)'
  } finally { w.unmount() }
}

describe("the Firms page's line for the picked firm's agents, with the split", () => {
  beforeEach(() => { h.get.mockReset(); h.route = reactive({ query: {} }) })

  it('a firm with in-house work only: the work and its group, not "none yet" and not the reason', async () => {
    const text = await line(memberWork([0, 0], [0, 0], [464, 426], [0, 0]))
    expect(text).toBe('By its agents: none for others yet; 464 delivered and 426 commissioned in-house.')
    expect(text).not.toContain('none yet')
    expect(text).not.toContain(WHY)
  })

  it('in-house and not-stated work together', async () => {
    expect(await line(memberWork([0, 0], [0, 0], [464, 426], [0, 51]))).toBe(
      'By its agents: none for others yet; 464 delivered and 426 commissioned in-house; 0 delivered and 51 commissioned, not stated.')
  })

  it('a firm with work for others: the line reads as it did', async () => {
    expect(await line(memberWork([250, 3], [250, 3], [0, 0], [0, 0]))).toBe('By its agents: 250 jobs delivered, 3 commissioned')
    expect(await line(memberWork([7, 2], [7, 2], [464, 426], [0, 0]))).toBe('By its agents: 7 jobs delivered, 2 commissioned')
  })

  it('a firm whose split holds nothing either: "none yet" and the reason, as before', async () => {
    const text = await line(memberWork([0, 0], [0, 0], [0, 0], [0, 0]))
    expect(text).toContain('By its agents: none yet.')
    expect(text).toContain(WHY)
  })

  it('a registry with the split off (no split field): "none yet" and the reason, as before', async () => {
    const text = await line({ jobs: 0, commissioned: 0 })
    expect(text).toContain('By its agents: none yet.')
    expect(text).toContain(WHY)
  })

  it('a record that states nothing of its agents shows no line (unknown is not zero)', async () => {
    expect(await line(undefined)).toBe('(no line)')
  })
})
