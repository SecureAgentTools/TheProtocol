/**
 * V0685 85-PM2: the Menu's search reads the capability words in the person's language (pocket.menu.words.<id>) beside the English words,
 * so a German speaker finds "Zahlung senden" by "überweisen" and a Japanese speaker finds the biometric lock by "指紋", and the English
 * words still find them. BASE (85-PM tip): the search haystack was the translated label plus the English words only.
 */
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'
import de from '@/i18n/locales/de.json'
import ja from '@/i18n/locales/ja.json'

const h = vi.hoisted(() => ({ bundle: {} as Record<string, unknown>, route: null as any }))
function lookup(key: string): string | undefined {
  let cur: any = h.bundle
  for (const p of key.split('.')) { cur = cur?.[p]; if (cur == null) return undefined }
  return typeof cur === 'string' ? cur : undefined
}
vi.mock('@/composables/useI18n', () => ({
  useI18n: () => ({ t: (k: string, fb?: unknown) => lookup(k) ?? (typeof fb === 'string' ? fb : k), tp: (k: string, fb: string) => lookup(k) ?? fb }),
}))
vi.mock('vue-router', () => ({ useRoute: () => h.route, useRouter: () => ({ push: vi.fn(async () => {}) }) }))
vi.mock('@/services/api/client', () => ({
  default: { get: vi.fn(async () => ({ data: { value: null } })), put: vi.fn(async () => ({ data: {} })), post: vi.fn() },
  apiClient: { get: vi.fn(async () => ({ data: { value: null } })), put: vi.fn(async () => ({ data: {} })), post: vi.fn() },
}))
vi.mock('@/services/auth', () => ({ authService: { isAuthenticated: () => true } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ user: { email: 'mira@example.test' }, logout: vi.fn(async () => {}) }) }))
vi.mock('@/views/Tutorials/guided/tourStore', () => ({ useGuidedTourStore: () => ({ start: vi.fn() }) }))

import PocketMenu from './PocketMenu.vue'

const link = { props: ['to'], template: '<a :href="typeof to === \'string\' ? to : JSON.stringify(to)"><slot /></a>' }
async function search(bundle: unknown, query: string) {
  h.bundle = bundle as Record<string, unknown>
  h.route = reactive({ path: '/pocket/menu', query: {} })
  const w = mount(PocketMenu, { global: { stubs: { Icon: true, RouterLink: link, 'router-link': link } } })
  await flushPromises()
  await w.find('[data-testid="pmn-search"]').setValue(query)
  return w
}

describe('the search takes the words of the language in use', () => {
  it('a German word finds the capability, shown by its German name', async () => {
    const w = await search(de, 'überweisen')
    const r = w.find('[data-testid="pmn-result-send"]')
    expect(r.exists()).toBe(true)
    expect(r.text()).toContain('Eine Zahlung senden')
  })

  it('the English words still find it in German', async () => {
    const w = await search(de, 'panic')
    expect(w.find('[data-testid="pmn-result-freeze"]').exists()).toBe(true)
  })

  it('a Japanese word finds the biometric lock', async () => {
    const w = await search(ja, '指紋')
    expect(w.find('[data-testid="pmn-result-biometric"]').exists()).toBe(true)
  })

  it('a German word that is not in the table finds nothing', async () => {
    const w = await search(de, 'qwertzuiop')
    expect(w.find('[data-testid="pmn-none"]').exists()).toBe(true)
  })

  it('a bundle without the words keys still searches by the English words', async () => {
    const bare = JSON.parse(JSON.stringify(de))
    delete bare.pocket.menu.words
    const w = await search(bare, 'transfer')
    expect(w.find('[data-testid="pmn-result-send"]').exists()).toBe(true)
    const none = await search(bare, 'überweisen')
    expect(none.find('[data-testid="pmn-result-send"]').exists()).toBe(false)
  })
})
