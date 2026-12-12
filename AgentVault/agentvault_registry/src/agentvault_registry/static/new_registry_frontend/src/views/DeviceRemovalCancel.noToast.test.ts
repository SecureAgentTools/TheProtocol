/**
 * 84-NT: the removal link page's two expected 404 answers (a link that cancels nothing now, a link a newer mail
 * replaced) raise no global notice. The page, the liability service and the API client are the real ones; an adapter
 * stands in for the network. Control: another failure does raise the global notice, so the watch can see one.
 */
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { AxiosError, type InternalAxiosRequestConfig } from 'axios'

vi.mock('vue-router', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useRoute: () => ({ path: '/device-removal/cancel', query: { token: 'tok_abcdefghijklmnopqrstuvwxyz' } }),
  useRouter: () => ({ replace: vi.fn(async () => {}) }),
}))

let apiClient: any
let errorHandler: any
let ui: any
let Page: any
const asked: string[] = []

beforeAll(async () => {
  const { setActivePinia, createPinia } = await import('pinia')
  setActivePinia(createPinia())
  ;({ apiClient } = await import('@/services/api/client'))
  ;({ errorHandler } = await import('@/utils/errorHandler'))
  ui = (await import('@/stores/ui')).useUIStore()
  Page = (await import('./DeviceRemovalCancel.vue')).default
}, 30_000)

function answers(status: number, code: string) {
  apiClient.defaults.adapter = async (cfg: InternalAxiosRequestConfig) => {
    asked.push(`${cfg.method} ${cfg.url}`)
    const detail = JSON.stringify({ error: code, message: 'x' })
    throw new AxiosError(`Request failed with status code ${status}`, 'ERR_BAD_REQUEST', cfg, null,
      { data: { detail, error: { detail } }, status, statusText: String(status), headers: {}, config: cfg })
  }
}

let before: unknown
enableAutoUnmount(afterEach)
beforeEach(() => {
  before = apiClient.defaults.adapter
  asked.length = 0
  vi.spyOn(errorHandler, 'handleError').mockImplementation(() => {})
  vi.spyOn(ui, 'showWarning').mockImplementation(() => {})
  vi.spyOn(ui, 'showError').mockImplementation(() => {})
})
afterEach(() => { apiClient.defaults.adapter = before as any; vi.restoreAllMocks() })

async function pressed() {
  const stubs = {
    AuthShell: { template: '<div><slot /></div>' },
    NeuralCard: { template: '<div><slot /></div>' },
    NeuralIcon: true,
    RouterLink: { props: ['to'], template: '<a><slot /></a>' },
  }
  const w = mount(Page, { global: { stubs } })
  await w.find('[data-testid="drc-confirm"]').trigger('click')
  await flushPromises()
  return w
}
const notices = () => [errorHandler.handleError, ui.showError, ui.showWarning].reduce((n, f: any) => n + f.mock.calls.length, 0)

describe('the removal link page and the global notice', () => {
  it.each([
    ['removal_link_spent', 'drc-spent'],
    ['removal_link_replaced', 'drc-replaced'],
  ])('a 404 %s is said on the page, with no global notice', async (code, line) => {
    answers(404, code)
    const w = await pressed()
    expect(asked).toEqual(['post /liability/device-removals/cancel-with-link'])
    expect(w.find(`[data-testid="${line}"]`).exists()).toBe(true)
    expect(notices()).toBe(0)
  })

  it('control: a 500 raises the global notice', async () => {
    answers(500, 'boom')
    const w = await pressed()
    expect(w.find('[data-testid="drc-failed"]').exists()).toBe(true)
    expect(notices()).toBeGreaterThan(0)
  })
})
