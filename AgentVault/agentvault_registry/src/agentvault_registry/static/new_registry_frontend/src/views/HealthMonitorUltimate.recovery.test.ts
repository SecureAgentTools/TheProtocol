/**
 * V0678 (recover/health-monitor): the Health Monitor read its health check again only on its 30-second refresh timer, so a
 * page opened while the registry failed kept "The health check could not be read" and an unread network tile until the
 * next tick (and for good with auto-refresh off). Now a failed check or network read is read again on its own, backing off
 * (5, 10, 20, then 30 s), until both answer. And while the first check is in flight with nothing to show, the service
 * matrix says it is reading: it said "No data yet" over a check that had not answered (the recovery sweep read that
 * sentence after the return, the check still running, and named it a kept failure).
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { AxiosError } from 'axios'

const h = vi.hoisted(() => ({ get: vi.fn(), showError: vi.fn() }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: (...a: unknown[]) => h.get(...a) } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ agentToken: null, isAdmin: true }) }))
vi.mock('@/stores/realtime', () => ({ useRealtimeStore: () => ({}) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showError: h.showError }) }))
vi.mock('chart.js', () => ({ Chart: class { static register() {} destroy() {} }, registerables: [] }))

import HealthMonitorUltimate from './HealthMonitorUltimate.vue'

const CHECK = '/admin/combined-health'
const NETWORK = '/metrics/network-health'
const ANSWERS: Record<string, unknown> = {
  [CHECK]: { health: { results: { auth: [
    { method: 'GET', path: '/auth/registration-config', healthy: true, authRequired: 'public', responseTime: 20, statusCode: 200 },
  ] } } },
  [NETWORK]: { total_agents: 12, active_agents: 5, response_time_p50: 30, response_time_p95: 90, error_rate: 0.002 },
  '/admin/system-resources': { cpu: { percent: 37, count: 24 }, memory: { percent: 61, used_gb: 78, total_gb: 128 }, disk: { percent: 44, used_gb: 800, total_gb: 1800 } },
  '/admin/prometheus-metrics': { targets: [], alerts: [], summary: { up_count: 0, total_targets: 0 } },
}
const badGateway = () => new AxiosError('Request failed with status code 502', 'ERR_BAD_RESPONSE', undefined, undefined,
  { status: 502, statusText: '', data: {}, headers: {}, config: {} } as any)

let failing = true
let w: VueWrapper | null = null
const calls = (url: string) => h.get.mock.calls.filter((c) => c[0] === url).length
async function settle() { for (let i = 0; i < 8; i++) await flushPromises() }
async function after(ms: number) { await vi.advanceTimersByTimeAsync(ms); await settle() }
async function monitor() {
  w = mount(HealthMonitorUltimate, { global: { stubs: { Icon: true, Teleport: true } }, attachTo: document.body })
  await settle()
  return w
}
const matrix = () => w!.get('[data-testid="hm-matrix"]')

describe('the Health Monitor after an outage', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
    h.get.mockReset(); h.showError.mockReset(); vi.spyOn(console, 'error').mockImplementation(() => {})
    failing = true
    h.get.mockImplementation(async (url: string) => {
      if (failing) throw badGateway()
      return { data: ANSWERS[url] ?? {} }
    })
  })
  afterEach(() => { w?.unmount(); w = null; vi.useRealTimers() })

  it('reads the check and the network tile again on its own once they answer, before the 30-second refresh', async () => {
    await monitor()
    expect(w!.find('[data-testid="hm-matrix-failed"]').exists()).toBe(true)
    expect(w!.find('[data-testid="hm-network-failed"]').exists()).toBe(true)
    failing = false
    await after(5_000)
    expect(calls(CHECK), 'the check was not read again after it failed').toBe(2)
    expect(calls(NETWORK), 'the network tile was not read again after it failed').toBe(2)
    expect(w!.find('[data-testid="hm-matrix-failed"]').exists()).toBe(false)
    expect(w!.find('[data-testid="hm-check-failed"]').exists()).toBe(false)
    expect(w!.find('[data-testid="hm-network-failed"]').exists()).toBe(false)
    expect(matrix().text()).toContain('Auth')
    expect(w!.find('.hm-content').text()).toContain('of 12 registered')
  })

  it('backs off while the reads still fail, and stops once they answer', async () => {
    await monitor()
    await after(4_900)
    expect(calls(CHECK), 'read again before its first gap').toBe(1)
    await after(200)
    expect(calls(CHECK)).toBe(2)
    await after(9_800)
    expect(calls(CHECK), 'the second gap is longer than the first').toBe(2)
    failing = false
    await after(200)
    expect(calls(CHECK)).toBe(3)
    // answered at 15.1 s: nothing more until the 30-second refresh
    await after(14_800)
    expect(calls(CHECK), 'read again after both reads answered').toBe(3)
  })

  it('a network read that failed alone is read again too', async () => {
    h.get.mockImplementation(async (url: string) => {
      if (failing && url === NETWORK) throw badGateway()
      return { data: ANSWERS[url] ?? {} }
    })
    await monitor()
    expect(w!.find('[data-testid="hm-network-failed"]').exists()).toBe(true)
    failing = false
    await after(5_000)
    expect(calls(NETWORK)).toBe(2)
    expect(w!.find('[data-testid="hm-network-failed"]').exists()).toBe(false)
  })

  it('reads nothing more once the page is closed', async () => {
    await monitor()
    w!.unmount(); w = null
    failing = false
    await after(60_000)
    expect(calls(CHECK), 'a closed page read its check again').toBe(1)
  })

  it('a check in flight with nothing to show says it is reading, never "No data yet"', async () => {
    let answer: (v: unknown) => void = () => {}
    h.get.mockImplementation((url: string) => url === CHECK
      ? new Promise((resolve) => { answer = resolve })
      : Promise.resolve({ data: ANSWERS[url] ?? {} }))
    await monitor()
    expect(matrix().text()).toContain('Reading the health check')
    expect(matrix().text(), 'an unanswered check claimed there is no data').not.toContain('No data yet')
    answer({ data: ANSWERS[CHECK] })
    await settle()
    expect(matrix().text()).toContain('Auth')
    expect(matrix().text()).not.toContain('Reading the health check')
  })
})
