/**
 * V0677 77-R6 (order gwo_f00367e0685faa4083faaf22): the Firms page reads a firm's record in its groups (77-R2): the counts it showed are
 * the work for others, and the in-house and not-stated work is said beside them; a firm whose work is all in-house never reads "none
 * yet". With no split (off, or a registry before R2) the page reads as before. RED before: no such line, and the all-in-house firm read
 * "none yet".
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'

const h = vi.hoisted(() => ({ get: vi.fn(), route: { query: {} as Record<string, any> }, record: {} as Record<string, any> }))
vi.mock('@/services/api/client', () => ({ default: { get: h.get }, apiClient: { get: h.get } }))
vi.mock('vue-router', () => ({ useRoute: () => h.route }))

import PublicFirms from './PublicFirms.vue'

const FIRMS = [
  { org_id: 'org-q', name: 'TheProtocol Quantum', slug: 'quantum', description: null, topic: null, logo: '/api/v1/organizations/org-q/logo' },
  { org_id: 'org-s', name: 'TheProtocol Sessions', slug: 'sessions', description: null, topic: null, logo: null },
]
const feed = (org_id: string) => ({ org_id, name: FIRMS.find((f) => f.org_id === org_id)!.name, slug: '', topic: null, records: [], next_before_seq: null })

async function page() {
  h.get.mockImplementation(async (url: string) => {
    if (url === '/organizations/public/transparent') return { data: { organizations: FIRMS } }
    let m = url.match(/^\/organizations\/(org-\w)\/public-feed$/)
    if (m) return { data: feed(m[1]) }
    m = url.match(/^\/organizations\/(org-\w)\/track-record$/)
    if (m) {
      const r = h.record[m[1]]
      if (r instanceof Error) throw r
      return { data: r }
    }
    throw new Error(`unexpected read ${url}`)
  })
  const w = mount(PublicFirms, { global: { stubs: { OrgDirectory: true, ViewAmbient: true } } })
  await flushPromises()
  return w
}

const part = (n: number, key: 'jobs' | 'orders') => ({ [key]: n, per_currency: [] })
const dsplit = (f: number, h: number, ns: number) => ({ rule: 'related_party/1', for_others: part(f, 'jobs'), in_house: part(h, 'jobs'), not_stated: part(ns, 'jobs') })
const csplit = (f: number, h: number, ns: number) => ({ rule: 'related_party/1', for_others: part(f, 'orders'), in_house: part(h, 'orders'), not_stated: part(ns, 'orders') })

describe('a firm\'s record in its groups', () => {
  beforeEach(() => { h.get.mockReset(); h.route = reactive({ query: {} }) })

  it('the work for others above, in-house and not stated beside it', async () => {
    h.record = { 'org-q': { verified_jobs: 4, commissioned: { orders: 1, split: csplit(1, 2, 0) }, split: dsplit(4, 3, 1) }, 'org-s': { verified_jobs: 0 } }
    const w = await page()
    try {
      expect(w.find('[data-testid="pf-firm-record"]').text()).toContain('As the firm: 4 jobs delivered, 1 commissioned')
      expect(w.get('[data-testid="pf-own-split"]').text()).toContain('in-house: 3 delivered, 2 commissioned; not stated: 1 delivered, 0 commissioned')
    } finally { w.unmount() }
  })

  it('all in-house: never "none yet"', async () => {
    h.record = { 'org-q': { verified_jobs: 0, commissioned: { orders: 0, split: csplit(0, 0, 0) }, split: dsplit(0, 5, 0) }, 'org-s': { verified_jobs: 0 } }
    const w = await page()
    try {
      expect(w.find('[data-testid="pf-firm-record"]').text()).not.toContain('none yet')
      expect(w.get('[data-testid="pf-own-split"]').text()).toContain('in-house: 5 delivered')
    } finally { w.unmount() }
  })

  it('no split: as before, no line', async () => {
    h.record = { 'org-q': { verified_jobs: 2, commissioned: { orders: 0 } }, 'org-s': { verified_jobs: 0 } }
    const w = await page()
    try { expect(w.find('[data-testid="pf-own-split"]').exists()).toBe(false) } finally { w.unmount() }
  })
})
