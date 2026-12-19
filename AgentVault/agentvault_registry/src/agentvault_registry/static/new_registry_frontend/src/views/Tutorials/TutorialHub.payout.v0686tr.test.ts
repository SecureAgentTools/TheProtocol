/**
 * V0686 86-TR: the tutorial hub shows a track's payout only where the registry's catalog holds an amount above 0. The catalog is
 * public and lists every row that can be earned, at 0 until a frame's admin sets one, so a row at 0, a row the catalog does not
 * list (switched off) and a track the catalog does not know all show no amount. The real hub and the real cards are mounted.
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { ref } from 'vue'

const h = vi.hoisted(() => ({ catalog: [] as any[] }))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn(async () => {}) }), useRoute: () => ({ query: {}, path: '/tutorials' }) }))
vi.mock('@/router', () => ({
  default: { push: vi.fn(async () => {}), replace: vi.fn(async () => {}), currentRoute: { value: { path: '/tutorials', fullPath: '/tutorials', query: {} } } },
}))
vi.mock('@/services/api/client', () => ({
  apiClient: {
    get: vi.fn(async (url: string) => ({ data: { achievements: url === '/achievements/catalog' ? h.catalog : [] } })),
    post: vi.fn(async () => ({ data: {} })),
  },
}))
vi.mock('@/composables/useI18n', () => ({ useI18n: () => ({ t: (k: string, fb?: unknown) => (typeof fb === 'string' ? fb : k), locale: ref('en') }) }))
vi.mock('@/composables/useRegistryConfig', async (orig) => ({
  ...(await orig<typeof import('@/composables/useRegistryConfig')>()),
  useRegistryConfig: () => ({ localCurrency: ref('ECU'), config: ref({}) }),
}))

import TutorialHub from './TutorialHub.vue'
import TrackCard from './components/shared/TrackCard.vue'
import { allTracks } from './data/trackDefinitions'
import { achievementTypeFor } from './stores/tutorialRunnerStore'

let w: VueWrapper | null = null
async function hub(catalog: Array<{ type: string, payout_avt: number }>) {
  h.catalog = catalog.map((c) => ({ ...c, name: c.type, description: '' }))
  setActivePinia(createPinia())
  w = mount(TutorialHub, { global: { stubs: { Icon: true, ReadFailedNotice: true, RouterLink: true } } })
  for (let i = 0; i < 4; i++) await flushPromises()
  return w
}
const badge = (id: string) => cardFor(id).find('[data-testid="track-payout"]')
const cardFor = (id: string) => w!.findAllComponents(TrackCard).find((c) => (c.props('track') as { id: string }).id === id)!

afterEach(() => { w?.unmount(); w = null })

describe('the hub shows a track\'s payout only above 0', () => {
  const [first, second, third] = allTracks.map((t) => t.id)

  it('a track at 0 shows no amount; a track above 0 shows it', async () => {
    await hub([{ type: achievementTypeFor(first), payout_avt: 0 }, { type: achievementTypeFor(second), payout_avt: 2.5 }])
    expect(cardFor(first).props('payoutAvt')).toBe(0)
    expect(badge(first).exists()).toBe(false)
    expect(cardFor(second).props('payoutAvt')).toBe(2.5)
    expect(badge(second).text()).toMatch(/2\.5 units/)
  })

  it('a track the catalog does not list (a row switched off, or no row) shows no amount', async () => {
    await hub([{ type: achievementTypeFor(second), payout_avt: 4 }])
    expect(cardFor(third).props('payoutAvt')).toBe(0)
    expect(badge(third).exists()).toBe(false)
  })

  it('a small amount is shown as a plain decimal', async () => {
    await hub([{ type: achievementTypeFor(first), payout_avt: 0.0001 }])
    expect(badge(first).text()).toMatch(/0\.0001 units/)
    expect(badge(first).text()).not.toMatch(/e-/)
  })

  it('every default row at 0 shows no amount on any card', async () => {
    await hub(allTracks.map((t) => ({ type: achievementTypeFor(t.id), payout_avt: 0 })))
    for (const t of allTracks) expect(badge(t.id).exists(), t.id).toBe(false)
  })
})
