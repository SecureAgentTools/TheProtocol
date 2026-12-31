import { describe, it, expect, vi, beforeEach } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

/**
 * 91-ET: on a network that starts no test run, the three tester pages have no run button and say where a run starts; the history
 * and the filters stay. Where the registry says nothing (an earlier release) or says yes, nothing changes. A refusal that still
 * arrives is said in the server's words, never as a status number.
 */
const SENTENCE = "Tests do not run from this registry. Start them in its sandbox's own console."

const h = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), showError: vi.fn(), runsHere: undefined as boolean | undefined }))
vi.mock('@/services/api/client', () => {
  const c = { get: h.get, post: h.post, put: vi.fn(), patch: vi.fn(), delete: vi.fn() }
  return { apiClient: c, default: c }
})
vi.mock('@/composables/useRegistryConfig', () => ({ registryConfigWithin: async () => ({}), useRegistryConfig: () => ({ config: { value: {} } }) }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ user: { developer_id: 1, is_admin: true }, token: 'tok', isAdmin: true, fetchAvailableAgents: vi.fn() }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showError: h.showError, showSuccess: vi.fn(), showInfo: vi.fn(), showWarning: vi.fn() }) }))
vi.mock('vue-router', () => ({
  useRoute: () => ({ query: {}, params: {}, path: '/admin/mcp-tester' }),
  useRouter: () => ({ replace: vi.fn().mockResolvedValue(undefined), push: vi.fn().mockResolvedValue(undefined) }),
}))

import ApiTesterContainer from './ApiTesterContainer.vue'
import FederationTestDashboard from './FederationTestDashboard.vue'
import AdminMcpTester from './AdminMcpTester.vue'

const ENDPOINTS = { agents: [{ method: 'GET', path: '/agents/{agent_did}', auth: 'agent', description: 'One agent' }] }
const stubs = { Icon: true, NeuralIcon: true, McpSandboxPanel: true, McpTargetPicker: true, McpCoverage: true, RouterLink: true, Teleport: true }
const where = () => (h.runsHere === undefined ? {} : h.runsHere ? { runs_here: true } : { runs_here: false, runs_where: SENTENCE })

function refusal() {
  return Object.assign(new Error('Request failed with status code 503'), { response: { status: 503, data: { detail: SENTENCE } } })
}

beforeEach(() => {
  h.showError.mockReset()
  h.post.mockReset().mockRejectedValue(refusal())
  h.get.mockReset().mockImplementation(async (url: string) => {
    if (url === '/admin/api-test/endpoints') return { data: { endpoints: ENDPOINTS, ...where() } }
    if (url === '/admin/mcp-tester/flows') {
      return { data: { flows: [{ flow_name: 'flow_mcp_lifecycle', label: 'MCP tester' }], default: 'flow_mcp_lifecycle',
                       target: 'http://sandbox:8000', is_sandbox: true, ...where() } }
    }
    if (url === '/admin/mcp-tester/runs') return { data: { runs: [] } }
    return { data: {} }
  })
})

async function page(component: any) {
  const w = mount(component, { global: { stubs } })
  await flushPromises()
  return w
}

const labels = (w: any): string[] => w.findAll('button').map((b: any) => b.text().replace(/\s+/g, ' ').trim())

describe('the API tester page', () => {
  // the container waits a second for the sign-in before it reads anything; the endpoints show once a group is picked
  async function opened() {
    vi.useFakeTimers({ toFake: ['setTimeout'] })     // not Date: Vue drops a click older than its listener
    const w = mount(ApiTesterContainer, { global: { stubs } })
    await vi.advanceTimersByTimeAsync(1200)
    vi.useRealTimers()
    await flushPromises()
    await w.find('.category-card').trigger('click')
    await flushPromises()
    return w
  }

  it('no run starts here: no run button, the sentence in its place', async () => {
    h.runsHere = false
    const w = await opened()
    expect(w.find('[data-testid="at-not-here"]').text()).toBe(SENTENCE)
    expect(labels(w).some((l) => /Run All Tests|Test All|Reset Sandbox/.test(l))).toBe(false)
    expect(w.findAll('button.test-button').length).toBe(0)
    w.unmount()
  })

  it('a run starts here, or the registry says nothing: the buttons as before', async () => {
    for (const runsHere of [true, undefined]) {
      h.runsHere = runsHere
      const w = await opened()
      expect(w.find('[data-testid="at-not-here"]').exists()).toBe(false)
      expect(labels(w).some((l) => l.includes('Run All Tests'))).toBe(true)
      expect(w.findAll('button.test-button').length).toBe(1)
      w.unmount()
    }
  })

  it('a refusal that still arrives: in the server\'s words', async () => {
    h.runsHere = true
    const w = await opened()
    await w.find('button.test-button').trigger('click')
    await flushPromises()
    expect(h.showError).toHaveBeenCalledWith('Test Error', SENTENCE)
    w.unmount()
  })
})

describe('the Federation Test page', () => {
  it('no run starts here: no run button, the sentence in its place; the sync stays', async () => {
    h.runsHere = false
    const w = await page(FederationTestDashboard)
    expect(w.find('[data-testid="ft-not-here"]').text()).toBe(SENTENCE)
    expect(w.findAll('button.ft-btn-primary').length + w.findAll('button.ft-btn-tier').length).toBe(0)
    expect(w.findAll('button.ft-btn-sync').length).toBe(1)
    w.unmount()
  })

  it('a run starts here: as before, and a refusal is said in the server\'s words', async () => {
    h.runsHere = true
    const w = await page(FederationTestDashboard)
    expect(w.find('[data-testid="ft-not-here"]').exists()).toBe(false)
    expect(w.findAll('button.ft-btn-tier').length).toBe(6)
    await w.find('button.ft-btn-primary').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="ft-refusal"]').text()).toBe(SENTENCE)
    await w.findAll('button.ft-btn-tier')[0].trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="ft-refusal"]').text()).toBe(SENTENCE)
    w.unmount()
  })
})

describe('the MCP tester page', () => {
  it('no run starts here: no run button, the sentence in its place; the history stays', async () => {
    h.runsHere = false
    const w = await page(AdminMcpTester)
    expect(w.find('[data-testid="mcp-not-here"]').text()).toBe(SENTENCE)
    expect(w.find('[data-testid="mcp-start-run"]').exists()).toBe(false)
    expect(labels(w).some((l) => l.includes('Reload latest'))).toBe(true)
    w.unmount()
  })

  it('a run starts here: the button; a refusal that still arrives says the sentence and no "not a sandbox" banner', async () => {
    h.runsHere = true
    const w = await page(AdminMcpTester)
    expect(w.find('[data-testid="mcp-not-here"]').exists()).toBe(false)
    await w.find('[data-testid="mcp-start-run"]').trigger('click')
    await flushPromises()
    expect(h.post).toHaveBeenCalled()
    expect(w.text()).toContain(`ERROR: ${SENTENCE}`)
    expect(w.text()).not.toContain('Refusing to run.')
    w.unmount()
  })
})
