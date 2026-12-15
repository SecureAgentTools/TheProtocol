/**
 * V0685 85-PM (design 84-PM section 6): Customize menu. START FROM five presets, YOUR TAB BAR (a preview), YOUR TWO PLACES (up, down,
 * remove), ALSO AVAILABLE (add; closed when both are taken), Reset to Basic and Save. Home, Needs you and Menu never move. The choice is
 * saved to the account and, when the account cannot take it, kept on the phone with "Saved on this phone only". BASE: no editor.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn(), desk: null as any }))
vi.mock('@/services/api/client', () => ({
  default: { get: (...a: unknown[]) => h.get(...a), put: (...a: unknown[]) => h.put(...a) },
  apiClient: { get: (...a: unknown[]) => h.get(...a), put: (...a: unknown[]) => h.put(...a) },
}))
vi.mock('@/services/auth', () => ({ authService: { isAuthenticated: () => true } }))
vi.mock('@/composables/useRegistryConfig', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>()
  const { ref } = await import('vue')
  h.desk = ref(true)
  return { ...actual, useRegistryConfig: () => ({ cockpitDeskEnabled: h.desk }) }
})

import PocketCustomize from './PocketCustomize.vue'
import { _resetPocketMenu, usePocketMenu } from '@/composables/usePocketMenu'

const link = { props: ['to'], template: '<a :href="to"><slot /></a>' }
const stubs = { Icon: true, RouterLink: link, 'router-link': link }
const SAVED = { v: 1, places: ['market', 'chat'] }

async function editor(saved: unknown = null) {
  h.get.mockResolvedValue({ data: { value: saved } })
  const w = mount(PocketCustomize, { global: { stubs } })
  await flushPromises()
  return w
}
const bar = (w: Awaited<ReturnType<typeof editor>>) => w.findAll('[data-testid="pc-bar"] .pc-tab').map((x) => x.text()).join(' ')
const placeNames = (w: Awaited<ReturnType<typeof editor>>) => [1, 2].map((i) => w.find(`[data-testid="pc-place-${i}"] .pc-name`).exists() ? w.find(`[data-testid="pc-place-${i}"] .pc-name`).text() : null)
const t = (w: Awaited<ReturnType<typeof editor>>, id: string) => w.find(`[data-testid="${id}"]`)

beforeEach(() => {
  localStorage.clear(); _resetPocketMenu()
  h.get.mockReset(); h.put.mockReset().mockResolvedValue({ data: {} }); h.desk.value = true
})

describe('the editor starts from what is on the bar', () => {
  it('Basic: Chat in the first place, the second empty, Basic marked', async () => {
    const w = await editor()
    expect(placeNames(w)).toEqual(['Chat', null])
    expect(bar(w)).toBe('Home Needs you Chat Menu')
    expect(t(w, 'pc-preset-basic').attributes('aria-pressed')).toBe('true')
    expect(t(w, 'pc-save').attributes('disabled')).toBeDefined()
  })

  it('a saved choice is what it shows', async () => {
    const w = await editor(SAVED)
    expect(placeNames(w)).toEqual(['Market', 'Chat'])
    expect(t(w, 'pc-preset-trading').attributes('aria-pressed')).toBe('true')
  })
})

describe('the preview', () => {
  it('marks the three fixed tabs without a utility class (the word "fixed" is position: fixed in the console\'s own styles)', async () => {
    const w = await editor(SAVED)
    const tabs = w.findAll('[data-testid="pc-bar"] .pc-tab')
    expect(tabs.map((x) => x.classes().includes('pc-fixed'))).toEqual([true, true, false, false, true])
    for (const x of tabs) expect(x.classes()).not.toContain('fixed')
  })
})

describe('presets', () => {
  it.each([
    ['basic', 'Home Needs you Chat Menu'], ['trading', 'Home Needs you Market Chat Menu'], ['guild', 'Home Needs you Work Chat Menu'],
    ['agents', 'Home Needs you Agents Chat Menu'], ['org', 'Home Needs you Orgs Chat Menu'],
  ])('%s previews its bar', async (id, expected) => {
    const w = await editor(SAVED)
    await t(w, `pc-preset-${id}`).trigger('click')
    expect(bar(w)).toBe(expected)
  })

  it('five presets are offered, no more', async () => {
    const w = await editor()
    expect(w.findAll('[data-testid^="pc-preset-"]').length).toBe(5)
  })
})

describe('your two places', () => {
  it('add fills the first empty place; both add buttons close when both places are taken', async () => {
    const w = await editor()
    await t(w, 'pc-add-agents').trigger('click')
    expect(placeNames(w)).toEqual(['Chat', 'Agents'])
    expect(t(w, 'pc-add-work').attributes('disabled')).toBeDefined()
    expect(bar(w)).toBe('Home Needs you Chat Agents Menu')
  })

  it('a place on the bar is not offered to add again', async () => {
    const w = await editor()
    expect(t(w, 'pc-add-chat').exists()).toBe(false)
    expect(t(w, 'pc-add-market').exists()).toBe(true)
  })

  it('down and up swap the places; the first has no up and the second no down', async () => {
    const w = await editor(SAVED)
    expect(t(w, 'pc-up-1').attributes('disabled')).toBeDefined()
    expect(t(w, 'pc-down-2').attributes('disabled')).toBeDefined()
    await t(w, 'pc-down-1').trigger('click')
    expect(placeNames(w)).toEqual(['Chat', 'Market'])
    await t(w, 'pc-up-2').trigger('click')
    expect(placeNames(w)).toEqual(['Market', 'Chat'])
  })

  it('remove takes a place off the bar and the other keeps its tab; fewer is fine', async () => {
    const w = await editor(SAVED)
    await t(w, 'pc-remove-1').trigger('click')
    expect(placeNames(w)).toEqual(['Chat', null])
    await t(w, 'pc-remove-1').trigger('click')
    expect(placeNames(w)).toEqual([null, null])
    expect(bar(w)).toBe('Home Needs you Menu')
  })

  it('the three fixed tabs have no controls: only the two places carry up, down and remove', async () => {
    const w = await editor(SAVED)
    expect(w.findAll('[data-testid^="pc-remove-"]').length).toBe(2)
    expect(w.text()).not.toMatch(/remove home|remove menu/i)
  })

  it('the desk is not offered where the registry has none', async () => {
    h.desk.value = false
    const w = await editor()
    expect(t(w, 'pc-add-desk').exists()).toBe(false)
  })
})

describe('saving', () => {
  it('Save writes the places to the account and says so', async () => {
    const w = await editor()
    await t(w, 'pc-preset-guild').trigger('click')
    await t(w, 'pc-save').trigger('click')
    await flushPromises()
    expect(h.put).toHaveBeenCalledWith('/developers/me/prefs/pocket.menu', { value: { v: 1, places: ['work', 'chat'] } }, { expectedStatuses: [404] })
    expect(t(w, 'pc-status').text()).toBe('Saved to your account.')
    expect(usePocketMenu().choice.value.places).toEqual(['work', 'chat'])
  })

  it('an account that cannot take it: the phone keeps it and the page says "Saved on this phone only."', async () => {
    h.put.mockRejectedValue(new Error('503'))
    const w = await editor()
    await t(w, 'pc-preset-trading').trigger('click')
    await t(w, 'pc-save').trigger('click')
    await flushPromises()
    expect(t(w, 'pc-status').text()).toBe('Saved on this phone only.')
    expect(usePocketMenu().choice.value.places).toEqual(['market', 'chat'])
  })

  it('nothing is saved until Save (editing is a draft)', async () => {
    const w = await editor()
    await t(w, 'pc-preset-org').trigger('click')
    expect(h.put).not.toHaveBeenCalled()
    expect(usePocketMenu().choice.value.places).toEqual(['chat', null])
  })

  it('Reset to Basic is one tap: Basic is saved at once, with no Save after it', async () => {
    const w = await editor(SAVED)
    await t(w, 'pc-reset').trigger('click')
    await flushPromises()
    expect(h.put).toHaveBeenCalledWith('/developers/me/prefs/pocket.menu', { value: { v: 1, places: ['chat', null] } }, { expectedStatuses: [404] })
    expect(placeNames(w)).toEqual(['Chat', null])
    expect(t(w, 'pc-status').text()).toBe('Saved to your account.')
  })
})
