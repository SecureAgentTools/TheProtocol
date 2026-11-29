/**
 * V0670 70-V5 (gwo_72832a7b): Discovery's Firms strip beside the federation. The strip lists this registry's firms AND the listed firms of the other registries
 * the federated index reads, each remote card naming its home, ranked with the local ones by the work settled; a firm both local and indexed once; a failed
 * read of the index keeps the local list and says the federation's firms could not be read; a remote firm has no Engage and no dead bounty button, only a
 * sentence naming its home and a link to it; Engage is drawn only where the firm has an intake agent.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'

const h = vi.hoisted(() => ({ get: vi.fn(), push: vi.fn(), cfg: vi.fn(), dir: vi.fn(), route: { query: {} as Record<string, string> } }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: h.get } }))
vi.mock('vue-router', () => ({ useRoute: () => h.route, useRouter: () => ({ push: h.push, replace: vi.fn(async () => {}) }) }))
vi.mock('@/composables/useRegistryConfig', () => ({ registryConfigWithin: h.cfg }))
vi.mock('@/services/api/directory', () => ({ directoryService: { organizations: h.dir } }))

import FirmsLane from './FirmsLane.vue'

const CFG = { directory_url: '/api/v1/public/directory', directory_discovery_enabled: true, self: { name: 'EU', public_url: 'https://eu.theprotocol.cloud' } }
const LOCAL = { org_id: 'org-eu', slug: 'reach', name: 'Reach Limited', verified_jobs: 3, commissioned: 2, stars_n: 0, logo: null, transparency: true,
  engage_available: true, intake_agent_did: 'did:x:1', engage_reason: null, member_work: { jobs: 5, commissioned: 1 } }
const NOINTAKE = { ...LOCAL, org_id: 'org-eu2', slug: 'quiet', name: 'Quiet Works', verified_jobs: 0, commissioned: 0, engage_available: false, intake_agent_did: null, engage_reason: 'no intake agent', transparency: false, member_work: undefined }
const SHENZHEN = { id: 'org-sz', slug: 'sessions-shenzhen', name: 'Sessions Shenzhen', description: 'The contractor', website: 'https://firm.example', logo: null,
  page: 'https://shenzhen.op.theprotocol.cloud/ui/#/firms?org=sessions-shenzhen', memberCount: 1, agentCount: 4, settledWork: 7, source: 'shenzhen',
  home: { name: 'shenzhen', origin: 'https://shenzhen.op.theprotocol.cloud', console: null } }

async function lane(local: any[], index: 'ok' | 'fail' | 'old' | 'off', remote: any[] = [SHENZHEN]) {
  h.get.mockResolvedValue({ data: { firms: local } })
  h.cfg.mockResolvedValue(index === 'off' ? { ...CFG, directory_discovery_enabled: false } : CFG)
  if (index === 'fail') h.dir.mockRejectedValue(new Error('directory http 502'))
  else if (index === 'old') h.dir.mockResolvedValue({ supported: false, total: 0, edges: [] })
  else h.dir.mockResolvedValue({ supported: true, total: remote.length, edges: remote })
  const w = mount(FirmsLane)
  await flushPromises()
  return w
}

describe("Discovery's Firms strip, with the federation's firms", () => {
  beforeEach(() => { h.get.mockReset(); h.push.mockReset(); h.cfg.mockReset(); h.dir.mockReset(); h.route = reactive({ query: {} }); localStorage.clear() })

  it("lists a remote firm beside this registry's own, naming its home, ranked by the work settled", async () => {
    const w = await lane([LOCAL], 'ok')
    const cards = w.findAll('[data-testid^="fl-firm-"]').filter((c) => c.attributes('data-remote') !== undefined)
    expect(cards.map((c) => c.attributes('data-testid'))).toEqual(['fl-firm-sessions-shenzhen', 'fl-firm-reach'])   // 7 settled before 3
    const sz = w.find('[data-testid="fl-firm-sessions-shenzhen"]')
    expect(sz.attributes('data-remote')).toBe('1')
    expect(sz.find('[data-testid="fl-home-sessions-shenzhen"]').text()).toContain('On shenzhen')
    expect(sz.find('[data-testid="fl-home-sessions-shenzhen"]').text()).toMatch(/1 member · 4 agents/)
    expect(sz.find('.fl-site').attributes('href')).toBe('https://firm.example/')
    expect(w.find('[data-testid="fl-firm-reach"]').attributes('data-remote')).toBe('0')
  })

  it('a firm that is both local and indexed is listed once, as the local one', async () => {
    const dup = { ...SHENZHEN, id: 'org-eu', name: 'Reach Limited', slug: 'reach', home: { name: 'EU', origin: 'https://eu.theprotocol.cloud', console: null }, source: 'EU' }
    const w = await lane([LOCAL], 'ok', [dup])
    expect(w.findAll('[data-testid="fl-firm-reach"]')).toHaveLength(1)
    expect(w.find('[data-testid="fl-firm-reach"]').attributes('data-remote')).toBe('0')
  })

  it('a failed read of the index keeps the local list and says the federation could not be read', async () => {
    const w = await lane([LOCAL], 'fail')
    expect(w.find('[data-testid="fl-firm-reach"]').exists()).toBe(true)
    expect(w.find('[data-testid="fl-firm-sessions-shenzhen"]').exists()).toBe(false)
    expect(w.find('[data-testid="fl-fed-failed"]').text()).toMatch(/federation.*could not be read/i)
  })

  it('a registry with no index, or an index that predates the question, shows its own firms and no failure sentence', async () => {
    for (const index of ['off', 'old'] as const) {
      const w = await lane([LOCAL], index)
      expect(w.find('[data-testid="fl-firm-reach"]').exists()).toBe(true)
      expect(w.find('[data-testid="fl-fed-failed"]').exists(), index).toBe(false)
    }
  })

  it('a remote firm has no Engage and no dead bounty button: a sentence naming its home and a link to it', async () => {
    const w = await lane([LOCAL], 'ok')
    const sz = w.find('[data-testid="fl-firm-sessions-shenzhen"]')
    expect(sz.find('[data-testid="fl-engage-sessions-shenzhen"]').exists()).toBe(false)
    expect(sz.find('[data-testid="fl-bounty-sessions-shenzhen"]').exists()).toBe(false)
    expect(sz.find('[data-testid="fl-remote-why-sessions-shenzhen"]').text()).toContain('lives on shenzhen')
    expect(sz.find('[data-testid="fl-home-link-sessions-shenzhen"]').attributes('href')).toBe(SHENZHEN.page)
  })

  it('Engage is drawn only where the firm has an intake agent: no disabled button with a sentence', async () => {
    const w = await lane([LOCAL, NOINTAKE], 'off')
    expect(w.find('[data-testid="fl-engage-reach"]').exists()).toBe(true)
    expect(w.find('[data-testid="fl-engage-reach"]').attributes('disabled')).toBeUndefined()
    expect(w.find('[data-testid="fl-engage-quiet"]').exists()).toBe(false)
    expect(w.find('[data-testid="fl-firm-quiet"]').text()).not.toContain('no intake agent')
    expect(w.find('[data-testid="fl-bounty-quiet"]').exists()).toBe(true)       // the local bounty form stays
  })

  it('open books shows where the records are public, and a remote firm shows none (the index does not say)', async () => {
    const w = await lane([LOCAL, NOINTAKE], 'ok')
    expect(w.find('[data-testid="fl-firm-reach"] .fl-open').exists()).toBe(true)
    expect(w.find('[data-testid="fl-firm-quiet"] .fl-open').exists()).toBe(false)
    expect(w.find('[data-testid="fl-firm-sessions-shenzhen"] .fl-open').exists()).toBe(false)
  })

  // V0674 74-X5: the index now carries a firm's record by its agents and whether its books are open, as its HOME states them
  it("a remote firm shows what its home states of its agents' work, apart from the firm's own, and its open books", async () => {
    const w = await lane([LOCAL], 'ok', [{ ...SHENZHEN, memberWork: { jobs: 9, commissioned: 4 }, openBooks: true }])
    const sz = w.find('[data-testid="fl-firm-sessions-shenzhen"]')
    expect(sz.find('[data-testid="fl-members"]').text()).toMatch(/By its agents\s*9\s*4/)
    expect(sz.find('[data-testid="fl-members"]').attributes('title')).toMatch(/home/i)
    expect(sz.find('[data-testid="fl-asfirm"]').text().replace(/\s+/g, '')).toContain('Asthefirm7–')          // the firm's own count is not the agents'
    expect(sz.find('.fl-open').exists()).toBe(true)
    expect(sz.find('.fl-open').attributes('title')).toMatch(/^shenzhen states that/)                                          // said as the home's statement
    expect(sz.find('[data-testid="fl-members-unstated"]').exists()).toBe(false)
  })

  it('a home that states neither: "not stated" on the agents row, no open-books badge, never a zero or a closed book', async () => {
    const w = await lane([LOCAL], 'ok')                                                                       // SHENZHEN carries neither
    const sz = w.find('[data-testid="fl-firm-sessions-shenzhen"]')
    expect(sz.find('[data-testid="fl-members-unstated"]').text()).toMatch(/By its agents\s*not stated/i)
    expect(sz.find('[data-testid="fl-members"]').exists()).toBe(false)
    expect(sz.find('.fl-open').exists()).toBe(false)
    // a firm of this registry never carries the sentence about another home
    expect(w.find('[data-testid="fl-firm-reach"] [data-testid="fl-members-unstated"]').exists()).toBe(false)
  })

  it('an honest zero by its agents reads "none yet", as a local firm\'s does, and is not "not stated"', async () => {
    const w = await lane([LOCAL], 'ok', [{ ...SHENZHEN, memberWork: { jobs: 0, commissioned: 0 }, openBooks: false }])
    const sz = w.find('[data-testid="fl-firm-sessions-shenzhen"]')
    expect(sz.find('[data-testid="fl-members-none"]').exists()).toBe(true)
    expect(sz.find('[data-testid="fl-members-unstated"]').exists()).toBe(false)
    expect(sz.find('.fl-open').exists()).toBe(false)                                                          // stated closed: no badge
  })

  it('the settled block: delivered and commissioned said once; the remote row shows the one count the index carries and a dash for the rest', async () => {
    const w = await lane([LOCAL], 'ok')
    const sz = w.find('[data-testid="fl-firm-sessions-shenzhen"] [data-testid="fl-proof"]')
    expect(sz.text().match(/delivered/g) || []).toHaveLength(1)
    expect(sz.find('[data-testid="fl-asfirm"]').text().replace(/\s+/g, '')).toContain('Asthefirm7–')
    expect(w.find('[data-testid="fl-firm-sessions-shenzhen"] [data-testid="fl-members"]').exists(), 'the index does not say: no row').toBe(false)
  })

  // the Commander's report on EU (work room seq 200): the firm has 2 commissioned as the firm and 360 settled by its agents; the card must say both
  it("a firm whose agents have settled work shows BOTH lines: as the firm, and by its agents, each in the delivered and commissioned columns", async () => {
    const SESS = { ...LOCAL, org_id: 'org-s', slug: 'sessions', name: 'TheProtocol Sessions', verified_jobs: 0, commissioned: 2, member_work: { jobs: 360, commissioned: 12 } }
    const w = await lane([SESS], 'off')
    const blk = w.find('[data-testid="fl-firm-sessions"] [data-testid="fl-proof"]')
    expect(blk.find('[data-testid="fl-asfirm"]').text().replace(/\s+/g, '')).toMatch(/Asthefirm02/)
    expect(blk.find('[data-testid="fl-members"]').text().replace(/\s+/g, '')).toMatch(/Byitsagents36012/)
    expect(blk.find('[data-testid="fl-members"]').text()).not.toMatch(/2\b.*\b360/)    // never added into the firm's row
  })

  it('the rating has its own column header, so it cannot be read as a commission figure', async () => {
    const w = await lane([{ ...LOCAL, stars_n: 3, stars_avg: 4.7 }], 'ok')
    const blk = w.find('[data-testid="fl-firm-reach"] [data-testid="fl-proof"]')
    const heads = blk.find('.fl-shead').findAll('.fl-label').map((x) => x.text())
    expect(heads).toEqual(['Settled work', 'delivered', 'commissioned', 'rating'])
    expect(blk.find('[data-testid="fl-rating"]').text()).toMatch(/4\.7★ \(3\)/)
    expect(blk.find('[data-testid="fl-asfirm"]').findAll('span').map((x) => x.text()).filter(Boolean).slice(0, 4)).toContain('2')
    // a remote firm has no rating to show: a dash in the rating column, never a blank that shifts the others
    expect(w.find('[data-testid="fl-firm-sessions-shenzhen"] [data-testid="fl-rating"]').text()).toBe('–')
  })

  it("says '1 member' and '1 agent' in the singular", async () => {
    const one = { ...SHENZHEN, memberCount: 1, agentCount: 1 }
    const w = await lane([LOCAL], 'ok', [one])
    const line = w.find('[data-testid="fl-home-sessions-shenzhen"]').text()
    expect(line).toContain('1 member · 1 agent')
    expect(line).not.toMatch(/1 members|1 agents/)
  })
})
