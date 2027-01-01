// The Guild's address. 92-FN: one page at every width. Below 1,100 px the desk is told it is narrow (one column, a row as a card); there is no
// second board any more, so every old address (?post=1, ?network=1, ?order=) lands on the same page on a phone as on a wide window.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick, reactive } from 'vue'

const h = vi.hoisted(() => ({ route: null as any }))
vi.mock('vue-router', async (orig) => ({ ...(await orig() as any), useRoute: () => h.route }))

import GuildHome from './GuildHome.vue'

const stubs = { GuildDesk: { props: ['narrow'], template: '<div data-testid="stub-desk" :data-narrow="String(narrow)" />' } }
const at = (width: number, name = 'guild', query: Record<string, any> = {}, tab?: string) => {
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: width })
  h.route = reactive({ name, params: tab ? { tab } : {}, query, hash: '' })
  return mount(GuildHome, { global: { stubs } })
}
const desk = (w: ReturnType<typeof at>) => w.find('[data-testid="stub-desk"]')
afterEach(() => { Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1024 }) })

describe("the Guild's address", () => {
  it.each([[1440, 'false'], [1100, 'false'], [1099, 'true'], [390, 'true']])('at %i px is the desk, narrow %s', (width, narrow) => {
    expect(desk(at(width)).attributes('data-narrow')).toBe(narrow)
  })
  it.each([[{ post: '1', for_org: 'org_1' }], [{ view: 'post' }], [{ view: 'network' }], [{ network: '1' }], [{ order: 'gwo_1' }]])(
    'is the desk for the old address %o on a wide window and on a phone', (query) => {
      for (const width of [1440, 390]) expect(desk(at(width, 'guild', { ...query })).exists(), `at ${width}`).toBe(true)
    })
  it('is the desk for every other tab, and follows the window as it narrows', async () => {
    const w = at(1440, 'guild-tab', {}, 'contracts')
    expect(desk(w).attributes('data-narrow')).toBe('false')
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 390 })
    window.dispatchEvent(new Event('resize'))
    await new Promise((r) => requestAnimationFrame(() => r(null)))
    await nextTick()
    expect(desk(w).attributes('data-narrow')).toBe('true')
  })
})
