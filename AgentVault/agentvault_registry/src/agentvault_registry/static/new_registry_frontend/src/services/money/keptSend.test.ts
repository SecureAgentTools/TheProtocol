/** 92-UK2: a repeat is shown as a repeat. The registry marks an answer it gives again under the same key; the doors that keep
 *  their key say their own "done", and the person is told that it was the first press's. */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

const showInfo = vi.fn()
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showInfo, showError: vi.fn(), showSuccess: vi.fn(), showWarning: vi.fn() }) }))

import { apiClient } from '@/services/api/client'
import { keptSend } from './keptSend'
import { KEY_LIFE_MS, SendKey } from './sendOutcome'

const answers = (replayed: boolean) => (key: string) => apiClient
  .post('/agora/orders', {}, { headers: { 'Idempotency-Key': key }, adapter: async (cfg) => ({
    data: { order_id: 'o-1' }, status: 200, statusText: '', headers: replayed ? { 'idempotent-replayed': 'true' } : {}, config: cfg }) })
  .then((r) => r.data)

beforeEach(() => { setActivePinia(createPinia()); showInfo.mockClear(); sessionStorage.clear() })

describe('a kept press and its answer', () => {
  it('says that the first press had gone through when the registry gives the answer again', async () => {
    await expect(keptSend('exchange.order', 'a', answers(true))).resolves.toMatchObject({ order_id: 'o-1', replayed: true })
    expect(showInfo).toHaveBeenCalledWith('Your first press had already gone through')
  })

  it('says nothing for a first answer', async () => {
    await expect(keptSend('exchange.order', 'b', answers(false))).resolves.toEqual({ order_id: 'o-1' })
    expect(showInfo).not.toHaveBeenCalled()
  })
})

describe('the age of a kept key', () => {
  const lost = async (used: string[], who: string) =>
    expect(keptSend('enforcement.slash', who, async (k) => { used.push(k); throw new Error('no answer') })).rejects.toThrow()

  it('is kept for 23 hours and forgotten after them, so a later press is a new request', async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    try {
      const used: string[] = []
      await lost(used, 'w')
      vi.setSystemTime(Date.now() + KEY_LIFE_MS - 1000)
      await lost(used, 'w')
      expect(used[1]).toBe(used[0])
      vi.setSystemTime(Date.now() + 2000)
      await lost(used, 'w')
      expect(used[2]).not.toBe(used[0])
    } finally { vi.useRealTimers() }
  })

  it('counts from when the key was made, also after a reload', () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    try {
      let n = 0
      const before = new SendKey(() => `k${++n}`, 'desk')
      expect(before.for('x')).toBe('k1')
      before.failed('unknown')
      vi.setSystemTime(Date.now() + KEY_LIFE_MS / 2)
      expect(new SendKey(() => `k${++n}`, 'desk').for('x')).toBe('k1')
      vi.setSystemTime(Date.now() + KEY_LIFE_MS / 2)
      expect(new SendKey(() => `k${++n}`, 'desk').for('x')).toBe('k2')
    } finally { vi.useRealTimers() }
  })
})
