/** V0689 89-NT: signing out drops the send keys this tab kept; a session that only ends by itself keeps them, so the same send counts once. */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

vi.mock('./ui', () => ({ useUIStore: () => ({ showError: vi.fn(), showSuccess: vi.fn(), showInfo: vi.fn(), showWarning: vi.fn() }) }))
vi.mock('./globalReset', () => ({ globalReset: vi.fn() }))

import { authService } from '@/services/auth'
import { keptSend } from '@/services/money/keptSend'
import { SendKey } from '@/services/money/sendOutcome'
import { useAuthStore } from './auth'

beforeEach(() => {
  localStorage.clear(); sessionStorage.clear()
  vi.spyOn(authService, 'getAccessToken').mockReturnValue(null)
  vi.spyOn(authService, 'logout').mockResolvedValue(undefined as any)
  vi.spyOn(authService, 'clearAuth').mockImplementation(() => {})
  window.location.hash = '#/device-removal/cancel'   // a page that restores no session
  setActivePinia(createPinia())
})
afterEach(() => { vi.restoreAllMocks(); window.location.hash = '' })

function lostSend() {
  const sends = new SendKey(() => 'key-1', 'pocket')
  sends.for('{"receiver":"did:x:a","amount":"5","memo":"rent"}')
  sends.failed('unknown')
  expect(Object.keys(sessionStorage).filter((k) => k.startsWith('tp.send.'))).toEqual(['tp.send.pocket'])
}

describe('the kept send keys', () => {
  it('go when the person signs out', async () => {
    lostSend()
    sessionStorage.setItem('something.else', 'kept')
    await useAuthStore().logout()
    expect(Object.keys(sessionStorage).filter((k) => k.startsWith('tp.send.'))).toEqual([])
    expect(sessionStorage.getItem('something.else')).toBe('kept')
  })

  it('go from memory too: the next person in the tab does not ask with them', async () => {
    const used: string[] = []
    await expect(keptSend('enforcement.slash', 'who|5', async (k) => { used.push(k); throw new Error('no answer') })).rejects.toThrow()
    await useAuthStore().logout()
    await keptSend('enforcement.slash', 'who|5', async (k) => { used.push(k); return 1 })
    expect(used[1]).not.toBe(used[0])
  })

  it('are not written back by a press that is still on its way', async () => {
    let fail!: (e: unknown) => void
    const going = keptSend('enforcement.slash', 'who|7', () => new Promise<number>((_answer, reject) => { fail = reject }))
    await useAuthStore().logout()
    fail(new Error('no answer'))
    await expect(going).rejects.toThrow()
    expect(Object.keys(sessionStorage).filter((k) => k.startsWith('tp.send.'))).toEqual([])
  })

  it('go also when the server call fails', async () => {
    lostSend()
    vi.spyOn(authService, 'logout').mockRejectedValue(new Error('no answer'))
    await useAuthStore().logout()
    expect(Object.keys(sessionStorage).filter((k) => k.startsWith('tp.send.'))).toEqual([])
  })
})
