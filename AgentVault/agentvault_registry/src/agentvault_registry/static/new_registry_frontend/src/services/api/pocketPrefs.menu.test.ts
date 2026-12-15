/**
 * V0685 85-PM: the menu's pref key is new, so a registry that predates it answers 404 "Unknown pref key". The console must not put a
 * global "Not Found" notice over a working page for that (a console bundle can be copied into a registry ahead of its roll): the request
 * names 404 as an expected answer, the phone's copy stands, and a write says it was not taken. Every other key is asked as before.
 * BASE (V0684 cut): the key does not exist, so no request carried the option.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn() }))
vi.mock('./client', () => ({ default: { get: (...a: unknown[]) => h.get(...a), put: (...a: unknown[]) => h.put(...a) } }))
vi.mock('@/services/auth', () => ({ authService: { isAuthenticated: () => true } }))

import { getPref, putPref, readCachedPref } from './pocketPrefs'

const unknownKey = () => Object.assign(new Error('Not Found'), { response: { status: 404, data: { detail: "Unknown pref key 'pocket.menu'" } } })

beforeEach(() => { localStorage.clear(); h.get.mockReset(); h.put.mockReset() })

describe('pocket.menu against a registry that does not know the key', () => {
  it('a read names 404 as expected, and the phone\'s copy is the answer', async () => {
    localStorage.setItem('tp_pref_pocket.menu', JSON.stringify({ v: 1, places: ['market', null] }))
    h.get.mockRejectedValue(unknownKey())
    const r = await getPref('pocket.menu')
    expect(h.get).toHaveBeenCalledWith('/developers/me/prefs/pocket.menu', { expectedStatuses: [404] })
    expect(r).toEqual({ value: { v: 1, places: ['market', null] }, fromCache: true })
  })

  it('a write names 404 as expected, keeps the phone\'s copy and says the account did not take it', async () => {
    h.put.mockRejectedValue(unknownKey())
    const ok = await putPref('pocket.menu', { v: 1, places: ['work', 'chat'] })
    expect(h.put).toHaveBeenCalledWith('/developers/me/prefs/pocket.menu', { value: { v: 1, places: ['work', 'chat'] } }, { expectedStatuses: [404] })
    expect(ok).toBe(false)
    expect(readCachedPref('pocket.menu')).toEqual({ v: 1, places: ['work', 'chat'] })
  })

  it('the control: the other keys are asked as before (a 404 there is still worth the notice)', async () => {
    h.get.mockResolvedValue({ data: { value: { starred: [] } } })
    h.put.mockResolvedValue({ data: {} })
    await getPref('pocket.watchlist')
    await putPref('pocket.watchlist', { starred: [] })
    expect(h.get).toHaveBeenCalledWith('/developers/me/prefs/pocket.watchlist', {})
    expect(h.put).toHaveBeenCalledWith('/developers/me/prefs/pocket.watchlist', { value: { starred: [] } }, {})
  })

  it('a registry that knows the key: the account\'s value is the answer and is kept on the phone', async () => {
    h.get.mockResolvedValue({ data: { value: { v: 1, places: ['agents', 'chat'] } } })
    const r = await getPref('pocket.menu')
    expect(r).toEqual({ value: { v: 1, places: ['agents', 'chat'] }, fromCache: false })
    expect(readCachedPref('pocket.menu')).toEqual({ v: 1, places: ['agents', 'chat'] })
  })
})
