import { describe, it, expect, vi, beforeEach } from 'vitest'
import { ref, nextTick } from 'vue'

/**
 * V0685 85-PM: the person's tab bar choice. The bar shows at once from the phone's own copy; the account's value wins when it answers;
 * a save the account cannot take is kept on the phone and said so; a saved choice the app cannot use falls back to Basic and says so
 * ONCE. Only a copy marked "this phone only" outranks an account that holds nothing (a copy left by someone else is not this account's).
 */
const h = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn(), desk: { value: false } as { value: boolean } }))
vi.mock('@/services/api/client', () => ({ default: { get: h.get, put: h.put }, apiClient: { get: h.get, put: h.put } }))
vi.mock('@/services/auth', () => ({ authService: { isAuthenticated: () => true } }))
vi.mock('@/composables/useRegistryConfig', async () => {
  const { ref } = await import('vue')
  const cockpitDeskEnabled = ref(false)
  h.desk = cockpitDeskEnabled
  return { useRegistryConfig: () => ({ cockpitDeskEnabled }) }
})

import { usePocketMenu, _resetPocketMenu } from './usePocketMenu'
import { BASIC_CHOICE, choiceOfPreset } from '@/services/pocket/pocketMenu'

const LS = 'tp_pref_pocket.menu'
const places = () => usePocketMenu().choice.value.places

beforeEach(() => {
  localStorage.clear(); _resetPocketMenu()
  h.get.mockReset().mockResolvedValue({ data: { value: null } })
  h.put.mockReset().mockResolvedValue({ data: {} })
  h.desk.value = false
})

describe('the bar before and after the account answers', () => {
  it('starts as Basic with nothing saved anywhere, and asks nothing of the person', async () => {
    const m = usePocketMenu()
    await m.load()
    expect(m.choice.value).toEqual(BASIC_CHOICE)
    expect(m.repairNote.value).toBe('')
    expect(m.savedOn.value).toBe('')
    expect(m.bar.value.map((x) => x.id)).toEqual(['home', 'needs', 'chat', 'menu'])
  })

  it('shows the phone\'s copy at once, before the account answers (and with no network)', async () => {
    localStorage.setItem(LS, JSON.stringify({ v: 1, places: ['market', 'chat'] }))
    h.get.mockReturnValue(new Promise(() => { /* never answers */ }))
    const m = usePocketMenu()
    void m.load()
    expect(m.choice.value.places).toEqual(['market', 'chat'])
  })

  it('the account wins when it answers', async () => {
    localStorage.setItem(LS, JSON.stringify({ v: 1, places: ['market', 'chat'] }))
    h.get.mockResolvedValue({ data: { value: { v: 1, places: ['agents', 'work'] } } })
    const m = usePocketMenu()
    await m.load()
    expect(m.choice.value.places).toEqual(['agents', 'work'])
    expect(m.savedOn.value).toBe('saved')
  })

  it('an account that cannot be read leaves the phone\'s copy', async () => {
    localStorage.setItem(LS, JSON.stringify({ v: 1, places: ['market', 'chat'] }))
    h.get.mockRejectedValue(new Error('502'))
    const m = usePocketMenu()
    await m.load()
    expect(m.choice.value.places).toEqual(['market', 'chat'])
  })

  it('loads once for every caller (the shell, the Menu and the editor share one read)', async () => {
    const a = usePocketMenu(); const b = usePocketMenu()
    await Promise.all([a.load(), b.load(), a.load()])
    expect(h.get).toHaveBeenCalledTimes(1)
    await a.load(true)
    expect(h.get).toHaveBeenCalledTimes(2)
  })
})

describe('saving', () => {
  it('the bar follows at once, the account is written with the places (not a preset name)', async () => {
    const m = usePocketMenu()
    const done = m.save(choiceOfPreset('guild'))
    expect(m.choice.value.places).toEqual(['work', 'chat'])
    expect(await done).toBe(true)
    expect(h.put).toHaveBeenCalledWith('/developers/me/prefs/pocket.menu', { value: { v: 1, places: ['work', 'chat'] } }, { expectedStatuses: [404] })
    expect(m.savedOn.value).toBe('saved')
  })

  it('a save the account refuses is kept on the phone and says so', async () => {
    h.put.mockRejectedValue(new Error('503'))
    const m = usePocketMenu()
    expect(await m.save(choiceOfPreset('trading'))).toBe(false)
    expect(m.savedOn.value).toBe('device')
    expect(m.choice.value.places).toEqual(['market', 'chat'])
    expect(JSON.parse(localStorage.getItem(LS)!)).toEqual({ v: 1, places: ['market', 'chat'] })
  })

  it('a phone-only choice stands after a reload while the account holds nothing', async () => {
    h.put.mockRejectedValue(new Error('503'))
    await usePocketMenu().save(choiceOfPreset('trading'))
    _resetPocketMenu()
    const m = usePocketMenu()
    await m.load()
    expect(m.choice.value.places).toEqual(['market', 'chat'])
    expect(m.savedOn.value).toBe('device')
  })

  it('a copy nobody marked phone-only is not this account\'s choice: an account with nothing is Basic (someone else used this phone)', async () => {
    localStorage.setItem(LS, JSON.stringify({ v: 1, places: ['market', 'chat'] }))
    const m = usePocketMenu()
    await m.load()
    expect(m.choice.value).toEqual(BASIC_CHOICE)
    expect(m.savedOn.value).toBe('')
  })

  it('a later save that the account takes clears the phone-only mark', async () => {
    h.put.mockRejectedValueOnce(new Error('503'))
    const m = usePocketMenu()
    await m.save(choiceOfPreset('trading'))
    await m.save(choiceOfPreset('org'))
    _resetPocketMenu()
    const n = usePocketMenu()
    await n.load()
    expect(n.choice.value).toEqual(BASIC_CHOICE)
  })

  it('reset to Basic saves Basic in one call', async () => {
    const m = usePocketMenu()
    await m.save(choiceOfPreset('trading'))
    await m.reset()
    expect(m.choice.value).toEqual(BASIC_CHOICE)
    expect(h.put).toHaveBeenLastCalledWith('/developers/me/prefs/pocket.menu', { value: { v: 1, places: ['chat', null] } }, { expectedStatuses: [404] })
  })
})

describe('a saved choice the app cannot use', () => {
  it('falls back to Basic and says so once, not on every visit', async () => {
    h.get.mockResolvedValue({ data: { value: { v: 9, places: ['market', 'chat'] } } })
    const m = usePocketMenu()
    await m.load()
    expect(m.choice.value).toEqual(BASIC_CHOICE)
    expect(m.repairNote.value).toBe('format')
    m.clearRepairNote()
    _resetPocketMenu()
    const again = usePocketMenu()
    await again.load()
    expect(again.repairNote.value, 'said already for this value').toBe('')
    expect(again.choice.value).toEqual(BASIC_CHOICE)
  })

  it('a different unusable value is said again', async () => {
    h.get.mockResolvedValue({ data: { value: { v: 9, places: ['market', 'chat'] } } })
    await usePocketMenu().load()
    _resetPocketMenu()
    h.get.mockResolvedValue({ data: { value: { v: 8, places: [] } } })
    const m = usePocketMenu()
    await m.load()
    expect(m.repairNote.value).toBe('format')
  })

  it('a place this registry does not offer goes back to Basic\'s place, and the Menu lists it nowhere', async () => {
    h.get.mockResolvedValue({ data: { value: { v: 1, places: ['desk', 'market'] } } })
    const m = usePocketMenu()
    await m.load()
    expect(m.choice.value.places).toEqual(['chat', 'market'])
    expect(m.repairNote.value).toBe('place')
    expect(m.goTo.value.map((x) => x.id)).not.toContain('desk')
  })

  it('the desk becomes offered after the first read: the saved desk place is read again against what is offered now', async () => {
    h.get.mockResolvedValue({ data: { value: { v: 1, places: ['desk', 'chat'] } } })
    const m = usePocketMenu()
    await m.load()
    // desk is not offered: its spot goes back to Basic's (Chat), which the other spot already holds, so the first spot is empty
    expect(m.choice.value.places).toEqual([null, 'chat'])
    h.desk.value = true
    await nextTick()
    expect(m.choice.value.places).toEqual(['desk', 'chat'])
  })
})
