/**
 * V0670 70-V5 (point 5; the Commander's screenshot of the Shenzhen firm, work room seq 145): the Work records list names the firms of OTHER registries instead of
 * saying nothing about them. A remote firm's records are read from its home, so the list says plainly that it lives on its home registry, with the link to it;
 * where the index could not be read it says that (unknown is not none); a registry with no index says nothing about the federation.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'

const h = vi.hoisted(() => ({ get: vi.fn(), fed: vi.fn(), route: { query: {} as Record<string, any> } }))
vi.mock('@/services/api/client', () => ({ default: { get: h.get }, apiClient: { get: h.get } }))
vi.mock('vue-router', () => ({ useRoute: () => h.route }))
vi.mock('@/services/federatedFirms', () => ({ loadFederatedFirms: h.fed }))

import PublicFirms from './PublicFirms.vue'
import { firmFromDirectory } from '@/services/firmCard'

const SZ = firmFromDirectory({ id: 'org-sz', slug: 'sessions-shenzhen', name: 'Sessions Shenzhen', description: null, website: null, logo: null,
  page: 'https://shenzhen.op.theprotocol.cloud/ui/#/firms?org=sessions-shenzhen', memberCount: 1, agentCount: 4, settledWork: 0, source: 'shenzhen',
  home: { name: 'shenzhen', origin: 'https://shenzhen.op.theprotocol.cloud', console: null } } as any)
const NOPAGE = { ...firmFromDirectory({ id: 'o2', slug: 'x', name: 'No Page', description: null, website: null, logo: null, page: null, memberCount: 0, agentCount: 0,
  settledWork: 0, source: 'lisbon', home: { name: 'lisbon', origin: 'https://lisbon.op.theprotocol.cloud', console: null } } as any) }

const Stub = { name: 'OrgDirectory', props: ['highlight'], template: '<section data-testid="org-directory-stub"></section>' }

async function page(fed: any, local: any[] = []) {
  h.get.mockImplementation(async (url: string) => {
    if (url === '/organizations/public/transparent') return { data: { organizations: local } }
    throw new Error(`unexpected read ${url}`)
  })
  h.fed.mockResolvedValue(fed)
  const w = mount(PublicFirms, { global: { stubs: { OrgDirectory: Stub, ViewAmbient: true } } })
  await flushPromises()
  return w
}

describe('Work records, beside the federation', () => {
  beforeEach(() => { h.get.mockReset(); h.fed.mockReset(); h.route = reactive({ query: {} }) })

  it("names a remote firm and says its records live on its home registry, with the link", async () => {
    const w = await page({ state: 'ready', firms: [SZ], mine: { name: 'EU', origin: 'https://eu.theprotocol.cloud' } })
    const box = w.find('[data-testid="pf-remote-books"]')
    expect(box.exists()).toBe(true)
    expect(box.text()).toContain('Sessions Shenzhen')
    expect(box.text()).toMatch(/lives on shenzhen/i)
    expect(w.find('[data-testid="pf-remote-link-sessions-shenzhen"]').attributes('href')).toBe(SZ.pageUrl)
    expect(w.find('[data-testid="pf-remote-link-sessions-shenzhen"]').attributes('rel')).toContain('noopener')
  })

  // V0674 74-X5: this page is the open books; a firm of another registry says whether ITS HOME states its books are open
  it("says a remote firm's books are open where its home states it, and says nothing where it states the opposite or does not state it", async () => {
    const OPEN = { ...SZ, openBooks: true }
    const CLOSED = { ...NOPAGE, key: 'r:closed', openBooks: false }
    const UNSTATED = { ...NOPAGE, key: 'r:unstated', id: 'o3', slug: 'u', name: 'Unstated Works', openBooks: null }
    const w = await page({ state: 'ready', firms: [OPEN, CLOSED, UNSTATED], mine: null })
    const rows = w.findAll('.pfw-remote-row')
    const row = (name: string) => rows.find((r) => r.text().includes(name))!
    expect(row('Sessions Shenzhen').find('[data-testid="pf-remote-open-sessions-shenzhen"]').text()).toMatch(/books are open/i)
    expect(row('Sessions Shenzhen').find('[data-testid="pf-remote-open-sessions-shenzhen"]').text()).toMatch(/shenzhen/i)   // named as its home's word
    expect(row('No Page').find('[data-testid^="pf-remote-open-"]').exists()).toBe(false)
    expect(row('Unstated Works').find('[data-testid^="pf-remote-open-"]').exists()).toBe(false)
  })

  it('a remote firm with no page address still says where it lives, with no link', async () => {
    const w = await page({ state: 'ready', firms: [NOPAGE], mine: null })
    expect(w.find('[data-testid="pf-remote-books"]').text()).toMatch(/lives on lisbon/i)
    expect(w.find('[data-testid="pf-remote-link-x"]').exists()).toBe(false)
  })

  it('a failed read of the index says so, and a registry with no index says nothing about the federation', async () => {
    const failed = await page({ state: 'failed', firms: [], mine: null })
    expect(failed.find('[data-testid="pf-remote-failed"]').text()).toMatch(/federation.*could not be read/i)
    for (const state of ['off', 'unsupported']) {
      const w = await page({ state, firms: [], mine: null })
      expect(w.find('[data-testid="pf-remote-books"]').exists(), state).toBe(false)
      expect(w.find('[data-testid="pf-remote-failed"]').exists(), state).toBe(false)
    }
  })

  it('a firm of this registry that the index also lists is not shown here as a remote one', async () => {
    const dup = { ...SZ, homeOrigin: 'https://eu.theprotocol.cloud', homeName: 'EU' }
    const w = await page({ state: 'ready', firms: [dup, SZ], mine: { name: 'EU', origin: 'https://eu.theprotocol.cloud' } })
    expect(w.findAll('[data-testid^="pf-remote-link-"]')).toHaveLength(1)
  })
})
