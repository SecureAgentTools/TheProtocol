import fs from 'node:fs'
import path from 'node:path'
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

// V0685 85-LB2: section 7, run your own: each door only where the frame serving the page offers it (a cloud operator
// under the frame where it says it is not one itself, a frame of your own from the kit where it serves the kit), and
// the line that says where the project stands, from the frame's signed card and the stage the frame states. RED on
// 43a92ea8f (no section) and on the 85-LB1 tip (the section was an empty shell).
// V0686 86-LD: the frame door opens the Frame Commander page wherever the console offers that page (a frame that is not
// itself a cloud operator), whatever the frame kit download says, in that page's own words; a cloud operator shows
// neither door. RED on 2a02dd048: a frame without the kit showed no frame door, a cloud operator with it showed one.

vi.mock('@/composables/useI18n', () => ({ useI18n: () => ({ t: (_k: string, f?: string) => f ?? _k }) }))
vi.mock('@/composables/useRegistryConfig', async () => {
  const { ref } = await import('vue')
  const config = ref<Record<string, unknown>>({})
  return { useRegistryConfig: () => ({ config }), __config: config }
})

import * as registryConfig from '@/composables/useRegistryConfig'
import { __resetStoryLive } from '@/composables/landing/useStoryLive'
import StoryRunYourOwn from './StoryRunYourOwn.vue'

const config = (registryConfig as unknown as { __config: { value: Record<string, unknown> } }).__config
const json = (body: unknown, status = 200) =>
  Promise.resolve(new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } }))
let cardAnswer: () => Promise<Response>

async function mountIt() {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push('/')
  const w = mount(StoryRunYourOwn, { global: { plugins: [router] }, attachTo: document.body })
  await flushPromises()
  return w
}
const doors = (w: Awaited<ReturnType<typeof mountIt>>) =>
  w.findAll('[data-testid^=story-run-]').filter((d) => ['story-run-operator', 'story-run-frame'].includes(d.attributes('data-testid')!))
    .map((d) => [d.attributes('data-testid'), d.attributes('href')])

beforeEach(() => {
  __resetStoryLive()
  config.value = {}
  cardAnswer = () => json({ identity: { software_version: 'TheProtocolReleaseV0684' } })
  vi.stubGlobal('fetch', vi.fn((url: string) => (String(url).endsWith('/.well-known/registry-card.json') ? cardAnswer() : json({}))))
})
afterEach(() => {
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

describe("section 7's doors, each where the frame offers the page it opens (V0685 85-LB2, V0686 86-LD)", () => {
  it.each([
    ['a frame serving the kit', { is_federated_operator: false, frame_kit_enabled: true },
      [['story-run-operator', '/operator?tab=cloud'], ['story-run-frame', '/frame-commander']]],
    ['a frame without the kit', { is_federated_operator: false, frame_kit_enabled: false },
      [['story-run-operator', '/operator?tab=cloud'], ['story-run-frame', '/frame-commander']]],
    ['a cloud operator serving the kit', { is_federated_operator: true, frame_kit_enabled: true }, []],
    ['a cloud operator without the kit', { is_federated_operator: true, frame_kit_enabled: false }, []],
    ['a config not yet read', {}, []],
  ])('%s', async (_label, cfg, want) => {
    config.value = cfg
    const w = await mountIt()
    expect(doors(w)).toEqual(want)
    expect(w.find('[data-testid=story-run-doors]').exists()).toBe(want.length > 0)
  })

  it("the frame door is titled and described in the Frame Commander page's own words (V0686 86-LD)", async () => {
    config.value = { is_federated_operator: false, frame_kit_enabled: false }
    const w = await mountIt()
    const door = w.find('[data-testid=story-run-frame]')
    expect(door.find('.srun-door-title').text()).toBe('Request a frame \u2192')
    expect(door.find('.srun-door-note').text())
      .toBe('Your own registry, treasury, ledger and trust domain, run for you and federated with the network when you choose.')
  })
})

describe("section 7's status line (V0685 85-LB2)", () => {
  it("the release the frame's card states and the stage the frame states", async () => {
    config.value = { environment: 'production' }
    const w = await mountIt()
    const parts = w.find('[data-testid=story-run-status]').findAll('span:not([aria-hidden])').map((x) => x.text())
    expect(parts).toEqual(['Active development', 'V0684', 'Live in production'])
  })

  it('a sandbox says so', async () => {
    config.value = { environment: 'sandbox' }
    const w = await mountIt()
    expect(w.find('[data-testid=story-run-stage]').text()).toBe('Sandbox')
  })

  it('no stage where the frame states none, and a dash until the card is read', async () => {
    config.value = { environment: 'staging' }
    cardAnswer = () => new Promise<Response>(() => {})
    const w = await mountIt()
    expect(w.find('[data-testid=story-run-stage]').exists()).toBe(false)
    expect(w.find('[data-testid=story-run-release]').text()).toBe('–')
  })
})

describe('the story page (V0685 85-LB2)', () => {
  it('shows section 7 with its doors and status line, not the empty shell', () => {
    const src = fs.readFileSync(path.resolve(__dirname, '../../../views/landing/LandingStory.vue'), 'utf8')
    const tpl = src.slice(0, src.indexOf('<script'))
    expect(tpl.match(/<StoryRunYourOwn \/>/g)).toHaveLength(1)
    expect(tpl).not.toContain("SECTION['run-your-own']")
  })
})
