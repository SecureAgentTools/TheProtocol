/**
 * V0683 83-DX: the store restores no session on a page a person opens from a mail without one (services/sessionFreePages):
 * a tab whose session the remover revoked keeps the link page; nothing is refreshed or asked of the server for it.
 * Control: on any other page the stored session is restored at once, as before.
 * BASE (a089184e7): the session was restored on the link page too.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

const ui = vi.hoisted(() => ({ showError: vi.fn(), showSuccess: vi.fn(), showInfo: vi.fn(), showWarning: vi.fn() }))
vi.mock('./ui', () => ({ useUIStore: () => ui }))
vi.mock('./globalReset', () => ({ globalReset: vi.fn() }))

import { apiClient } from '@/services/api/client'
import { authService } from '@/services/auth'
import { useAuthStore } from './auth'

const b64 = (o: unknown) => btoa(JSON.stringify(o)).replace(/=+$/, '').replace(/\+/g, '-').replace(/\//g, '_')
const JWT = `${b64({ alg: 'HS256', typ: 'JWT' })}.${b64({ sub: '7', exp: Math.floor(Date.now() / 1000) + 3600 })}.sig`
const settle = async () => { for (let i = 0; i < 10; i++) await new Promise((r) => setTimeout(r, 0)) }

beforeEach(() => {
  localStorage.clear(); sessionStorage.clear()
  vi.spyOn(authService, 'getAccessToken').mockReturnValue(JWT)
  vi.spyOn(authService, 'getRefreshToken').mockReturnValue('refresh-token')
  vi.spyOn(authService, 'refreshAccessToken').mockResolvedValue({ access_token: JWT } as any)
  vi.spyOn(authService, 'scheduleTokenRefresh').mockImplementation(() => {})
  vi.spyOn(apiClient, 'get').mockImplementation(async (url: string) =>
    ({ data: String(url).includes('agents') ? [] : { id: 7, email: 'a@example.test' } }) as any)
  vi.spyOn(apiClient, 'post').mockResolvedValue({ data: {} } as any)
})
afterEach(() => { vi.restoreAllMocks(); window.location.hash = '' })

describe('the session restore at the store\'s creation', () => {
  it('on the link page restores nothing and asks the server nothing', async () => {
    window.location.hash = '#/device-removal/cancel'
    setActivePinia(createPinia())
    const auth = useAuthStore()
    await settle()
    expect(auth.token, 'no session restored').toBeNull()
    expect(authService.refreshAccessToken).not.toHaveBeenCalled()
    expect(apiClient.get).not.toHaveBeenCalled()
  })

  it('control: on any other page the stored session is restored at once', async () => {
    window.location.hash = '#/mission-control'
    setActivePinia(createPinia())
    const auth = useAuthStore()
    await settle()
    expect(auth.token).toBe(JWT)
  })
})
