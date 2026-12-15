/**
 * V0685 85-PM (design 84-PM section 5): Settings is one level under the Menu: THIS DEVICE (notifications and pairing, the biometric lock,
 * language, opening Pocket first) and SECURITY (sealing the agent credentials, the security status). Everything else the old More page
 * held has ONE home elsewhere (the Menu, Needs you, the chat's gear, the Assistant), so it is not repeated here.
 * BASE (V0684 cut): the file was Pocket's More, with twenty-odd rows.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { ref } from 'vue'

const h = vi.hoisted(() => ({ get: vi.fn(), mode: vi.fn(), clear: vi.fn(), saved: { v: '' } }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: (...a: unknown[]) => h.get(...a), put: vi.fn(), post: vi.fn() } }))
vi.mock('@/composables/usePocketLock', () => ({
  usePocketLock: () => ({ enabled: ref(false), available: vi.fn().mockResolvedValue(true), disable: vi.fn(), enroll: vi.fn(),
    vaultInfo: () => ({ state: 'plain' }), sealCredentials: vi.fn(), sealCredentialsDeviceKey: vi.fn(), unsealCredentialsToPlain: vi.fn() }),
}))
vi.mock('@/services/agentCredentialsStore', () => ({ agentCredentialsStore: { getAllCredentials: () => ({ a: {}, b: {} }) } }))
vi.mock('@/services/uiMode', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  rememberUiMode: (m: string) => h.mode(m), clearUiMode: () => h.clear(), savedUiMode: () => h.saved.v,
}))

import PocketMore from './PocketMore.vue'

const link = { props: ['to'], template: '<a :href="to"><slot /></a>' }
const opts = { global: { stubs: { Icon: true, PocketFrame: true, RouterLink: link, 'router-link': link } } }

beforeEach(() => { h.get.mockReset().mockResolvedValue({ data: { mode: 'enforce' } }); h.mode.mockReset(); h.clear.mockReset(); h.saved.v = '' })

describe('what Settings holds', () => {
  it('has the two sections, This device and Security, and a way back to the Menu', async () => {
    const w = mount(PocketMore, opts)
    await flushPromises()
    const sects = w.findAll('.pm-sect').map((s) => s.text())
    expect(sects).toEqual(['This device', 'Security'])
    expect(w.find('[data-testid="pm-back"]').attributes('href')).toBe('/pocket/menu')
    expect(w.find('h1').text()).toBe('Settings')
  })

  it('This device: devices and alerts, the biometric lock, language, open Pocket first', async () => {
    const w = mount(PocketMore, opts)
    await flushPromises()
    const text = w.text()
    for (const row of ['Devices & alerts', 'Biometric lock', 'Language', 'Open Pocket first']) expect(text).toContain(row)
    expect(w.find('[data-testid="pm-language"]').exists()).toBe(true)
    expect(w.find('[data-testid="pm-pocket-default"]').exists()).toBe(true)
  })

  it('Security: seal the agent credentials (with how many are unencrypted) and the IRONKEY status', async () => {
    const w = mount(PocketMore, opts)
    await flushPromises()
    expect(w.find('[data-testid="pm-seal"]').text()).toContain('Seal agent credentials')
    expect(w.find('[data-testid="pm-seal"]').text()).toContain('2')
    expect(w.find('[data-testid="pm-security-status"]').text()).toContain('IRONKEY enforce')
  })

  it('says so when the IRONKEY status cannot be read (not a blank, not "off")', async () => {
    h.get.mockRejectedValue(new Error('502'))
    const w = mount(PocketMore, opts)
    await flushPromises()
    expect(w.find('[data-testid="pm-security-status"]').text()).toContain('IRONKEY status unreachable')
  })
})

describe('what moved out has one home elsewhere and is not repeated here', () => {
  it.each([
    'Approvals', 'Notification history', 'Contact support', 'App tour', 'Sign out', 'Emergency', 'Advanced mode', 'Full console', 'Assistant',
    'Use Claude', 'Your handle', 'Pulse', 'Away mode', 'Organizations', 'Activity', 'Desk', 'Microphone', 'Adopt an agent', 'Import agent credentials',
  ])('no "%s" row', async (word) => {
    const w = mount(PocketMore, opts)
    await flushPromises()
    // the rows are the two groups; the footer line that points at where things went names some of them on purpose
    expect(w.findAll('.pm-group').map((g) => g.text()).join(' ')).not.toContain(word)
  })

  it('the voice settings and the chat settings are not mounted here', async () => {
    const w = mount(PocketMore, { global: { stubs: { ...opts.global.stubs, VoiceSettings: true, ChatYouSettings: true } } })
    await flushPromises()
    expect(w.findComponent({ name: 'VoiceSettings' }).exists()).toBe(false)
    expect(w.findComponent({ name: 'ChatYouSettings' }).exists()).toBe(false)
  })
})

describe('Open Pocket first', () => {
  it('is the one thing that records Pocket as the default, and turning it off clears it', async () => {
    const w = mount(PocketMore, opts)
    await flushPromises()
    await w.find('[data-testid="pm-pocket-default"]').trigger('click')
    expect(h.mode).toHaveBeenCalledWith('pocket')
    h.saved.v = 'pocket'
    const on = mount(PocketMore, opts)
    await flushPromises()
    await on.find('[data-testid="pm-pocket-default"]').trigger('click')
    expect(h.clear).toHaveBeenCalled()
  })
})
