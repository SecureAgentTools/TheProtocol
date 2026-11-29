import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/**
 * V0679 79-CDS (design 4.4): the Command Center's one chip beside "Open federation compliance": how many of this registry's
 * compliance checks hold a drift or an unreadable reading. Beside the link in the "no operators listed here" block when that block
 * shows, on its own line with the link otherwise. A read that fails says so, never a zero.
 */
const h = vi.hoisted(() => ({ checks: vi.fn(), targets: vi.fn() }))
vi.mock('@/services/api/consulApi', () => ({ consulApi: { getChecks: h.checks } }))
vi.mock('@/services/api/diagnosticsApi', () => ({ diagnosticsApi: {
  listTargets: h.targets, listChecks: () => Promise.resolve({ checks: [] }), listActions: () => Promise.resolve({ actions: [] }),
  getConfig: () => Promise.resolve({}), runAction: vi.fn(), runAll: vi.fn(),
} }))

import CommandCenter from './CommandCenter.vue'

const stubs = { CCAlertList: true, CCDetailDrawer: true, CCFleetRing: true, CCHeaderBar: true, CCTargetGrid: true,
  RouterLink: { template: '<a class="rl"><slot /></a>' }, 'router-link': { template: '<a class="rl"><slot /></a>' } }
const self = { operator_id: 'eu', is_self: true, check_results: [] }
const op = { operator_id: 'op-amsterdam', is_self: false, check_results: [] }
const ov = (counts: Array<Record<string, number> | null>) => ({ master_mode: 'dry_run', enforcement_env_flag: false,
  is_central_registry_env_flag: true, checks: counts.map((c, i) => ({ name: `c${i}`, counts: c })) })

describe("V0679 79-CDS: the Command Center's compliance checks chip", () => {
  beforeEach(() => { setActivePinia(createPinia()); h.checks.mockReset(); h.targets.mockReset() })

  it('beside the link in the no-operators block: the number of checks in drift or unreadable', async () => {
    h.targets.mockResolvedValue({ targets: [self], reason_code: 'no_socket' })
    h.checks.mockResolvedValue(ov([{ ok: 3, drift: 1 }, { ok: 2, unreadable: 1 }, { ok: 5 }, null]))
    const w = mount(CommandCenter, { global: { stubs } })
    await flushPromises()
    const block = w.find('[data-testid="cc-no-targets"]')
    expect(block.exists()).toBe(true)
    expect(block.find('[data-testid="cc-checks-chip"]').text()).toBe('2 compliance checks in drift or unreadable')
    expect(block.find('[data-testid="cc-checks-chip"]').classes()).toContain('cc-checks-chip-warn')
    expect(w.find('[data-testid="cc-compliance-line"]').exists(), 'one chip, not two').toBe(false)
    w.unmount()
  })

  it('on its own line with the link where operators are listed; a failed read says so', async () => {
    h.targets.mockResolvedValue({ targets: [self, op], reason_code: null })
    h.checks.mockResolvedValue(ov([{ ok: 3 }]))
    let w = mount(CommandCenter, { global: { stubs } })
    await flushPromises()
    const line = w.find('[data-testid="cc-compliance-line"]')
    expect(line.find('.rl').text()).toContain('Open federation compliance')
    expect(line.find('[data-testid="cc-checks-chip"]').text()).toBe('0 compliance checks in drift or unreadable')
    w.unmount()
    h.checks.mockRejectedValue(Object.assign(new Error('x'), { response: { status: 502 } }))
    w = mount(CommandCenter, { global: { stubs } })
    await flushPromises()
    expect(w.find('[data-testid="cc-checks-chip"]').text()).toBe('compliance checks: not read')
    w.unmount()
  })
})
