import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/**
 * V0682 82-S4 (F9): the Stuck-Funds board says the Gateway Float Keeper is active only when all four of its inputs are
 * on, and names the ones that are off. The keeper runs only with GATEWAY_KEEPER_ENABLED, EXCHANGE_PASSPORT_ENABLED
 * (reading exactly true), TEG_API_BASE_URL and its console toggle; the strip read ACTIVE whenever the toggle was on, so a
 * frame without the passport switch showed an active keeper that never ran, and the advice for a disabled keeper named
 * two of the four. The registry's status names the four now (`inputs`, `inputs_off`).
 * RED on V0681 cut3 (3ccdaaf61): with the passport off the strip reads ACTIVE and no finding is raised; the advice for
 * a switched-off toggle names neither the passport nor the TEG URL. Controls: all four on reads ACTIVE with no finding;
 * a registry whose status predates the inputs still reads its toggle.
 */
const h = vi.hoisted(() => ({
  api: {
    exchangeInvariant: vi.fn(), exchangeOverview: vi.fn(), auditorLatest: vi.fn(), feeCollector: vi.fn(),
    gatewayKeeper: vi.fn(), inventory: vi.fn(),
  },
}))
vi.mock('@/services/api/forensics', async (orig) => ({ ...(await orig<object>()), forensicsApi: h.api }))

import StuckFundsTab from './StuckFundsTab.vue'

const FOUR = ['GATEWAY_KEEPER_ENABLED', 'EXCHANGE_PASSPORT_ENABLED', 'TEG_API_BASE_URL', 'console toggle']

const keeper = (over: Record<string, unknown>) => ({
  enabled: true, env_enabled: true, buffer: 50, currency: 'ECU', gateway_did: 'did:theprotocol:agora-gateway-eu-ecu',
  gateway_balance: 1000, outstanding_obligation: 12, repat_dust: 0.5,
  credits: {
    by_status: {}, dust: { count: 0, sum: 0 }, abandoned: { count: 0, sum: 0 },
    deliverable_pending: { count: 0, sum: 0 }, unresolved: { count: 0, sum: 0 }, in_flight: { count: 0, sum: 0 },
  },
  ...over,
})

const inputs = (off: string[]) => {
  const all: Record<string, boolean> = {
    GATEWAY_KEEPER_ENABLED: true, EXCHANGE_PASSPORT_ENABLED: true, TEG_API_BASE_URL: true, console_toggle: true,
  }
  for (const k of off) all[k] = false
  return { inputs: all, inputs_off: off }
}

async function board(status: Record<string, unknown>) {
  h.api.exchangeInvariant.mockResolvedValue({ ok: true })
  h.api.exchangeOverview.mockResolvedValue({ currency: 'ECU', orders_by_status: {} })
  h.api.auditorLatest.mockResolvedValue({})
  h.api.feeCollector.mockResolvedValue(null)
  h.api.gatewayKeeper.mockResolvedValue(status)
  h.api.inventory.mockResolvedValue({ rails: [] })
  const w = mount(StuckFundsTab, { props: { frame: 'local' as any }, global: { stubs: { Icon: true } } })
  await flushPromises()
  return w
}

const state = (w: any) => w.find('.lfs-keeper-head .lfs-sev').text()
/** the keeper's finding, found by its title (the board renders every finding alike) */
const advice = (w: any) => {
  const f = w.findAll('.lfs-finding').find((x: any) => x.find('.lfs-finding-title').text().startsWith('Gateway Float Keeper'))
  return f ? f.find('.lfs-finding-detail').text() : null
}

describe('the Stuck-Funds board reads the keeper by its four inputs', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    Object.values(h.api).forEach((f) => f.mockReset())
  })

  it('the passport off: the strip does not read ACTIVE and the finding names the passport among all four', async () => {
    const w = await board(keeper(inputs(['EXCHANGE_PASSPORT_ENABLED'])))
    expect(state(w)).toBe('NOT RUNNING')
    expect(w.text()).toContain('Gateway Float Keeper is NOT RUNNING')
    const text = advice(w)
    expect(text).not.toBeNull()
    for (const name of FOUR) expect(text).toContain(name)
    expect(text).toContain('Off here: EXCHANGE_PASSPORT_ENABLED.')
    w.unmount()
  })

  it('two env inputs off are both named, and the toggle that is on is not', async () => {
    const w = await board(keeper(inputs(['EXCHANGE_PASSPORT_ENABLED', 'TEG_API_BASE_URL'])))
    expect(state(w)).toBe('NOT RUNNING')
    expect(advice(w)).toContain('Off here: EXCHANGE_PASSPORT_ENABLED, TEG_API_BASE_URL.')
    w.unmount()
  })

  it('a registry whose status predates the inputs: a switched-off toggle names all four to check', async () => {
    const w = await board(keeper({ enabled: false }))
    expect(state(w)).toBe('NOT RUNNING')
    const text = advice(w)
    expect(text).not.toBeNull()
    for (const name of FOUR) expect(text).toContain(name)
    expect(text).toContain('Off here: the console toggle')
    w.unmount()
  })

  it('control: all four on reads ACTIVE and raises no keeper finding', async () => {
    const w = await board(keeper(inputs([])))
    expect(state(w)).toBe('ACTIVE')
    expect(advice(w)).toBeNull()
    w.unmount()
  })

  it('control: a registry whose status predates the inputs, toggle on, reads ACTIVE', async () => {
    const w = await board(keeper({}))
    expect(state(w)).toBe('ACTIVE')
    expect(advice(w)).toBeNull()
    w.unmount()
  })
})
