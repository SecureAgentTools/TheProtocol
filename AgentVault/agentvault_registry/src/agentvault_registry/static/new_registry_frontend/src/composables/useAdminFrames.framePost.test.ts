import { describe, it, expect, vi, beforeEach } from 'vitest'
import { computed, ref } from 'vue'

/**
 * V0683 83-TR: the reads that take a body (the outflow walk, the made-whole verdict) go to this registry, or to another
 * frame's own registry with the session held there; never through the relay, which carries GETs only. A walk names
 * frames by trust domain: the console finds the session for one, and says when it holds none.
 */
const h = vi.hoisted(() => ({
  localPost: vi.fn(),
  betaPost: vi.fn(),
  clients: {} as Record<string, any>,
  connected: [] as string[],
}))
vi.mock('@/services/api/client', () => ({ apiClient: { get: vi.fn(), post: h.localPost } }))
vi.mock('@/services/api/peer', () => ({ peerGet: vi.fn() }))
vi.mock('@/stores/sessions', () => ({
  useSessionHub: () => ({
    get connectedKeys() { return h.connected },
    registryClient: (k: string) => h.clients[k] ?? null,
    adminTokenFor: (k: string) => (k === 'gamma' ? 'relay-token' : null),
  }),
}))
vi.mock('@/composables/useFrames', () => ({
  useFrames: () => ({ localFrame: ref(null), localFrameKey: ref('alpha'), localRegistryName: ref('Alpha'), localCurrency: ref('SBXA') }),
}))
const ENTRIES = [
  { key: 'alpha', name: 'alpha', display_name: 'Alpha', trust_domain: 'alpha.test', role: 'frame', public_url: 'https://alpha.test' },
  { key: 'beta', name: 'beta', display_name: 'Beta', trust_domain: 'beta.test', role: 'frame', public_url: 'https://beta.test' },
  { key: 'gamma', name: 'gamma', display_name: 'Gamma', trust_domain: 'gamma.test', role: 'frame', public_url: 'https://gamma.test' },
  { key: 'opa', name: 'opa', display_name: 'Op A', trust_domain: 'op-a.test', role: 'operator', parent: 'alpha', public_url: null },
]
vi.mock('@/composables/useFrameManifest', () => ({
  loadFrameManifest: vi.fn(),
  useFrameManifest: () => ({
    manifest: computed(() => ({ self: ENTRIES[0], peers: ENTRIES.slice(1) })),
    self: computed(() => ENTRIES[0]),
    frames: computed(() => ENTRIES.filter((e) => e.role === 'frame')),
    byKey: (k: string) => ENTRIES.find((e) => e.key === k) ?? null,
    byTrustDomain: (t: string) => ENTRIES.find((e) => e.trust_domain === t) ?? null,
  }),
}))

import { FrameNotConnectedError, useAdminFrames } from './useAdminFrames'

describe('frame-routed POST and the frame a walk names', () => {
  beforeEach(() => {
    h.localPost.mockReset().mockResolvedValue({ data: { here: 'alpha' } })
    h.betaPost.mockReset().mockResolvedValue({ data: { here: 'beta' } })
    h.clients = { beta: { post: h.betaPost } }
    h.connected = ['beta', 'gamma', 'alpha', 'opa']
  })

  it('posts to this registry, or to the other frame directly with its session', async () => {
    const f = useAdminFrames()
    expect(await f.framePost('local', 'admin/forensics/outflow', { a: 1 })).toEqual({ here: 'alpha' })
    expect(h.localPost).toHaveBeenCalledWith('/admin/forensics/outflow', { a: 1 })
    expect(await f.framePost('beta', '/admin/forensics/outflow', { a: 2 })).toEqual({ here: 'beta' })
    expect(h.betaPost).toHaveBeenCalledWith('/admin/forensics/outflow', { a: 2 })
  })

  it('a frame reached only through the relay, or not at all, is not connected for a POST', async () => {
    const f = useAdminFrames()
    await expect(f.framePost('gamma', 'admin/forensics/outflow', {})).rejects.toBeInstanceOf(FrameNotConnectedError)
    await expect(f.framePost('delta', 'admin/forensics/outflow', {})).rejects.toBeInstanceOf(FrameNotConnectedError)
    expect(h.localPost).not.toHaveBeenCalled()
  })

  it('finds a frame by trust domain, name or host, and says whether this console can ask it', () => {
    const f = useAdminFrames()
    expect(f.frameFor('alpha.test')).toEqual({ key: 'local', label: 'Alpha', isLocal: true, connected: true, frame: 'alpha.test' })
    expect(f.frameFor('BETA.test')).toEqual({ key: 'beta', label: 'Beta', isLocal: false, connected: true, frame: 'beta.test' })
    expect(f.frameFor('gamma')).toEqual({ key: 'gamma', label: 'Gamma', isLocal: false, connected: false, frame: 'gamma.test' })
    expect(f.frameFor('op-a.test')?.key).toBe('opa')
    expect(f.frameFor('nowhere.test')).toBeNull()
    expect(f.frameFor('')).toBeNull()
  })

  it('lists the sessions held directly, the local one left out', () => {
    expect(useAdminFrames().sessionFrames().map((s) => [s.key, s.frame])).toEqual([['beta', 'beta.test']])
  })
})
