import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import en from '@/i18n/locales/en.json'

/** 89-OP: the cloud operator list shows a set-up that is running or did not finish, and why a state is unknown. */
const h = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: h.get, post: vi.fn(), put: vi.fn(), delete: vi.fn() } }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showError: vi.fn(), showInfo: vi.fn(), showSuccess: vi.fn(), showWarning: vi.fn() }) }))

import OperatorManagement from './OperatorManagement.vue'

const opts = { global: { stubs: { Icon: true, ConfirmActionModal: true, Teleport: true, teleport: true, RouterLink: true } } }
const cloud = en.operatorManagementView.cloud
const row = (name: string, extra: Record<string, unknown>) => ({
  application_id: `id-${name}`, name, cloud_url: null, cloud_port_base: 30100, cloud_provisioned_at: null, cloud_torn_down_at: null,
  active: true, healthy: true, email: `${name}@example.test`, ...extra,
})

async function page(operators: unknown[]) {
  h.get.mockImplementation(async (url: string) => {
    if (url === '/admin/cloud-operators') return { data: { operators, active_count: 1, beta_limit: 10 } }
    if (url === '/admin/operators/lifecycle-overview') return { data: { operators: [] } }
    if (url === '/stack-health') return { data: { services: [] } }
    return { data: [] }
  })
  const w = mount(OperatorManagement, opts)
  await flushPromises()
  return w
}
const rowOf = (w: ReturnType<typeof mount>, name: string) => w.findAll('tr').find((r) => r.text().includes(name))!
const buttons = (r: ReturnType<typeof rowOf>) => r.findAll('button').map((b) => b.text())

describe('a set-up that is running or did not finish', () => {
  beforeEach(() => { h.get.mockReset() })

  it('says so, and only the unfinished one can be taken down', async () => {
    const w = await page([
      row('runs-now', { active: false, healthy: null, setup: 'running' }),
      row('broke-halfway', { active: false, healthy: null, setup: 'unfinished' }),
      row('all-well', {}),
    ])
    expect(rowOf(w, 'runs-now').text()).toContain(cloud.setupRunning)
    expect(rowOf(w, 'runs-now').text()).not.toContain(cloud.tornDown)
    expect(buttons(rowOf(w, 'runs-now'))).toEqual([])
    expect(rowOf(w, 'broke-halfway').text()).toContain(cloud.setupUnfinished)
    expect(buttons(rowOf(w, 'broke-halfway'))).toEqual([cloud.teardown])
    expect(rowOf(w, 'all-well').text()).toContain(cloud.online)
    expect(buttons(rowOf(w, 'all-well'))).toContain(cloud.teardown)
    w.unmount()
  })

  it('shows why a state is unknown, as the server says it', async () => {
    const why = 'no health answer and no container state'
    const w = await page([row('no-answer', { healthy: null, health_note: why }), row('all-well', { health_note: null })])
    expect(rowOf(w, 'no-answer').text()).toContain(cloud.unknown)
    expect(rowOf(w, 'no-answer').find('[data-testid="opm-health-note"]').text()).toBe(why)
    expect(rowOf(w, 'all-well').find('[data-testid="opm-health-note"]').exists()).toBe(false)
    w.unmount()
  })
})
