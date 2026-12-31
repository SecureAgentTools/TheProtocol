/**
 * 91-IN: the two doors to the one list on the desk: the header's button with its number, the Bridge's drawer, and the
 * one-line pointer old places keep. None of them counts anything of its own.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'

const h = vi.hoisted(() => ({ store: null as any, route: null as any, push: null as any }))
vi.mock('vue-router', () => ({ useRoute: () => h.route, useRouter: () => ({ push: (...a: unknown[]) => h.push(...a) }) }))
vi.mock('@/stores/waiting', () => ({ useWaitingStore: () => h.store }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ activeAgent: { did: 'did:a', name: 'Baker' } }) }))

import WaitingButton from './WaitingButton.vue'
import WaitingPanel from './WaitingPanel.vue'
import WaitingPointer from './WaitingPointer.vue'
import { waitingNumber } from '@/services/waiting/number'

beforeEach(() => {
  h.store = reactive({ number: null as number | null, start: vi.fn(), stop: vi.fn() })
  h.route = reactive({ path: '/dashboard' })
  h.push = vi.fn(async () => {})
  waitingNumber.value = null
})

describe('91-IN: the header button', () => {
  const show = () => mount(WaitingButton, { global: { stubs: { Icon: true } } })

  it('shows the number only when it is known and above nothing', async () => {
    const w = show()
    for (const [n, text] of [[null, ''], [0, ''], [3, '3'], [120, '99+']] as const) {
      h.store.number = n
      await flushPromises()
      expect(w.find('[data-testid="waiting-button-n"]').exists() ? w.find('[data-testid="waiting-button-n"]').text() : '').toBe(text)
    }
    expect(w.find('button').attributes('aria-label')).toBe('Needs you: 120 waiting')
  })

  it('leads to the list, and is quiet when already there', async () => {
    const w = show()
    await w.find('button').trigger('click')
    expect(h.push).toHaveBeenCalledWith('/needs-you')
    h.route.path = '/needs-you'
    h.push.mockClear()
    await w.find('button').trigger('click')
    expect(h.push).not.toHaveBeenCalled()
  })

  it('starts the reading after the first paint and stops it with the header', () => {
    const w = show()
    expect(h.store.start).toHaveBeenCalledWith(1200)
    w.unmount()
    expect(h.store.stop).toHaveBeenCalled()
  })
})

describe('91-IN: the Bridge\'s drawer', () => {
  const show = (on: boolean) => mount(WaitingPanel, {
    props: { show: on },
    global: { stubs: { WaitingList: { name: 'WaitingList', emits: ['opened'], template: '<div data-testid="list" />' } } },
  })

  it('holds the list only while open, and closes on the scrim, the cross and a row that was opened', async () => {
    expect(show(false).find('[data-testid="list"]').exists()).toBe(false)
    const w = show(true)
    expect(w.find('[data-testid="list"]').exists()).toBe(true)
    expect(w.text()).toContain('Baker')
    await w.find('.wp-scrim').trigger('click')
    await w.find('.wp-x').trigger('click')
    w.findComponent({ name: 'WaitingList' }).vm.$emit('opened')
    expect(w.emitted('close')).toHaveLength(3)
  })
})

describe('91-IN: the one-line pointer', () => {
  it('says how much waits and leads there, on the phone and on the desk; nothing is no line', async () => {
    const desk = mount(WaitingPointer)
    const phone = mount(WaitingPointer, { props: { inPocket: true } })
    expect(desk.find('p').exists()).toBe(false)
    waitingNumber.value = 1
    await flushPromises()
    expect(desk.text()).toBe('1 waits for you')
    waitingNumber.value = 4
    await flushPromises()
    expect(desk.find('a').attributes('href')).toBe('#/needs-you')
    expect(phone.text()).toBe('4 wait for you')
    expect(phone.find('a').attributes('href')).toBe('#/pocket/needs-you')
  })
})
