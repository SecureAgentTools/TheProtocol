/** V0689 89-LI: signing out drops the lines typed and not sent; a session that only ends by itself keeps them for its account. */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

vi.mock('./ui', () => ({ useUIStore: () => ({ showError: vi.fn(), showSuccess: vi.fn(), showInfo: vi.fn(), showWarning: vi.fn() }) }))
vi.mock('./globalReset', () => ({ globalReset: vi.fn() }))

import { authService } from '@/services/auth'
import { queueLine, readDraft, readQueue, writeDraft } from '@/services/chat/typedLines'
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

function typedAndNotSent() {
  writeDraft('dev:6', 'you', 'room-a', 'a line')
  queueLine({ account: 'dev:6', sender: 'you', conversationId: 'room-a', payload: { kind: 'text', body: 'waiting', client_ref: 'c1' } })
  sessionStorage.setItem('ourchat.assistAsks.room-a', '[{"ref":"r","prompt":"asked"}]')
  localStorage.setItem('ourchat.speakAs.room-a', 'did:x:a')
}

describe('the lines typed and not sent', () => {
  it('go when the person signs out, and whoever signs in next finds nothing', async () => {
    typedAndNotSent()
    await useAuthStore().logout()
    expect(readDraft('dev:6', 'you', 'room-a')).toBe('')
    expect(readQueue()).toEqual([])
    expect(sessionStorage.getItem('ourchat.assistAsks.room-a')).toBeNull()
    expect(localStorage.getItem('ourchat.speakAs.room-a')).toBe('did:x:a')          // a choice, not a typed line
  })

  it('stay for their account when a session only ends by itself', async () => {
    typedAndNotSent()
    await useAuthStore().endLocalSession('the stored session expired')
    expect(readDraft('dev:6', 'you', 'room-a')).toBe('a line')
    expect(readQueue()).toHaveLength(1)
  })
})
