/**
 * V0685 85-PM: the notifications are the Notices view of Needs you, in the page's own flow. `inline` draws the same list without the
 * sheet's scrim, grip, title and dialog role, and it reads when it is MOUNTED open (the page creates it open; the watcher fired only on a
 * change before). BASE (V0684 cut): a sheet only, loaded on the open event.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: (...a: unknown[]) => h.get(...a), post: (...a: unknown[]) => h.post(...a), put: vi.fn() } }))
vi.mock('@/services/api/pocketPrefs', () => ({ getPref: vi.fn(async () => ({ value: null, fromCache: false })), putPref: vi.fn(async () => true) }))
vi.mock('@/composables/useFocusTrap', () => ({ useFocusTrap: () => undefined }))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }))

import PocketAlerts from './PocketAlerts.vue'

const opts = { global: { stubs: { Icon: true, ReadFailedNotice: true, RouterLink: true } } }

beforeEach(() => {
  h.get.mockReset().mockResolvedValue({ data: { entries: [], unread_count: 0, available: true } })
  h.post.mockReset()
})

describe('inline', () => {
  it('reads when it is created open, and draws a region, not a dialog, with no scrim and no title', async () => {
    const w = mount(PocketAlerts, { props: { open: true, inline: true }, ...opts })
    await flushPromises()
    expect(h.get.mock.calls.map((c) => c[0])).toContain('/notifications/feed')
    expect(w.find('.pa2-scrim').exists()).toBe(false)
    expect(w.find('.pa2-grip').exists()).toBe(false)
    expect(w.find('.pa2-title').exists()).toBe(false)
    const box = w.find('.pa2-inline')
    expect(box.exists()).toBe(true)
    expect(box.attributes('role')).toBe('region')
    expect(box.attributes('aria-modal')).toBeUndefined()
  })

  it('the control: as a sheet it is a modal dialog with a scrim, a grip and a title', async () => {
    const w = mount(PocketAlerts, { props: { open: true }, ...opts })
    await flushPromises()
    expect(w.find('.pa2-scrim').exists()).toBe(true)
    expect(w.find('.pa2-sheet').attributes('role')).toBe('dialog')
    expect(w.find('.pa2-title').exists()).toBe(true)
  })

  it('a scrim click does not close an inline copy (it has none)', async () => {
    const w = mount(PocketAlerts, { props: { open: true, inline: true }, ...opts })
    await flushPromises()
    await w.find('.pa2-inline-wrap').trigger('click')
    expect(w.emitted('close')).toBeUndefined()
  })
})
