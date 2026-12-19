/**
 * 86-FW, the Firms strip in Agent Discovery: a firm whose agents did all their work in-house (EU's "TheProtocol Sessions": 464 delivered,
 * 426 commissioned) read "By its agents: none yet" with a reason that names two other causes, because the registry's headline counts the work
 * for others only (TRACK_RECORD_SPLIT_MODE=on) and the in-house work rides beside it in member_work.split, which the strip did not read.
 *
 * The four firms of the order, each line as it should read; RED on the base (2a02dd048) where it changes: the in-house firm.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'

const h = vi.hoisted(() => ({ get: vi.fn(), push: vi.fn(), route: { query: {} as Record<string, string> } }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: h.get } }))
vi.mock('vue-router', () => ({ useRoute: () => h.route, useRouter: () => ({ push: h.push, replace: vi.fn(async () => {}) }) }))

import FirmsLane from './FirmsLane.vue'

const grp = (jobs: number, commissioned: number) => ({ jobs, commissioned })
const memberWork = (headline: [number, number], fo: [number, number], ih: [number, number], ns: [number, number]) => ({
  jobs: headline[0], commissioned: headline[1],
  split: { rule: 'related_party/1', for_others: grp(...fo), in_house: grp(...ih), not_stated: grp(...ns) },
})
const firm = (slug: string, name: string, member_work?: unknown) => ({
  org_id: `org-${slug}`, slug, name, verified_jobs: 0, commissioned: 0, stars_n: 0, logo: null, transparency: true,
  engage_available: false, engage_reason: 'no intake agent', ...(member_work === undefined ? {} : { member_work }),
})

const IN_HOUSE = firm('sessions', 'TheProtocol Sessions', memberWork([0, 0], [0, 0], [464, 426], [0, 0]))
const IN_HOUSE_AND_UNSTATED = firm('mixed', 'Mixed Works', memberWork([0, 0], [0, 0], [464, 426], [0, 51]))
const FOR_OTHERS = firm('reach', 'Reach Limited', memberWork([250, 0], [250, 0], [0, 0], [0, 0]))
const FOR_OTHERS_AND_IN_HOUSE = firm('both', 'Both Works', memberWork([7, 2], [7, 2], [464, 426], [0, 0]))
const NONE = firm('quiet', 'Quiet Works', memberWork([0, 0], [0, 0], [0, 0], [0, 0]))
const SPLIT_OFF = firm('plain', 'Plain Works', { jobs: 0, commissioned: 0 })
const WHY = 'A job counts here once an order its agents were awarded, or posted, settles'

async function lane(firms: any[]) {
  h.get.mockResolvedValue({ data: { firms } })
  const w = mount(FirmsLane)
  await flushPromises()
  return w
}
const row = (w: any, slug: string) => w.find(`[data-testid="fl-firm-${slug}"]`)

describe("the Firms strip's line for a firm's agents, with the split", () => {
  beforeEach(() => {
    h.get.mockReset(); h.push.mockReset(); h.route = reactive({ query: {} })
    localStorage.clear()
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1440 })
  })

  it('a firm with in-house work only: the work and its group, not "none yet" and not the reason', async () => {
    const w = await lane([IN_HOUSE])
    const members = row(w, 'sessions').find('[data-testid="fl-members"]')
    expect(members.exists()).toBe(true)
    expect(members.text()).toContain('By its agents')
    expect(row(w, 'sessions').find('[data-testid="fl-members-split"]').text()).toBe('none for others yet; 464 delivered and 426 commissioned in-house')
    expect(row(w, 'sessions').find('[data-testid="fl-members-none"]').exists(), 'it is not none').toBe(false)
    expect(members.text()).not.toContain('none yet')
    expect(members.text(), 'the reason names two causes that are not this one').not.toContain(WHY)
  })

  it('in-house and not-stated work together: each said with its group', async () => {
    const w = await lane([IN_HOUSE_AND_UNSTATED])
    expect(row(w, 'mixed').find('[data-testid="fl-members-split"]').text()).toBe(
      'none for others yet; 464 delivered and 426 commissioned in-house; 0 delivered and 51 commissioned, not stated')
  })

  it('a firm with work for others: the line reads as it did, the two counts', async () => {
    const w = await lane([FOR_OTHERS, FOR_OTHERS_AND_IN_HOUSE])
    for (const [slug, d, c] of [['reach', '250', '0'], ['both', '7', '2']] as const) {
      const members = row(w, slug).find('[data-testid="fl-members"]')
      expect(members.findAll('strong').map((x: any) => x.text()), slug).toEqual([d, c])
      expect(members.find('[data-testid="fl-members-split"]').exists(), slug).toBe(false)
      expect(members.find('[data-testid="fl-members-none"]').exists(), slug).toBe(false)
    }
  })

  it('a firm whose split holds nothing either: "none yet" and the reason, as before', async () => {
    const w = await lane([NONE])
    const none = row(w, 'quiet').find('[data-testid="fl-members-none"]')
    expect(none.text()).toContain('none yet')
    expect(none.text()).toContain(WHY)
    expect(row(w, 'quiet').find('[data-testid="fl-members-split"]').exists()).toBe(false)
  })

  it('a registry with the split off (no split field): "none yet" and the reason, as before', async () => {
    const w = await lane([SPLIT_OFF])
    const none = row(w, 'plain').find('[data-testid="fl-members-none"]')
    expect(none.text()).toContain('none yet')
    expect(none.text()).toContain(WHY)
    expect(row(w, 'plain').find('[data-testid="fl-members-split"]').exists()).toBe(false)
  })

  it('a firm whose registry states nothing of its agents shows no line (unknown is not zero)', async () => {
    const w = await lane([firm('older', 'Older Works')])
    expect(row(w, 'older').find('[data-testid="fl-members"]').exists()).toBe(false)
    expect(row(w, 'older').find('[data-testid="fl-members-split"]').exists()).toBe(false)
  })
})
