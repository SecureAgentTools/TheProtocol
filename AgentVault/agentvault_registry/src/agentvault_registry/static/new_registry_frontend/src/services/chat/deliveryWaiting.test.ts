import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { applyDeliveryWaiting, waitingCount, createDeliveryWatch } from './deliveryWaiting'
import { mergeBySeq } from './catchUp'

/**
 * V0682 82-DP: a line of the reader's own that a thread hosted here has not delivered to every registry it reaches carries
 * `delivery_waiting` (those registries' names) on the page. The thread takes the marks from each page it reads, and reads
 * them again after a line of its own in a thread copied to other registries, and while one still waits.
 */
const line = (seq: number, waiting?: string[]) => ({ id: `m${seq}`, seq, body: `line ${seq}`, ...(waiting ? { delivery_waiting: waiting } : {}) })

describe('the marks a page carries', () => {
  it('a held line on the page takes the page\'s mark, and loses one the page no longer has', () => {
    const have = [line(1), line(2, ['ASIA']), line(3)]
    const a = applyDeliveryWaiting(have, [line(2), line(3, ['ASIA', 'Lisbon'])])
    expect(a.changed).toBe(2)
    expect(a.messages.map((m) => m.delivery_waiting)).toEqual([undefined, undefined, ['ASIA', 'Lisbon']])
    expect(have[1].delivery_waiting).toEqual(['ASIA'])                      // the held list is not written in place
  })

  it('a held line the page does not hold keeps its mark, and an unchanged page changes nothing', () => {
    const have = [line(1, ['ASIA']), line(2, ['ASIA'])]
    const a = applyDeliveryWaiting(have, [line(2, ['ASIA'])])
    expect(a.changed).toBe(0)
    expect(a.messages).toBe(have)
    expect(waitingCount(a.messages)).toBe(2)
  })

  it('an empty mark is no mark', () => {
    expect(waitingCount([line(1, []), line(2)])).toBe(0)
    expect(applyDeliveryWaiting([line(1, ['ASIA'])], [line(1, [])]).messages[0].delivery_waiting).toBeUndefined()
  })

  it('a catch-up merge carries the page\'s marks onto the lines it already holds (counted as an update)', () => {
    const m = mergeBySeq([line(1), line(2, ['ASIA'])] as any, [line(1, ['ASIA']), line(2)] as any)
    expect(m.added).toBe(0)
    expect(m.updated).toBe(2)
    expect(m.messages.map((x: any) => x.delivery_waiting)).toEqual([['ASIA'], undefined])
  })
})

describe('when the thread reads the marks again', () => {
  beforeEach(() => { vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] }) })
  afterEach(() => { vi.useRealTimers() })

  it('a line of its own: one read after the first wait, never before (a line normally arrives within the second)', async () => {
    const check = vi.fn().mockResolvedValue(0)
    const w = createDeliveryWatch({ check, firstMs: 5000, everyMs: 15000, maxMs: 120000 })
    w.sent()
    await vi.advanceTimersByTimeAsync(4999)
    expect(check).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(1)
    expect(check).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(600000)
    expect(check).toHaveBeenCalledTimes(1)                                  // nothing waits: no more reads
    w.stop()
  })

  it('while a line waits it reads again, less often each time, up to the longest wait, and stops once none waits', async () => {
    const answers = [2, 2, 1, 1, 1, 0]
    const check = vi.fn().mockImplementation(async () => answers.shift() ?? 0)
    const w = createDeliveryWatch({ check, firstMs: 5000, everyMs: 15000, maxMs: 60000 })
    w.sent()
    const at: number[] = []
    let t = 0
    for (const step of [5000, 15000, 30000, 60000, 60000, 60000]) {
      t += step
      await vi.advanceTimersByTimeAsync(step - 1)
      const before = check.mock.calls.length
      await vi.advanceTimersByTimeAsync(1)
      if (check.mock.calls.length > before) at.push(t)
    }
    expect(at).toEqual([5000, 20000, 50000, 110000, 170000, 230000])
    await vi.advanceTimersByTimeAsync(600000)
    expect(check).toHaveBeenCalledTimes(6)
    w.stop()
  })

  it('a page read elsewhere (the thread opened, a catch-up) that shows a line waiting starts the reads; one showing none stops them', async () => {
    const check = vi.fn().mockResolvedValue(1)
    const w = createDeliveryWatch({ check, firstMs: 5000, everyMs: 15000, maxMs: 120000 })
    w.read(1)
    await vi.advanceTimersByTimeAsync(14999)
    expect(check).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(1)
    expect(check).toHaveBeenCalledTimes(1)
    w.read(0)
    await vi.advanceTimersByTimeAsync(600000)
    expect(check).toHaveBeenCalledTimes(1)
    w.stop()
  })

  it('a new line of its own brings a later read forward to the first wait', async () => {
    const check = vi.fn().mockResolvedValue(1)
    const w = createDeliveryWatch({ check, firstMs: 5000, everyMs: 15000, maxMs: 120000 })
    w.read(1)
    await vi.advanceTimersByTimeAsync(1000)
    w.sent()
    await vi.advanceTimersByTimeAsync(5000)
    expect(check).toHaveBeenCalledTimes(1)
    w.stop()
  })

  it('a read that fails ends the reads (the next page read starts them again), and stop() cancels a read due', async () => {
    const check = vi.fn().mockRejectedValue(Object.assign(new Error('gone'), { status: 401 }))
    const w = createDeliveryWatch({ check, firstMs: 5000, everyMs: 15000, maxMs: 120000 })
    w.sent()
    await vi.advanceTimersByTimeAsync(5000)
    await vi.advanceTimersByTimeAsync(600000)
    expect(check).toHaveBeenCalledTimes(1)
    const later = vi.fn().mockResolvedValue(1)
    const w2 = createDeliveryWatch({ check: later, firstMs: 5000, everyMs: 15000, maxMs: 120000 })
    w2.sent()
    w2.stop()
    await vi.advanceTimersByTimeAsync(600000)
    expect(later).not.toHaveBeenCalled()
  })
})
