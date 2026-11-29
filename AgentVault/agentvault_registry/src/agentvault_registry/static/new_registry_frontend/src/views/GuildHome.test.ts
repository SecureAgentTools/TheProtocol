// V0677 77-W2a: the Guild's address decides by width (design 6: "From 1,100 px the desk; below it the board as today"). The Board tab below 1,100 px is the
// phone board, untouched; every other tab is the desk at any width, so a contract's old address lands on its row on a phone too.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick, reactive } from 'vue'

const h = vi.hoisted(() => ({ route: null as any }))
vi.mock('vue-router', async (orig) => ({ ...(await orig() as any), useRoute: () => h.route }))

import GuildHome from './GuildHome.vue'

const stubs = { GuildBoard: { template: '<div data-testid="stub-board" />' }, GuildDesk: { template: '<div data-testid="stub-desk" />' } }
const at = (width: number, name: string, tab?: string) => {
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: width })
  h.route = reactive({ name, params: tab ? { tab } : {}, query: {}, hash: '' })
  return mount(GuildHome, { global: { stubs } })
}
afterEach(() => { Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1024 }) })

describe("the Guild's address", () => {
  it('is the desk from 1,100 px and the board below it', () => {
    expect(at(1440, 'guild').find('[data-testid="stub-desk"]').exists()).toBe(true)
    expect(at(390, 'guild').find('[data-testid="stub-board"]').exists()).toBe(true)
  })
  it('is the desk for every other tab, whatever the width', () => {
    expect(at(390, 'guild-tab', 'contracts').find('[data-testid="stub-desk"]').exists()).toBe(true)
    expect(at(390, 'guild-tab', 'my-work').find('[data-testid="stub-desk"]').exists()).toBe(true)
  })
})

describe('where the work-items read is switched off', () => {
  it('the Board tab is the board at every width', async () => {
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1440 })
    h.route = reactive({ name: 'guild', params: {}, query: {}, hash: '' })
    const w = mount(GuildHome, { global: { stubs: { ...stubs, GuildDesk: { emits: ['off'], template: '<div data-testid="stub-desk" @click="$emit(\'off\')" />' } } } })
    await w.find('[data-testid="stub-desk"]').trigger('click')
    expect(w.find('[data-testid="stub-board"]').exists()).toBe(true)
  })
})

// V0678 (the console proof's group A): the board's post form is the board's (?post=1: Discovery's hire loop, a firm's bounty door, the
// agent card's and the track record's doors, the desk's own Post a task). At desktop width the address used to render the desk, which has
// no such form, so every one of those doors opened nothing.
describe("an address that asks for the board's post form", () => {
  it('is the board at any width, and stays the board once asked', async () => {
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1440 })
    h.route = reactive({ name: 'guild', params: {}, query: { post: '1', for_org: 'org_1' } as Record<string, any>, hash: '' })
    const w = mount(GuildHome, { global: { stubs } })
    expect(w.find('[data-testid="stub-board"]').exists()).toBe(true)
    h.route.query = {}                                              // the board took the form; the address may lose ?post
    await nextTick()
    expect(w.find('[data-testid="stub-board"]').exists()).toBe(true)
  })
  it('turns the desk into the board when a door names it later', async () => {
    const w = at(1440, 'guild')
    expect(w.find('[data-testid="stub-desk"]').exists()).toBe(true)
    h.route.query = { post: '1' }
    await nextTick()
    expect(w.find('[data-testid="stub-board"]').exists()).toBe(true)
  })
  it('leaves every other tab the desk', () => {
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1440 })
    h.route = reactive({ name: 'guild-tab', params: { tab: 'my-orders' }, query: { post: '1' } as Record<string, any>, hash: '' })
    expect(mount(GuildHome, { global: { stubs } }).find('[data-testid="stub-desk"]').exists()).toBe(true)
  })
})
