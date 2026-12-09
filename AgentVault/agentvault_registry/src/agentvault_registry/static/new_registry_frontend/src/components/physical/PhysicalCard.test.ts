import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises, enableAutoUnmount } from '@vue/test-utils'
import fx from './__fixtures__/physicalProfile.json'

/**
 * V0683 83-PB: the physical and compute cards, their discovery filters and the pay page's machine notice. Each renders
 * only where the frame serves its extension (the registry-config's physical_profiles / compute_workloads block) and
 * asks nothing under off. Every value names its source and age; a value never wears a check: the registry's check is of
 * the extension's form, and the card says so beside "Declared by owner".
 */
vi.mock('@/composables/useRegistryConfig', async (importOriginal) => {
  const { ref, computed } = await import('vue')
  const cfg = ref<Record<string, any>>({})
  return { ...(await importOriginal<object>()), useRegistryConfig: () => ({ config: computed(() => cfg.value) }), __cfg: cfg }
})
vi.mock('@/services/api/client', () => ({ apiClient: { get: vi.fn() } }))

import * as rc from '@/composables/useRegistryConfig'
import { apiClient } from '@/services/api/client'
import PhysicalCard from './PhysicalCard.vue'
import PhysicalFilters from './PhysicalFilters.vue'
import PayMachineNotice from './PayMachineNotice.vue'
import ComputeCard from '@/components/compute/ComputeCard.vue'
import ComputeFilters from '@/components/compute/ComputeFilters.vue'
import { _resetExtensionReads } from '@/services/api/physical'
import { emptyPhysicalFilters, physicalQuery, siteCells } from '@/services/physical/physicalCard'
import { emptyComputeFilters, computeQuery } from '@/services/compute/computeCard'

const cfg = (rc as any).__cfg
const get = apiClient.get as any
const ok = (data: unknown) => Promise.resolve({ data })
const fail = (status: number) => Promise.reject(Object.assign(new Error(`answered ${status}`), { response: { status } }))

enableAutoUnmount(afterEach)

beforeEach(() => {
  _resetExtensionReads()
  get.mockReset()
  cfg.value = {}
})

describe('under off nothing is there and nothing is asked', () => {
  it('no block: no card of either kind, no filter group, no pay notice, no request', async () => {
    for (const variant of ['full', 'tile'] as const) {
      const p = mount(PhysicalCard, { props: { did: fx.did, variant, facets: fx.discoverItemFacets as any, params: fx.extension.params } })
      const c = mount(ComputeCard, { props: { did: fx.computeDid, variant, facets: fx.computeItemFacets as any, params: fx.computeExtension.params } })
      await flushPromises()
      expect(p.html(), variant).toBe('<!--v-if-->')
      expect(c.html(), variant).toBe('<!--v-if-->')
    }
    expect(mount(PhysicalFilters, { props: { modelValue: emptyPhysicalFilters(), facets: fx.discoverFacets as any } }).html()).toBe('<!--v-if-->')
    expect(mount(ComputeFilters, { props: { modelValue: emptyComputeFilters(), facets: fx.computeDiscoverFacets as any } }).html()).toBe('<!--v-if-->')
    const n = mount(PayMachineNotice, { props: { did: fx.did } })
    await flushPromises()
    expect(n.find('[data-testid="pay-machine"]').exists()).toBe(false)
    expect(get).not.toHaveBeenCalled()
  })
  it('a block that says off is off', async () => {
    cfg.value = { physical_profiles: { status: 'off' }, compute_workloads: { status: 'off' } }
    const p = mount(PhysicalCard, { props: { did: fx.did, params: fx.extension.params } })
    await flushPromises()
    expect(p.find('[data-testid="pc-card"]').exists()).toBe(false)
    expect(get).not.toHaveBeenCalled()
  })
})

describe('the physical card where the frame serves it', () => {
  beforeEach(() => { cfg.value = { physical_profiles: fx.registryBlock } })

  it('reads the route once and shows every value as declared, with its source and age, and no value as checked', async () => {
    get.mockImplementation(() => ok(fx.read))
    const w = mount(PhysicalCard, { props: { did: fx.did, variant: 'full', params: fx.extension.params } })
    await flushPromises()
    expect(get).toHaveBeenCalledTimes(1)
    expect(get.mock.calls[0][0]).toBe(`/physical/agents/${encodeURIComponent(fx.did)}`)
    expect(w.find('[data-testid="pc-declared"]').text()).toBe('Declared by owner')
    const check = w.find('[data-testid="pc-check"]')
    expect(check.attributes('data-check')).toBe('form')
    expect(check.text()).toBe('Form checked here')
    expect(check.attributes('title')).toContain('It checked no value')
    const facts = w.findAll('[data-testid="pc-fact"]')
    const declared = facts.filter((f) => f.attributes('data-source') === 'declared')
    expect(declared.map((f) => f.attributes('data-fact'))).toEqual(fx.read.declared.rows.map((r) => r.field))
    for (const f of declared) expect(f.text(), f.attributes('data-fact')).toContain('declared by owner, declared 2 h ago')
    expect(w.find('[data-fact="payload_max_kg"]').text()).toContain('600 kg')
    expect(w.find('[data-fact="max_speed_mps"]').text()).toContain('1.5 m/s')
    expect(w.find('[data-fact="safe_park"]').text()).toContain('it can be asked to park')
    expect(w.find('[data-fact="personal_fields"]').text()).toContain('none')
    // what the registry holds is named as the registry's, never as declared
    expect(w.find('[data-fact="last_anchor"]').attributes('data-source')).toBe('registry')
    expect(w.find('[data-fact="last_anchor"]').text()).toContain('read 10 min ago')
    expect(w.find('[data-fact="evidence_key"]').text()).toContain('the key the card names')
    // no check mark anywhere on the card, and no "Checked here" without its word "Form"
    expect(w.html()).not.toMatch(/[✓✔✅]/)
    expect(w.text()).not.toMatch(/(?<!Form )Checked here/)
    // the site schematic draws the declared zones, and says it is not a floor plan
    expect(w.findAll('.pc-zone').length).toBe(fx.extension.params.zone_ids.length)
    expect(w.find('[data-testid="pc-site-note"]').text()).toContain('not as a floor plan')
    // the witnesses, from the registry's verdicts and bonds
    const ws = w.findAll('[data-testid="pc-witness"]')
    expect(ws.map((x) => x.attributes('data-bond'))).toEqual(['counts', 'not'])
    expect(ws[0].text()).toContain('Hall witness one')
    expect(ws[0].text()).toContain('3 of 3 verdicts passed')
    // the amber box: the safety line and the personal fields
    const safety = w.find('[data-testid="pc-safety"]').text()
    expect(safety).toContain('emergency stop')
    expect(safety).toContain('Its records name no field about a person.')
  })

  it('the public reads available or not; the owner or a party reads the state word, its source and its age', async () => {
    get.mockImplementationOnce(() => ok(fx.read))
    const pub = mount(PhysicalCard, { props: { did: fx.did, variant: 'full', params: fx.extension.params } })
    await flushPromises()
    const m = pub.find('[data-testid="pc-machine"]')
    expect(m.attributes('data-machine')).toBe('available')
    expect(m.text()).toBe('Available')
    expect(m.attributes('title')).toContain('Its state is shown to its owner')
    _resetExtensionReads()
    get.mockImplementationOnce(() => ok(fx.readOwner))
    const own = mount(PhysicalCard, { props: { did: fx.did, variant: 'full', params: fx.extension.params } })
    await flushPromises()
    const o = own.find('[data-testid="pc-machine"]')
    expect(o.text()).toBe('Available · working · read 40 s ago')
    expect(o.attributes('title')).toContain('Source: the proxy status report')
  })

  it('a tile shows what discovery knows at once, then the witness count; a card read as carrying no profile is not drawn', async () => {
    const io = vi.fn(function (this: any, cb: any) { this.observe = () => cb([{ isIntersecting: true }]); this.disconnect = () => {} })
    vi.stubGlobal('IntersectionObserver', io)
    get.mockImplementation(() => ok(fx.read))
    const w = mount(PhysicalCard, { props: { did: fx.did, variant: 'tile', facets: fx.discoverItemFacets as any } })
    expect(w.find('[data-testid="pc-summary"]').text()).toContain('forklift')
    expect(w.find('[data-testid="pc-summary"]').text()).toContain('up to 600 kg')
    expect(w.find('[data-testid="pc-summary"]').text()).toContain('as declared')
    await flushPromises()
    expect(w.find('[data-testid="pc-witnesses"]').text()).toContain('2 witnesses signed verdicts in the last 30 days')
    expect(w.find('[data-testid="pc-safety"]').exists()).toBe(false)
    _resetExtensionReads()
    get.mockImplementation(() => fail(404))
    const gone = mount(PhysicalCard, { props: { did: 'did:theprotocol:sbx-alpha:plain', variant: 'tile', facets: fx.discoverItemFacets as any } })
    await flushPromises()
    expect(gone.find('[data-testid="pc-card"]').exists()).toBe(false)
    vi.unstubAllGlobals()
  })

  it('a failed read says so, and is read again on the next mount', async () => {
    get.mockImplementationOnce(() => fail(503))
    const w = mount(PhysicalCard, { props: { did: fx.did, variant: 'full' } })
    await flushPromises()
    expect(w.find('[data-testid="pc-unread"]').exists()).toBe(true)
    expect(w.find('[data-testid="pc-check"]').attributes('data-check')).toBe('unread')
    get.mockImplementationOnce(() => ok(fx.read))
    mount(PhysicalCard, { props: { did: fx.did, variant: 'full' } })
    await flushPromises()
    expect(get).toHaveBeenCalledTimes(2)
  })

  it('the filter group sends the registry\'s parameters, and keeps a chosen value the page no longer holds', async () => {
    const w = mount(PhysicalFilters, { props: { modelValue: { ...emptyPhysicalFilters(), site: 'hall-9' }, facets: fx.discoverFacets as any } })
    expect(w.find('[data-testid="disc-physical-filters"]').exists()).toBe(true)
    const site = w.find('[data-testid="pf-site"]').findAll('option').map((o) => o.attributes('value'))
    expect(site).toEqual(['', 'hall-3', 'hall-9'])
    await w.find('[data-testid="pf-kinematic_class"]').setValue('forklift')
    expect((w.emitted('update:modelValue')!.slice(-1)[0]![0] as any).kinematic_class).toBe('forklift')
    expect(physicalQuery({ ...emptyPhysicalFilters(), only: true, jurisdiction: 'de', min_payload_kg: '600', safe_park: true, anchored: true }))
      .toEqual({ physical_only: 'true', physical_jurisdiction: 'DE', physical_min_payload_kg: '600', physical_safe_park: 'true', physical_anchored: 'true' })
    expect(physicalQuery({ ...emptyPhysicalFilters(), min_payload_kg: '6e2' })).toEqual({})
    expect(physicalQuery(emptyPhysicalFilters())).toEqual({})
  })

  it('the schematic draws at most its cap of zones and counts the rest', () => {
    const z = Array.from({ length: 15 }, (_, i) => `z-${i}`)
    const { cells, more } = siteCells(z)
    expect(cells.length).toBe(12)
    expect(more).toBe(3)
    expect(siteCells([]).cells).toEqual([])
  })
})

describe('the compute card where the frame serves it', () => {
  beforeEach(() => { cfg.value = { compute_workloads: fx.computeBlock, guild_acceptance_kinds: ['schema', 'tolerance'] } })

  it('every value declared with its source, each backend with its stated age, each claim with its basis', async () => {
    get.mockImplementation(() => ok(fx.computeRead))
    const w = mount(ComputeCard, { props: { did: fx.computeDid, variant: 'full', params: fx.computeExtension.params } })
    await flushPromises()
    expect(get.mock.calls[0][0]).toBe(`/compute/agents/${encodeURIComponent(fx.computeDid)}`)
    expect(w.find('[data-testid="cc-declared"]').text()).toBe('Declared by owner')
    expect(w.find('[data-testid="cc-check"]').text()).toBe('Form checked here (shadow)')
    const facts = w.findAll('[data-testid="cc-fact"]')
    expect(facts.map((f) => f.attributes('data-fact'))).toEqual(['backend:rack-1', 'model', 'numeric', 'metering', 'pricing'])
    for (const f of facts) expect(f.attributes('data-source')).toBe('declared')
    expect(w.find('[data-fact="backend:rack-1"]').text()).toContain('declared by owner, stated 3 d ago')
    expect(w.find('[data-fact="numeric"]').text()).toContain('analog, 8 bits')
    const claims = w.findAll('[data-testid="cc-claim"]')
    expect(claims.map((c) => c.attributes('data-basis'))).toEqual(['claim', 'measured'])
    expect(claims[0].text()).toContain('a claim: the owner reports it, nobody measured it here')
    expect(claims[1].text()).toContain('measured by did:theprotocol:buyer-1')
    expect(w.findAll('[data-testid="cc-rung"]').map((r) => r.attributes('data-rung'))).toEqual(['1', '2'])
    expect(w.find('[data-testid="cc-test"]').attributes('data-settles')).toBe('here')
    expect(w.html()).not.toMatch(/[✓✔✅]/)
  })

  it('a test settles here only where the registry opens the kind', async () => {
    cfg.value = { compute_workloads: fx.computeBlock, guild_acceptance_kinds: ['schema'] }
    get.mockImplementation(() => ok(fx.computeRead))
    const w = mount(ComputeCard, { props: { did: fx.computeDid, variant: 'full' } })
    await flushPromises()
    expect(w.find('[data-testid="cc-test"]').attributes('data-settles')).toBe('offered')
  })

  it('the filter group and its parameters', async () => {
    const w = mount(ComputeFilters, { props: { modelValue: emptyComputeFilters(), facets: fx.computeDiscoverFacets as any } })
    await w.find('[data-testid="cf-hardware_class"]').setValue('analog')
    expect((w.emitted('update:modelValue')!.slice(-1)[0]![0] as any).hardware_class).toBe('analog')
    expect(computeQuery({ only: true, role: 'provider', hardware_class: 'analog', format: '' }))
      .toEqual({ compute_only: 'true', compute_role: 'provider', compute_hardware_class: 'analog' })
  })
})

describe('the pay page names the machine before the biometric step', () => {
  // the notice reads once the address has stood for 600 ms (PayMachineNotice.pause.test.ts)
  beforeEach(() => { cfg.value = { physical_profiles: fx.registryBlock }; vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] }) })
  afterEach(() => { vi.useRealTimers() })
  const settle = async () => { vi.advanceTimersByTime(600); await flushPromises() }

  it('the registered name from the registry, what its owner declares, its availability and the permit it pays under', async () => {
    get.mockImplementation(() => ok(fx.read))
    const w = mount(PayMachineNotice, { props: { did: fx.did, permit: 'att_dock-a-pallets' } })
    await settle()
    expect(w.find('[data-testid="pay-machine-name"]').text()).toBe('Forklift FX-6 (hall 3)')
    const where = w.find('[data-testid="pay-machine-where"]').text()
    expect(where).toContain('Its name as registered on this registry.')
    expect(where).toContain('site hall-3')
    expect(w.find('[data-testid="pay-machine-available"]').attributes('data-available')).toBe('available')
    expect(w.find('[data-testid="pay-machine-under"]').text()).toBe('Pays under the permit att_dock-a-pallets, as the payment request names it.')
    expect(w.emitted('machine')!.slice(-1)[0]).toEqual([true])
  })

  it('a plan, or neither; a recipient that is not a machine shows nothing; an unread one says to check', async () => {
    get.mockImplementation(() => ok(fx.read))
    const plan = mount(PayMachineNotice, { props: { did: fx.did, plan: 'pallets-dock-a' } })
    await settle()
    expect(plan.find('[data-testid="pay-machine-under"]').attributes('data-under')).toBe('plan')
    const none = mount(PayMachineNotice, { props: { did: fx.did } })
    await settle()
    expect(none.find('[data-testid="pay-machine-under"]').text()).toContain('names no permit or plan')
    get.mockImplementation(() => fail(404))
    const plain = mount(PayMachineNotice, { props: { did: 'did:theprotocol:sbx-alpha:person' } })
    await settle()
    expect(plain.find('[data-testid="pay-machine"]').exists()).toBe(false)
    expect(plain.emitted('machine')!.slice(-1)[0]).toEqual([false])
    get.mockImplementation(() => fail(502))
    const unread = mount(PayMachineNotice, { props: { did: 'did:theprotocol:sbx-alpha:other' } })
    await settle()
    expect(unread.find('[data-testid="pay-machine-unread"]').text()).toContain('Check the recipient before you confirm')
  })
})
