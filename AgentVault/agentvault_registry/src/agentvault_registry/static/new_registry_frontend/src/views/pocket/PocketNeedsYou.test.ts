/**
 * V0685 85-PM (design 84-PM section 5): Needs you is one page with three views (To decide, Notices, History) chosen by `?view=`, the
 * Emergency freeze at the foot of To decide as a link to the confirmation that already guards it, and a dot for unread notices. The
 * decisions count is the shell tab's badge. BASE (V0684 cut): no such page; the clipboard and the bell opened two sheets.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive, ref } from 'vue'

const h = vi.hoisted(() => ({ route: null as any, replace: vi.fn(async () => {}), unread: { n: 0 } }))
vi.mock('vue-router', () => ({ useRoute: () => h.route, useRouter: () => ({ replace: h.replace, push: vi.fn() }) }))
vi.mock('@/stores/notifications', () => ({ useNotificationStore: () => ({ get unreadCount() { return h.unread.n }, items: [] }) }))

import PocketNeedsYou from './PocketNeedsYou.vue'

const stubs = {
  Icon: true,
  BridgeAttention: { name: 'BridgeAttention', props: ['show', 'inline', 'unreadDoor', 'decisionsOnly', 'consoleDoors'], emits: ['count', 'open-work', 'open-lane'], template: '<div data-testid="queue" />' },
  PocketAlerts: { name: 'PocketAlerts', props: ['open', 'inline'], template: '<div data-testid="alerts" />' },
  PocketNotificationLog: { name: 'PocketNotificationLog', props: ['embedded'], template: '<div data-testid="log" />' },
  RouterLink: { props: ['to'], template: '<a :data-to="JSON.stringify(to)"><slot /></a>' },
  'router-link': { props: ['to'], template: '<a :data-to="JSON.stringify(to)"><slot /></a>' },
}
function mountAt(query: Record<string, string>, provide: Record<string, unknown> = {}) {
  h.route = reactive({ path: '/pocket/needs-you', query })
  return mount(PocketNeedsYou, { global: { stubs, provide } })
}

beforeEach(() => { h.replace.mockClear(); h.unread.n = 0 })

describe('the three views', () => {
  it('opens on To decide: the queue, in the page\'s own flow, counting decisions only', async () => {
    const w = mountAt({})
    await flushPromises()
    const q = w.findComponent({ name: 'BridgeAttention' })
    expect(q.exists()).toBe(true)
    // 85-PM2: a row decided on the desktop console says so before it is tapped (BridgeAttention's consoleDoors)
    expect(q.props()).toMatchObject({ show: true, inline: true, unreadDoor: true, decisionsOnly: true, consoleDoors: true })
    expect(w.find('[data-testid="alerts"]').exists()).toBe(false)
    expect(w.find('[data-testid="log"]').exists()).toBe(false)
    expect(w.find('[data-testid="ny-view-decide"]').attributes('aria-selected')).toBe('true')
  })

  it('?view=notices is the notifications, inline', async () => {
    const w = mountAt({ view: 'notices' })
    expect(w.findComponent({ name: 'PocketAlerts' }).props()).toMatchObject({ open: true, inline: true })
    expect(w.find('[data-testid="queue"]').exists()).toBe(false)
  })

  it('?view=history is the delivery history, embedded', async () => {
    const w = mountAt({ view: 'history' })
    expect(w.findComponent({ name: 'PocketNotificationLog' }).props('embedded')).toBe(true)
  })

  it('an unknown view is To decide', () => {
    const w = mountAt({ view: 'nonsense' })
    expect(w.find('[data-testid="queue"]').exists()).toBe(true)
  })

  it('a tap on a view replaces the address (the back gesture leaves the page, it does not walk the views)', async () => {
    const w = mountAt({})
    await w.find('[data-testid="ny-view-notices"]').trigger('click')
    expect(h.replace).toHaveBeenCalledWith({ path: '/pocket/needs-you', query: { view: 'notices' } })
    await w.find('[data-testid="ny-view-decide"]').trigger('click')
    expect(h.replace).toHaveBeenLastCalledWith({ path: '/pocket/needs-you', query: {} })
  })
})

describe('what the views say about themselves', () => {
  it('a decisions count shows on To decide, and an unread notice is a dot on Notices (never a number)', async () => {
    h.unread.n = 3
    const shellCount = ref<number | null>(null)
    const w = mountAt({}, { pocketAttnCount: shellCount })
    w.findComponent({ name: 'BridgeAttention' }).vm.$emit('count', 4)
    await flushPromises()
    expect(w.find('[data-testid="ny-decide-count"]').text()).toBe('4')
    expect(w.find('[data-testid="ny-notice-dot"]').exists()).toBe(true)
    expect(w.find('[data-testid="ny-view-notices"]').text()).not.toMatch(/\d/)
  })

  it('no unread notice, no dot; no decision, no count', async () => {
    const w = mountAt({})
    w.findComponent({ name: 'BridgeAttention' }).vm.$emit('count', 0)
    await flushPromises()
    expect(w.find('[data-testid="ny-decide-count"]').exists()).toBe(false)
    expect(w.find('[data-testid="ny-notice-dot"]').exists()).toBe(false)
  })

  it('the page\'s own count is the shell tab\'s badge while the page is open', async () => {
    const shellCount = ref<number | null>(null)
    const w = mountAt({}, { pocketAttnCount: shellCount })
    w.findComponent({ name: 'BridgeAttention' }).vm.$emit('count', 5)
    await flushPromises()
    expect(shellCount.value).toBe(5)
    w.findComponent({ name: 'BridgeAttention' }).vm.$emit('count', null)
    await flushPromises()
    expect(shellCount.value, 'a count nobody answered stays unanswered (not 0)').toBeNull()
  })
})

describe('the doors out of the queue', () => {
  it('opens the work view and a lane through the shell\'s own doors', async () => {
    const doors = { openWork: vi.fn(), openLane: vi.fn() }
    const w = mountAt({}, { pocketShellDoors: doors })
    const q = w.findComponent({ name: 'BridgeAttention' })
    q.vm.$emit('open-work', 'disputes')
    q.vm.$emit('open-lane', 'guild', 'o1')
    expect(doors.openWork).toHaveBeenCalledWith('disputes')
    expect(doors.openLane).toHaveBeenCalledWith('guild', 'o1')
  })

  it('sign-ins, spends and permits keep their page, one tap from To decide', () => {
    const w = mountAt({})
    expect(JSON.parse(w.find('[data-testid="ny-approvals-door"]').attributes('data-to')!)).toBe('/pocket/approvals')
  })
})

describe('the Emergency freeze', () => {
  it('sits at the foot of To decide and only opens the confirmation (it never freezes on a tap)', () => {
    const w = mountAt({})
    const to = JSON.parse(w.find('[data-testid="ny-freeze"]').attributes('data-to')!)
    expect(to).toEqual({ path: '/pocket/approvals', query: { panic: '1' } })
    const html = w.html()
    expect(html.indexOf('ny-freeze')).toBeGreaterThan(html.indexOf('ny-approvals-door'))
    expect(w.find('[data-testid="ny-freeze"]').element.tagName).toBe('A')
  })

  it('is not in the other two views (one place for it)', () => {
    expect(mountAt({ view: 'notices' }).find('[data-testid="ny-freeze"]').exists()).toBe(false)
    expect(mountAt({ view: 'history' }).find('[data-testid="ny-freeze"]').exists()).toBe(false)
  })
})
