import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * V0685 85-OP: Frame Commander offers the frame request only where this registry takes frame requests (its own reads,
 * useLicenceModel). Where it takes none (an operator, or a frame that refuses them), a request sent from here is refused:
 * the hero says so and where to send one instead, and neither the start button nor the six-step form is drawn, so nothing
 * on the page invites a request that would be refused. What a frame is, how a request goes and the questions stay. Where
 * the answer is not known yet (the reads still loading or unreadable), the request is offered as before. The hero's line
 * names no place on the page ("below") for a form that may not be there.
 */
const h = vi.hoisted(() => ({ model: {} as Record<string, unknown>, registries: [] as unknown[], info: {} as Record<string, unknown> }))
vi.mock('@/composables/useLicenceModel', async () => {
  const { computed } = await import('vue')
  return { useLicenceModel: () => ({ model: computed(() => h.model), frameKit: computed(() => false) }) }
})
vi.mock('@/composables/useRegistryConfig', async () => {
  const { computed } = await import('vue')
  return { useRegistryConfig: () => ({ frameKitEnabled: computed(() => false) }) }
})
vi.mock('@/services/api/client', () => ({
  apiClient: {
    get: vi.fn(async (url: string) => ({ data: url === '/federation/registries' ? h.registries : url === '/federation/info' ? h.info : [] })),
    post: vi.fn(),
  },
}))

import FrameCommander from './FrameCommander.vue'

const opts = {
  global: { stubs: { Icon: true, FcCardPreview: true, FcChoices: true, FcField: true, FcMapPicker: true, FcSwitchBoard: true, Teleport: true, teleport: true } },
}
const BASE = {
  role: 'frame', isRoot: false, selfName: 'Lisbon', frameName: 'EU', frameUrl: null, rootName: 'EU',
  takesApplications: true, operatorPlan: null, contact: null,
}

describe('Frame Commander offers the frame request only where this registry takes one', () => {
  beforeEach(() => { h.model = { ...BASE }; h.registries = []; h.info = {}; localStorage.clear() })
  afterEach(() => { localStorage.clear() })

  it('takes frame requests: the start button and the form, no refusal note', async () => {
    const w = mount(FrameCommander, opts)
    await flushPromises()
    expect(w.find('[data-testid="fc-start"]').exists()).toBe(true)
    expect(w.find('#fc-form').exists()).toBe(true)
    expect(w.findAll('[data-testid^="fc-step-"]').length).toBeGreaterThan(0)
    expect(w.find('[data-testid="fc-closed"]').exists()).toBe(false)
    w.unmount()
  })

  it('takes none: the note says so, and no start button or form invites a request that would be refused', async () => {
    h.model = { ...BASE, role: 'operator', takesApplications: false }
    const w = mount(FrameCommander, opts)
    await flushPromises()
    expect(w.find('[data-testid="fc-closed"]').text()).toContain('This registry takes no frame requests: a request sent from here is refused.')
    expect(w.find('[data-testid="fc-start"]').exists()).toBe(false)
    expect(w.find('#fc-form').exists()).toBe(false)
    expect(w.findAll('[data-testid^="fc-step-"]')).toHaveLength(0)
    expect(w.text()).not.toContain('Tell us about your frame')
    // what a frame is, how a request goes and the questions stay
    expect(w.find('#fc-journey').exists()).toBe(true)
    expect(w.find('.fc-hero-actions').text()).toContain('How it works')
    w.unmount()
  })

  it('not known yet: the request is offered as before', async () => {
    h.model = { ...BASE, takesApplications: null }
    const w = mount(FrameCommander, opts)
    await flushPromises()
    expect(w.find('[data-testid="fc-start"]').exists()).toBe(true)
    expect(w.find('#fc-form').exists()).toBe(true)
    expect(w.find('[data-testid="fc-closed"]').exists()).toBe(false)
    w.unmount()
  })

  it("the hero's line names no place on the page", async () => {
    for (const takes of [true, false]) {
      h.model = { ...BASE, takesApplications: takes }
      const w = mount(FrameCommander, opts)
      await flushPromises()
      const sub = w.find('.fc-sub').text()
      expect(sub).toBe('Your own registry, treasury, ledger and trust domain, run for you and federated with the network when you choose.')
      expect(sub).not.toMatch(/below/i)
      w.unmount()
    }
  })

  it('the network card lists the frames, and an operator is not one of them', async () => {
    h.registries = [
      { registry_name: 'EU', peer_type: 'frame', public_url: 'https://eu.example' },
      { registry_name: 'ASIA', peer_type: 'frame', public_url: 'https://asia.example' },
      { registry_name: 'amsterdam', peer_type: 'operator', public_url: 'https://amsterdam.example' },
    ]
    h.info = { registry_name: 'lisbon' }
    const card = (w: ReturnType<typeof mount>) => ({
      count: w.find('.fc-live-count').text(),
      names: w.findAll('.fc-live-name').map(n => n.text()),
      here: w.findAll('.fc-pill').map(n => n.text()),
      foot: w.find('.fc-live-foot').text(),
    })
    // a frame: itself first and marked, among the frames
    let w = mount(FrameCommander, opts)
    await flushPromises()
    expect(card(w)).toEqual({ count: '3 frames on this network', names: ['lisbon', 'ASIA', 'EU'], here: ['You are here'], foot: 'plus one more registry they are connected to' })
    w.unmount()
    // an operator: the frames alone; it counts with the other registries
    h.model = { ...BASE, role: 'operator', takesApplications: false }
    w = mount(FrameCommander, opts)
    await flushPromises()
    expect(card(w)).toEqual({ count: '2 frames on this network', names: ['ASIA', 'EU'], here: [], foot: 'plus 2 more registries they are connected to' })
    w.unmount()
    // an operator its own list already names is counted once
    h.registries = [...h.registries, { registry_name: 'Lisbon', peer_type: 'operator', public_url: '' }]
    w = mount(FrameCommander, opts)
    await flushPromises()
    expect(card(w).foot).toBe('plus 2 more registries they are connected to')
    w.unmount()
  })
})
