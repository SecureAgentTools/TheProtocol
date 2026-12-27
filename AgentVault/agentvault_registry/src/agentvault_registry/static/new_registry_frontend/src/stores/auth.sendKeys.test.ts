/** V0689 89-NT: signing out drops the send keys this tab kept; a session that only ends by itself keeps them, so the same send counts once. */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

vi.mock('./ui', () => ({ useUIStore: () => ({ showError: vi.fn(), showSuccess: vi.fn(), showInfo: vi.fn(), showWarning: vi.fn() }) }))
vi.mock('./globalReset', () => ({ globalReset: vi.fn() }))

import { authService } from '@/services/auth'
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

  it('go also when the server call fails', async () => {
    lostSend()
    vi.spyOn(authService, 'logout').mockRejectedValue(new Error('no answer'))
    await useAuthStore().logout()
    expect(Object.keys(sessionStorage).filter((k) => k.startsWith('tp.send.'))).toEqual([])
  })
})
