import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import NotificationSystem from './NotificationSystem.vue'
import { setNoticeFloor } from '@/composables/useNoticeFloor'
import { breakEnded, noteBreak } from '@/services/chat/liveToast'

/**
 * V0691 91-CO (C17): notices never cover a field or a button, they go on their own after five seconds, an error stays
 * until it is closed, and "Connected" comes only after a real break.
 */
const shown = (w: any) => w.findAll('[data-testid="toast"]').map((x: any) => x.text())

beforeEach(() => { vi.useFakeTimers(); setNoticeFloor(0); breakEnded() })
afterEach(() => { vi.useRealTimers(); setNoticeFloor(0) })

describe('how long a notice stays', () => {
  it('everything but an error goes after five seconds; an error stays until it is closed', async () => {
    const w = mount(NotificationSystem)
    ;(w.vm as any).success('Saved', 'it is')
    ;(w.vm as any).error('Not saved', 'the registry did not answer')
    ;(w.vm as any).error('Ledger busy', 'try later', { duration: 1000 })
    await vi.advanceTimersByTimeAsync(5_001); await flushPromises()
    const left = shown(w).join(' | ')
    expect(left).not.toContain('it is')
    expect(left).toContain('Not saved')
    expect(left).toContain('Ledger busy')
    await vi.advanceTimersByTimeAsync(600_000); await flushPromises()
    expect(shown(w)).toHaveLength(2)
    w.unmount()
  })

  it('errors do not pile over the page: the oldest makes room after four', async () => {
    const w = mount(NotificationSystem)
    for (let i = 1; i <= 6; i++) (w.vm as any).error(`Error ${i}`)
    await flushPromises()
    expect(shown(w)).toHaveLength(4)
    expect(shown(w).join(' ')).not.toContain('Error 1')
    expect(shown(w).join(' ')).toContain('Error 6')
    w.unmount()
  })
})

describe('where a notice stands', () => {
  it('on the desk it keeps above the box of a thread', async () => {
    setNoticeFloor(140)
    const w = mount(NotificationSystem)
    const stack = w.find('[data-testid="nsys-stack"]')
    expect(stack.classes()).toContain('nsys-stack--desk')
    expect(stack.classes()).not.toContain('top-4')
    expect(stack.attributes('style')).toContain('--nsys-floor: 140px')
    w.unmount()
  })
})

describe('"Connected" comes after a real break only', () => {
  it('not at a first connection, not after a short drop, yes after more than ten seconds', () => {
    expect(breakEnded(1_000_000)).toBe(false)                     // the page just loaded
    noteBreak(1_000_000)
    expect(breakEnded(1_000_000 + 9_000)).toBe(false)             // a short drop
    noteBreak(1_500_000)
    expect(breakEnded(1_500_000 + 10_000)).toBe(false)            // ten seconds are not more than ten
    noteBreak(2_000_000); noteBreak(2_000_000 + 9_000)            // several drops of one break count from the first
    expect(breakEnded(2_000_000 + 10_001)).toBe(true)
    expect(breakEnded(3_000_000)).toBe(false)                     // said once
  })
})
