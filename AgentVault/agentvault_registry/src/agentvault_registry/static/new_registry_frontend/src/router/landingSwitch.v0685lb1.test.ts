import { beforeEach, describe, expect, it, vi } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

// V0685 85-LB1: the root route shows the story landing page only where the frame's public registry-config says
// landing_page: story. Every other answer, an older registry that states none, and a read that fails show the classic
// page. RED on 43a92ea8f: the root route imported the classic page alone, whatever the frame stated.

const cfg = vi.hoisted(() => ({ answer: undefined as unknown, fail: false, asked: [] as Array<number | undefined> }))
vi.mock('@/composables/useRegistryConfig', async (orig) => ({
  ...(await orig<typeof import('@/composables/useRegistryConfig')>()),
  registryConfigWithin: vi.fn(async (ms?: number) => {
    cfg.asked.push(ms)
    if (cfg.fail) throw new Error('the registry did not answer')
    return cfg.answer
  }),
}))
vi.mock('@/views/LandingPage.vue', () => ({ default: { name: 'ClassicLanding', render: () => null } }))
vi.mock('@/views/landing/LandingStory.vue', () => ({ default: { name: 'StoryLanding', render: () => null } }))

import router from './index'

/** The view the root route loads, as vue-router would load it on a first visit. */
async function rootView(): Promise<string> {
  const rec = router.getRoutes().find((r) => r.path === '/')
  expect(rec, 'the root route').toBeTruthy()
  const load = rec!.components!.default as unknown as () => Promise<{ default: { name: string } }>
  const mod = await load()
  return mod.default.name
}

beforeEach(() => {
  cfg.answer = undefined
  cfg.fail = false
  cfg.asked = []
})

describe('the frame picks its landing page (V0685 85-LB1)', () => {
  it('story where the registry-config says story', async () => {
    cfg.answer = { landing_page: 'story', journal_enabled: true }
    expect(await rootView()).toBe('StoryLanding')
  })

  it('classic where it says classic', async () => {
    cfg.answer = { landing_page: 'classic' }
    expect(await rootView()).toBe('ClassicLanding')
  })

  it('classic where an older registry states no landing page', async () => {
    cfg.answer = { journal_enabled: true }
    expect(await rootView()).toBe('ClassicLanding')
  })

  it.each([['Story'], ['stories'], [' story'], [true], [null], [1]])('classic for any other word (%j)', async (v) => {
    cfg.answer = { landing_page: v }
    expect(await rootView()).toBe('ClassicLanding')
  })

  it('classic when the registry-config read fails', async () => {
    cfg.fail = true
    expect(await rootView()).toBe('ClassicLanding')
  })

  it('classic when the read yields nothing', async () => {
    cfg.answer = undefined
    expect(await rootView()).toBe('ClassicLanding')
  })

  it('waits for the registry-config at most 2.5 s', async () => {
    cfg.answer = { landing_page: 'story' }
    await rootView()
    expect(cfg.asked).toEqual([2500])
  })

  it('the root route stays public and names both views literally (the translation gate follows them)', () => {
    const src = fs.readFileSync(path.resolve(__dirname, 'index.ts'), 'utf8')
    const at = src.indexOf("path: '/',")
    expect(at, "the root route's record").toBeGreaterThan(-1)
    const seg = src.slice(at, src.indexOf('\n  },', at))
    expect(seg).toContain("import('@/views/LandingPage.vue')")
    expect(seg).toContain("import('@/views/landing/LandingStory.vue')")
    expect(seg).toMatch(/requiresAuth:\s*false/)
  })
})
