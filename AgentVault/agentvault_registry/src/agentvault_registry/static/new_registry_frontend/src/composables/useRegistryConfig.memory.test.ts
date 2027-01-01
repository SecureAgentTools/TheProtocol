/**
 * V0692 92-M4: the registry says `memory_mode`; the navigation and the route guard ask the flag `memory_enabled`, which is
 * true only where the mode is 'on'. A registry that does not say keeps the Memory pages closed.
 */
import { afterEach, describe, expect, it, vi } from 'vitest'

async function read(body: Record<string, unknown>) {
  vi.resetModules()
  vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, status: 200, json: async () => body })))
  const m = await import('./useRegistryConfig')
  return m.loadRegistryConfig()
}

describe('92-M4: the memory\'s flag', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('is true where the mode is on, and nowhere else', async () => {
    expect((await read({ memory_mode: 'on' })).memory_enabled).toBe(true)
    expect((await read({ memory_mode: 'off' })).memory_enabled).toBeUndefined()
    expect((await read({})).memory_enabled).toBeUndefined()
  })
})
