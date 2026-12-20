/**
 * V0687 87-FP B5: what the console reads when it starts is not held for as long as the page lives.
 *
 * BASE (6b7221f3d): the legal config and the registry's config were read once and kept for the life of the page (the legal config
 * returned its copy at once for ever; the registry's config kept a read that answered for ever), so a page that lives for weeks (an
 * installed app is not reloaded) showed an answer the registry left long ago. Each test marked BASE fails there.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { defineComponent, h as vh } from 'vue'

const MIN = 60_000
const answers = { legal: { tos_version: '2.5' } as any, registry: { staking_enabled: false } as any }
let calls: { url: string; init: any }[] = []
let failNext = false

function stubFetch() {
  calls = []
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: any) => {
    calls.push({ url, init })
    if (failNext) { failNext = false; return { ok: false, status: 500, json: async () => ({}) } }
    const body = url.includes('legal/config') ? answers.legal : answers.registry
    return { ok: true, status: 200, json: async () => structuredClone(body) }
  }))
}
const legalReads = () => calls.filter((c) => c.url.includes('legal/config')).length
const registryReads = () => calls.filter((c) => c.url.includes('registry-config')).length

beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(new Date('2026-12-19T12:00:00Z'))
  vi.resetModules()
  failNext = false
  answers.legal = { tos_version: '2.5' }
  answers.registry = { staking_enabled: false }
  stubFetch()
})
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals() })

describe('the legal config', () => {
  it('is read once while it is young, and again when it is older than ten minutes (BASE: once, for the life of the page)', async () => {
    const { loadLegalConfig } = await import('./config')
    expect((await loadLegalConfig())?.tos_version).toBe('2.5')
    vi.setSystemTime(Date.now() + 9 * MIN)
    await loadLegalConfig()
    expect(legalReads()).toBe(1)
    answers.legal = { tos_version: '2.7' }                         // the registry moved on while the page lived
    vi.setSystemTime(Date.now() + 2 * MIN)
    expect((await loadLegalConfig())?.tos_version).toBe('2.7')
    expect(legalReads()).toBe(2)
  })

  it('a component that uses it after the copy aged starts the new read, and the old copy stays shown until it answers', async () => {
    const { loadLegalConfig, useLegalConfig } = await import('./config')
    await loadLegalConfig()
    vi.setSystemTime(Date.now() + 40 * 24 * 60 * MIN)              // a page that lived for forty days
    answers.legal = { tos_version: '2.9' }
    const { config } = useLegalConfig()
    expect(config.value?.tos_version, 'the old copy is on the screen meanwhile').toBe('2.5')
    await vi.runAllTimersAsync()
    expect(legalReads()).toBe(2)
    expect(config.value?.tos_version).toBe('2.9')
  })

  it('a re-read that fails leaves the copy there (a failed read does not take a good one away)', async () => {
    const { loadLegalConfig, useLegalConfig } = await import('./config')
    await loadLegalConfig()
    vi.setSystemTime(Date.now() + 30 * MIN)
    failNext = true
    const { config } = useLegalConfig()
    await vi.advanceTimersByTimeAsync(10)
    expect(config.value?.tos_version).toBe('2.5')
  })

  it('a re-read that fails keeps the state \'loaded\' while a copy is held, and the retry reads again (BASE: \'failed\' over a page that has its data)', async () => {
    const { loadLegalConfig, useLegalConfig } = await import('./config')
    await loadLegalConfig()
    vi.setSystemTime(Date.now() + 30 * MIN)
    failNext = true                                              // a 500: a registry restarting, a phone that woke up without a network
    answers.legal = { tos_version: '2.9' }
    const { config, state } = useLegalConfig()
    await vi.advanceTimersByTimeAsync(10)
    expect(legalReads()).toBe(2)
    expect(state.value, 'the page has its data: nothing tells it the data is gone').toBe('loaded')
    expect(config.value?.tos_version).toBe('2.5')
    await vi.advanceTimersByTimeAsync(5 * 60_000)                // the backoff's own retry
    expect(legalReads(), 'the retry ran').toBeGreaterThanOrEqual(3)
    expect(config.value?.tos_version).toBe('2.9')
    expect(state.value).toBe('loaded')
  })

  it('the same when the read gets no answer at all (the network is down for a moment)', async () => {
    const { loadLegalConfig, useLegalConfig } = await import('./config')
    await loadLegalConfig()
    vi.setSystemTime(Date.now() + 30 * MIN)
    vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('Failed to fetch') }))
    const { config, state } = useLegalConfig()
    await vi.advanceTimersByTimeAsync(10)
    expect(state.value).toBe('loaded')
    expect(config.value?.tos_version).toBe('2.5')
  })

  it('control: a first read that fails, with no copy held, is still \'failed\' (the provider details cannot be shown, and the page says so)', async () => {
    failNext = true
    const { useLegalConfig } = await import('./config')
    const { config, state } = useLegalConfig()
    await vi.advanceTimersByTimeAsync(10)
    expect(config.value).toBeNull()
    expect(state.value).toBe('failed')
  })

  it('every read asks the registry, never a stored copy (control: it always did)', async () => {
    const { loadLegalConfig } = await import('./config')
    await loadLegalConfig(true)
    expect(calls[0].init.cache).toBe('no-store')
  })

  it('a forced read starts its own while an older read is still in flight, and the page ends with the newer answer', async () => {
    // the first read is held open (an old answer on the way); the refusal's re-read is forced meanwhile
    const release: Array<() => void> = []
    let n = 0
    vi.stubGlobal('fetch', vi.fn(async (url: string, init: any) => {
      calls.push({ url, init })
      const mine = ++n
      if (mine === 1) await new Promise<void>((r) => release.push(r))
      return { ok: true, status: 200, json: async () => ({ tos_version: mine === 1 ? '2.5' : '2.9' }) }
    }))
    const { loadLegalConfig } = await import('./config')
    const first = loadLegalConfig()
    const forced = loadLegalConfig(true)
    expect(legalReads(), 'the forced read did not join the one in flight').toBe(2)
    expect((await forced)?.tos_version).toBe('2.9')
    release[0]()
    await first
    expect((await loadLegalConfig())?.tos_version, 'the page keeps an answer that is not older than the forced one').toBe('2.9')
  })
})

describe('the registry\'s config', () => {
  it('is read again for the next caller once its answer is older than ten minutes (BASE: an answer, once read, was kept for ever)', async () => {
    const { loadRegistryConfig } = await import('@/composables/useRegistryConfig')
    await loadRegistryConfig()
    vi.setSystemTime(Date.now() + 5 * MIN)
    await loadRegistryConfig()
    expect(registryReads()).toBe(1)
    answers.registry = { staking_enabled: true }
    vi.setSystemTime(Date.now() + 6 * MIN)
    const cfg = await loadRegistryConfig()
    expect(registryReads()).toBe(2)
    expect(cfg.staking_enabled).toBe(true)
  })

  it('a re-read that fails keeps the answer that was read before (control)', async () => {
    const { loadRegistryConfig } = await import('@/composables/useRegistryConfig')
    await loadRegistryConfig()
    vi.setSystemTime(Date.now() + 30 * MIN)
    failNext = true
    const cfg = await loadRegistryConfig()
    expect(cfg.staking_enabled).toBe(false)
  })

  it('asks the registry, never a stored copy (control)', async () => {
    const { loadRegistryConfig } = await import('@/composables/useRegistryConfig')
    await loadRegistryConfig()
    expect(calls[0].init.cache).toBe('no-store')
  })
})

describe('the page shown again', () => {
  async function mountIt(authed = true) {
    const refresh = vi.fn().mockResolvedValue(true)
    vi.doMock('@/stores/auth', () => ({ useAuthStore: () => ({ isAuthenticated: authed, refreshProfile: refresh }) }))
    const { useStartReadsFresh } = await import('@/composables/useStartReadsFresh')
    const { loadLegalConfig } = await import('./config')
    const { loadRegistryConfig } = await import('@/composables/useRegistryConfig')
    await loadLegalConfig(); await loadRegistryConfig()
    calls.length = 0
    const w = mount(defineComponent({ setup() { useStartReadsFresh(); return () => vh('div') } }))
    return { w, refresh }
  }
  const hide = () => { Object.defineProperty(document, 'hidden', { configurable: true, get: () => true }); document.dispatchEvent(new Event('visibilitychange')) }
  const show = () => { Object.defineProperty(document, 'hidden', { configurable: true, get: () => false }); document.dispatchEvent(new Event('visibilitychange')) }

  it('after a long absence both reads and the profile are read again (BASE: nothing was)', async () => {
    const { w, refresh } = await mountIt()
    hide(); vi.setSystemTime(Date.now() + 3 * 24 * 60 * MIN); show()
    await vi.advanceTimersByTimeAsync(10)
    expect(legalReads()).toBe(1); expect(registryReads()).toBe(1)
    expect(refresh).toHaveBeenCalledTimes(1)
    w.unmount()
  })

  it('after a short absence nothing is read (the copies are young)', async () => {
    const { w, refresh } = await mountIt()
    hide(); vi.setSystemTime(Date.now() + 2 * MIN); show()
    await vi.advanceTimersByTimeAsync(10)
    expect(legalReads()).toBe(0); expect(registryReads()).toBe(0); expect(refresh).not.toHaveBeenCalled()
    w.unmount()
  })

  it('a page restored from the browser\'s page cache reads again, its age being unknown', async () => {
    const { w, refresh } = await mountIt()
    vi.setSystemTime(Date.now() + 11 * MIN)
    const ev = new Event('pageshow') as any; ev.persisted = true
    window.dispatchEvent(ev)
    await vi.advanceTimersByTimeAsync(10)
    expect(legalReads()).toBe(1); expect(registryReads()).toBe(1); expect(refresh).toHaveBeenCalledTimes(1)
    w.unmount()
  })

  it('a signed-out visitor\'s page does not read a profile', async () => {
    const { w, refresh } = await mountIt(false)
    hide(); vi.setSystemTime(Date.now() + 3 * 24 * 60 * MIN); show()
    await vi.advanceTimersByTimeAsync(10)
    expect(refresh).not.toHaveBeenCalled()
    w.unmount()
  })

  it('stops listening when the app goes (no listener is left behind)', async () => {
    const { w, refresh } = await mountIt()
    w.unmount()
    hide(); vi.setSystemTime(Date.now() + 3 * 24 * 60 * MIN); show()
    await vi.advanceTimersByTimeAsync(10)
    expect(refresh).not.toHaveBeenCalled()
  })
})
