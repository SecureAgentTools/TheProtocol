/**
 * V0681 80-F1: a step behind a registry switch is skipped where the frame has it off, the way the person was going, and shown where
 * it is on (stepFlags.ts, tourStore._enterStep). The token economics tour named the fiat on-ramp on Gallery, where it is off. The tour
 * here is a stand-in (centred steps, no anchors), so the engine's rule is what is measured; the frame's config is a stand-in too.
 * RED before: the store had no step switch, so the fiat step showed on every frame.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

const h = vi.hoisted(() => ({ cfg: {} as Record<string, unknown> }))
vi.mock('@/router', () => ({
  default: { push: vi.fn(async () => {}), replace: vi.fn(async () => {}), currentRoute: { value: { path: '/tutorials', fullPath: '/tutorials', query: {} } } },
}))
vi.mock('@/composables/useRegistryConfig', async (orig) => ({
  ...(await orig<typeof import('@/composables/useRegistryConfig')>()),
  registryConfigWithin: vi.fn(async () => h.cfg),
}))
vi.mock('./tourRegistry', () => ({
  getTour: (id: string) => id !== 'flagged' ? undefined : {
    id: 'flagged', title: 't', subtitle: 's', icon: 'mdi:school', accent: '#fff', estMinutes: 1,
    steps: [
      { id: 'before', title: 'b', body: 'b', placement: 'center' },
      { id: 'fiat', title: 'f', body: 'f', placement: 'center', requiresRegistryFlag: 'fiat_onramp_enabled' },
      { id: 'after', title: 'a', body: 'a', placement: 'center' },
    ],
  },
}))

import { useGuidedTourStore } from './tourStore'
import { STEP_FLAG_DEFAULT_ON, stepOffered } from './stepFlags'

const settle = () => new Promise((r) => setTimeout(r, 0))
async function walk(cfg: Record<string, unknown>) {
  h.cfg = cfg
  setActivePinia(createPinia())
  const s = useGuidedTourStore()
  await s.start('flagged')
  await s.next(); await settle(); await settle()
  const forward = s.currentStep?.id
  await s.back(); await settle(); await settle()
  const backward = s.currentStep?.id
  return { forward, backward }
}

describe('a step behind a registry switch (80-F1)', () => {
  beforeEach(() => { localStorage.clear() })

  it('where the frame has it off, Next and Back pass over it', async () => {
    expect(await walk({ fiat_onramp_enabled: false })).toEqual({ forward: 'after', backward: 'before' })
  })

  it('where the frame has it on, the step shows', async () => {
    expect((await walk({ fiat_onramp_enabled: true })).forward).toBe('fiat')
  })

  it('a config that states nothing keeps the switch\'s default (the euro lane off)', async () => {
    expect(STEP_FLAG_DEFAULT_ON.fiat_onramp_enabled).toBe(false)
    expect((await walk({})).forward).toBe('after')
  })

  it('the rule: a step naming no switch is always offered', () => {
    expect(stepOffered({}, { fiat_onramp_enabled: false })).toBe(true)
    expect(stepOffered({ requiresRegistryFlag: 'fiat_onramp_enabled' }, { fiat_onramp_enabled: true })).toBe(true)
    expect(stepOffered({ requiresRegistryFlag: 'fiat_onramp_enabled' }, null)).toBe(false)
  })
})
