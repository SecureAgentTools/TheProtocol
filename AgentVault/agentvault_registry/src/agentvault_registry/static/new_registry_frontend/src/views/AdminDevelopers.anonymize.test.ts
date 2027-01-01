import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises, DOMWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import fs from 'node:fs'
import path from 'node:path'

/**
 * 92-CN point 11: the drawer of an account offers "anonymize on the person's own request", and the delete's own dialog says
 * what the delete does (it keeps name, address and chat lines; its old text said the opposite).
 */
const get = vi.fn()
const post = vi.fn()
vi.mock('@/services/api/client', () => ({ apiClient: { get: (...a: unknown[]) => get(...a), post: (...a: unknown[]) => post(...a) } }))
vi.mock('vue-router', () => ({ useRoute: () => ({ query: {}, params: {} }), useRouter: () => ({ replace: vi.fn() }) }))

import AdminDevelopers from './AdminDevelopers.vue'

const DEV = {
  id: 7, name: 'me', email: 'me@example.org', is_verified: true, is_admin: false, two_fa_enabled: false, is_suspended: true,
  is_federation_operator: false, federation_operator_status: null, must_change_password: false, agent_count: 0,
  last_login_at: null, created_at: '2026-12-01T00:00:00Z', deleted_at: '2026-12-20T00:00:00Z', deletion_status: null,
  suspended_at: null, suspended_reason: null, admin_treasury: false, admin_support: false, admin_enforcement: false,
  admin_federation: false, admin_platform: false, agents: [], api_keys: [], organizations: [], operator_application_id: null,
}
const body = () => new DOMWrapper(document.body)
const EN = JSON.parse(fs.readFileSync(path.resolve(__dirname, '../i18n/locales/en.json'), 'utf8')).adminDevelopersView

async function openDrawer(dev: Record<string, unknown>) {
  get.mockImplementation((url: string) => Promise.resolve({ data: url === '/admin/developers/7' ? dev : url === '/admin/developers' ? { developers: [dev], total: 1 } : {} }))
  const w = mount(AdminDevelopers, { attachTo: document.body, global: { stubs: { Icon: true, DevQuotaModal: true, ConfirmActionModal: true, FundingRequestsPanel: true, McpAuditLogPanel: true } } })
  await flushPromises()
  await w.find('tr.devs-row').trigger('click')
  await flushPromises()
  return w
}

describe('anonymize on the person\'s own request', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    get.mockReset()
    post.mockReset()
    post.mockResolvedValue({ data: { message: 'ok' } })
    document.body.innerHTML = ''
  })

  it('a closed account can be anonymized: reason and address confirmed, then one call with the choice of when', async () => {
    const w = await openDrawer(DEV)
    await body().find('[data-testid="anonymize-open"]').trigger('click')
    const go = () => body().find('[data-testid="anonymize-go"]')
    expect(go().attributes('disabled')).toBeDefined()
    await body().find('[data-testid="anonymize-reason"]').setValue('Asked by mail on 29 December 2026.')
    await body().find('[data-testid="anonymize-email"]').setValue('me@example.org')
    expect(go().attributes('disabled')).toBeUndefined()
    await body().find('[data-testid="anonymize-at-once"]').setValue(true)
    await go().trigger('click')
    await flushPromises()
    expect(post).toHaveBeenCalledWith('/admin/developers/7/anonymize', { reason: 'Asked by mail on 29 December 2026.', confirm_email: 'me@example.org', at_once: true })
    w.unmount()
  })

  it('an anonymized account offers no second time, and the drawer says where it stands', async () => {
    const w = await openDrawer({ ...DEV, deletion_status: 'anonymized' })
    expect(body().find('[data-testid="anonymize-open"]').exists()).toBe(false)
    await body().findAll('button').find((b) => b.text() === 'Auth')!.trigger('click')
    expect(document.body.textContent).toContain(EN.anonymize.state)
    w.unmount()
  })

  it('the delete dialog says what stays, in every language of the console', async () => {
    const w = await openDrawer({ ...DEV, deleted_at: null, is_suspended: false })
    const soft = body().findAll('button').find((b) => b.text() === 'Soft delete')
    await soft!.trigger('click')
    expect(body().find('[data-testid="delete-warn"]').text()).toBe(EN.closeAccount.warn)
    w.unmount()
    const locales = path.resolve(__dirname, '../i18n/locales')
    const files = fs.readdirSync(locales).filter((f) => f.endsWith('.json'))
    expect(files.length).toBeGreaterThanOrEqual(9)
    for (const f of files) {
      const view = JSON.parse(fs.readFileSync(path.join(locales, f), 'utf8')).adminDevelopersView
      for (const k of Object.keys(EN.anonymize)) expect(view.anonymize?.[k], `${f}: anonymize.${k}`).toBeTruthy()
      expect(view.closeAccount?.warn, `${f}: closeAccount.warn`).toBeTruthy()
    }
  })
})
