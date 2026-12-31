/**
 * 91-IN: the one answer and the one number. A number nobody read is never shown, an older answer never replaces a later
 * one, and the reading stops with the last place that shows it.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

const h = vi.hoisted(() => ({
  list: null as any, readForeign: null as any, token: 'tok' as string | null, auth: null as any, notices: null as any,
}))
vi.mock('@/services/api/waiting', () => ({ waitingApi: { list: (...a: unknown[]) => h.list(...a) } }))
vi.mock('@/services/waiting/foreign', () => ({
  foreignQuestion: (did: string | null) => ({ key: did || '', groups: [] }),
  readForeign: (...a: unknown[]) => h.readForeign(...a),
}))
vi.mock('@/services/accessToken', () => ({ readAccessToken: () => h.token }))
vi.mock('./auth', async () => {
  const { reactive } = await import('vue')
  h.auth = reactive({ token: 'tok', activeAgent: { did: 'did:a' }, user: { id: 1 } })
  return { useAuthStore: () => h.auth }
})
vi.mock('./notifications', async () => {
  const { reactive } = await import('vue')
  h.notices = reactive({ unreadCount: 0 })
  return { useNotificationStore: () => h.notices }
})

import { AFTER_ACT_MS, AFTER_NOTICE_MS, FOREIGN_EVERY_MS, READ_EVERY_MS, useWaitingStore } from './waiting'
import { noteWaitingAct, waitingNumber } from '@/services/waiting/number'

const answer = (number: number | null, extra: Record<string, unknown> = {}) => ({
  items: [], number, groups: { now: 0, holds: 0, rest: 0, votes: 0, know: 0 }, not_read: [], more: {}, server_time: '2026-12-28T12:00:00Z',
  ...extra,
})

beforeEach(() => {
  setActivePinia(createPinia())
  h.token = 'tok'; h.auth && (h.auth.token = 'tok'); h.notices && (h.notices.unreadCount = 0)
  h.list = vi.fn(async () => answer(2))
  h.readForeign = vi.fn(async () => ({ rows: [], failed: [] }))
  waitingNumber.value = null
})
afterEach(() => { vi.useRealTimers() })

describe('91-IN: the number', () => {
  it('is nothing until the list has been read, then the list\'s own and what waits elsewhere', async () => {
    h.readForeign = vi.fn(async () => ({ rows: [{ host: 'other.example', count: 3 }], failed: [] }))
    const s = useWaitingStore()
    expect(s.number).toBeNull()
    await s.load(); await flushPromises()
    expect(s.number).toBe(5)
    expect(waitingNumber.value, 'the pointers read the same number').toBe(5)
  })

  it('stays nothing where the server could not count (never a 0 nobody earned)', async () => {
    h.list = vi.fn(async () => answer(null, { not_read: [{ kind: 'vote', reason: 'x' }] }))
    const s = useWaitingStore()
    await s.load(); await flushPromises()
    expect(s.number).toBeNull()
    expect(s.clear).toBe(false)
  })

  it('a read with no answer keeps the older list and says so; a page where a list was asked is no answer', async () => {
    const s = useWaitingStore()
    await s.load()
    for (const bad of [vi.fn(async () => { throw new Error('down') }), vi.fn(async () => '<html></html>')]) {
      h.list = bad
      await s.load()
      expect(s.failed).toBe(true)
      expect(s.number).toBe(2)
      expect(s.readOnce).toBe(true)
    }
  })

  it('an answer overtaken by a later one is dropped', async () => {
    let first!: (v: unknown) => void
    h.list = vi.fn().mockImplementationOnce(() => new Promise(r => { first = r })).mockImplementation(async () => answer(1))
    const s = useWaitingStore()
    const slow = s.load()
    await s.load()
    first(answer(9))
    await slow
    expect(s.number).toBe(1)
  })

  it('a signed-out window asks nothing and shows nothing', async () => {
    const s = useWaitingStore()
    await s.load()
    h.token = null; h.auth.token = null
    h.list.mockClear()
    await s.load()
    expect(h.list).not.toHaveBeenCalled()
    expect(s.number).toBeNull()
    expect(s.answer).toBeNull()
  })

  it('another registry that did not answer is asked again at the next read; one that did, only after a while', async () => {
    h.readForeign = vi.fn(async () => ({ rows: [], failed: ['other.example'] }))
    const s = useWaitingStore()
    await s.load(); await flushPromises()
    await s.load(); await flushPromises()
    expect(h.readForeign).toHaveBeenCalledTimes(2)
    h.readForeign = vi.fn(async () => ({ rows: [], failed: [] }))
    await s.load(); await flushPromises()
    await s.load(); await flushPromises()
    expect(h.readForeign).toHaveBeenCalledTimes(1)
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(Date.now() + FOREIGN_EVERY_MS + 1)
    await s.load(); await flushPromises()
    expect(h.readForeign).toHaveBeenCalledTimes(2)
  })

  it('a decision made anywhere reads the list again shortly', async () => {
    vi.useFakeTimers()
    const s = useWaitingStore()
    s.start()
    await vi.advanceTimersByTimeAsync(0)
    h.list.mockClear()
    noteWaitingAct()
    await vi.advanceTimersByTimeAsync(AFTER_ACT_MS + 10)
    expect(h.list).toHaveBeenCalledTimes(1)
    s.stop()
  })

  it('a place that goes before the first read is due asks nothing', async () => {
    vi.useFakeTimers()
    const s = useWaitingStore()
    s.start(1200)
    s.stop()
    await vi.advanceTimersByTimeAsync(5000)
    expect(h.list).not.toHaveBeenCalled()
  })

  it('reads again after a notice and once a minute, and stops with the last place that showed it', async () => {
    vi.useFakeTimers()
    const s = useWaitingStore()
    s.start(); s.start()
    await vi.advanceTimersByTimeAsync(0)
    h.list.mockClear()
    h.notices.unreadCount = 1
    await vi.advanceTimersByTimeAsync(AFTER_NOTICE_MS + 10)
    expect(h.list).toHaveBeenCalledTimes(1)
    h.list.mockClear()
    await vi.advanceTimersByTimeAsync(READ_EVERY_MS)
    expect(h.list).toHaveBeenCalledTimes(1)
    s.stop()
    h.list.mockClear()
    await vi.advanceTimersByTimeAsync(READ_EVERY_MS)
    expect(h.list, 'one place still shows it').toHaveBeenCalledTimes(1)
    s.stop()
    h.list.mockClear()
    h.notices.unreadCount = 2
    noteWaitingAct()
    await vi.advanceTimersByTimeAsync(3 * READ_EVERY_MS)
    expect(h.list).not.toHaveBeenCalled()
  })
})
