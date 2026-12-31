/**
 * 90-SM3 (DESIGN_90SM.md C19): the scopes of a key are a list, and both forms offer them as choices, each with one sentence on
 * what it opens. 'mcp:admin' is offered to administrators only, 'pocket:device' never (the phone's pairing makes it), and a
 * narrow key with nothing chosen is not sent (the registry reads an empty list as full authority). Both forms, mounted.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { NONE_CHOSEN, SCOPE_CHOICES, chosenScopes, offeredScopes } from './apiKeyScopes'

const h = vi.hoisted(() => ({ admin: false, create: vi.fn(), post: vi.fn(), get: vi.fn(), notify: vi.fn() }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ user: { developer_id: 1, email: 'dev@example.org', is_admin: h.admin }, token: 'tok', isAdmin: h.admin }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showNotification: h.notify, showError: vi.fn(), showSuccess: vi.fn(), showInfo: vi.fn(), showWarning: vi.fn() }) }))
vi.mock('@/services/api/developer', () => ({ developerApi: { createApiKey: h.create, getApiKeys: vi.fn(async () => []), listApiKeys: vi.fn(async () => []), deleteApiKey: vi.fn() } }))
vi.mock('@/services/api/client', () => {
  const c = { get: h.get, post: h.post, put: vi.fn(), patch: vi.fn(), delete: vi.fn() }
  return { apiClient: c, default: c }
})
vi.mock('@/composables/useRegistryConfig', async (orig) => ({ ...(await orig<any>()), loadRegistryConfig: vi.fn(async () => ({})) }))
vi.mock('@/services/api/inviteCodes', () => ({ getRegistrationConfig: vi.fn().mockResolvedValue({}) }))
vi.mock('vue-router', () => ({
  useRoute: () => ({ query: { tab: 'api' }, path: '/settings' }),
  useRouter: () => ({ replace: vi.fn().mockResolvedValue(undefined), push: vi.fn().mockResolvedValue(undefined) }),
  RouterLink: { template: '<a><slot /></a>' },
}))

import ApiKeys from '@/views/ApiKeys.vue'
import Settings from '@/views/Settings.vue'

const stubs = { Icon: true, MultiFrameConsole: true, TwoFactorSettings: true, ConfirmActionModal: true, ThemeStudio: true,
  NotificationsPanel: true, PocketNotificationLog: true, InvitationsPanel: true, SpendApprovalsPanel: true, UserAvatar: true,
  McpAuditLogPanel: true, AuditAccessPanel: true, Teleport: true, teleport: true, RouterLink: true, NeuralCard: { template: '<div><slot /></div>' },
  NeuralIcon: true, ReadFailedNotice: true }

beforeEach(() => {
  h.admin = false
  h.create.mockReset().mockResolvedValue({ plain_api_key: 'avreg_x', api_key_info: { id: 1, scopes: ['keys:manage'] } })
  h.post.mockReset().mockResolvedValue({ data: { plain_api_key: 'avreg_x', api_key_info: { id: 1 } } })
  h.get.mockReset().mockImplementation(async (url: string) => ({ data: String(url).includes('api-keys') ? [] : {} }))
  h.notify.mockReset()
  vi.stubGlobal('fetch', vi.fn(async () => ({ ok: false, status: 404, json: async () => ({}) })))
})

describe('90-SM3: the offered scopes', () => {
  it('are the list without "*" and "pocket:device"; "mcp:admin" for administrators only', () => {
    expect(offeredScopes(false).map(c => c.scope)).toEqual(['mcp:tools', 'keys:manage'])
    expect(offeredScopes(true).map(c => c.scope)).toEqual(['mcp:tools', 'keys:manage', 'mcp:admin'])
    for (const c of SCOPE_CHOICES) expect(c.opens.length, c.scope).toBeGreaterThan(20)
  })

  it('sends only offered scopes, in the list order, and nothing at all when none is chosen', () => {
    expect(chosenScopes(['keys:manage', 'mcp:tools'], false)).toEqual(['mcp:tools', 'keys:manage'])
    expect(chosenScopes(['mcp:admin', 'keys:manage'], false)).toEqual(['keys:manage'])
    expect(chosenScopes(['mcp:admin'], true)).toEqual(['mcp:admin'])
    expect(chosenScopes(['read:public', 'pocket:device', '*'], true)).toBeNull()
    expect(chosenScopes([], true)).toBeNull()
  })

  it('every sentence and the line for none chosen stand in all nine bundles', () => {
    const locales = import.meta.glob('../i18n/locales/*.json', { eager: true, import: 'default' }) as Record<string, any>
    expect(Object.keys(locales)).toHaveLength(9)
    const at = (b: any, key: string) => key.split('.').reduce((n, k) => (n == null ? n : n[k]), b)
    for (const [file, bundle] of Object.entries(locales)) {
      for (const key of [...SCOPE_CHOICES.map(c => c.key), NONE_CHOSEN.key]) expect(String(at(bundle, key) || ''), `${file} ${key}`).not.toBe('')
    }
    const en = Object.entries(locales).find(([f]) => f.endsWith('/en.json'))![1]
    for (const c of SCOPE_CHOICES) expect(at(en, c.key)).toBe(c.opens)
    expect(at(en, NONE_CHOSEN.key)).toBe(NONE_CHOSEN.text)
  })
})

async function openKeysForm() {
  const w = mount(ApiKeys, { global: { stubs } })
  await flushPromises()
  const open = w.findAll('button').find(b => /create/i.test(b.text()))
  expect(open, 'the button that opens the form').toBeTruthy()
  await open!.trigger('click')
  await w.find('input[placeholder]').setValue('CI bot')
  await w.find('input[type="radio"][value="scoped"]').setValue(true)
  return w
}
const submit = async (w: ReturnType<typeof mount>) => {
  await w.findAll('button').find(b => b.text() === 'Create API Key')!.trigger('click'); await flushPromises()
}

describe('90-SM3: the API keys page', () => {
  it('offers the choices with what each opens, and makes the key with the chosen ones', async () => {
    const w = await openKeysForm()
    const box = w.find('[data-testid="key-scopes"]')
    expect(box.findAll('input[type="checkbox"]').map(i => (i.element as HTMLInputElement).value)).toEqual(['mcp:tools', 'keys:manage'])
    expect(box.text()).toContain(SCOPE_CHOICES[1].opens)
    expect(w.find('input[type="text"][placeholder*="comma"]').exists()).toBe(false)
    await w.find('[data-testid="key-scope-keys:manage"]').setValue(true)
    await submit(w)
    expect(h.create).toHaveBeenCalledTimes(1)
    expect(h.create.mock.calls[0][1].scopes).toEqual(['keys:manage'])
  })

  it('makes no key when the narrow choice has nothing ticked, and says so', async () => {
    const w = await openKeysForm()
    await submit(w)
    expect(h.create).not.toHaveBeenCalled()
    expect(h.notify).toHaveBeenCalledWith(expect.objectContaining({ message: NONE_CHOSEN.text }))
  })

  it('offers "mcp:admin" to an administrator', async () => {
    h.admin = true
    const w = await openKeysForm()
    expect(w.find('[data-testid="key-scope-mcp:admin"]').exists()).toBe(true)
  })
})

describe('90-SM3: the key form in Settings', () => {
  async function openSettingsForm() {
    const w = mount(Settings, { global: { stubs } })
    await flushPromises()
    await vi.waitFor(() => expect(w.find('[data-tour="set-create-key"]').exists()).toBe(true))
    await w.find('[data-tour="set-create-key"]').trigger('click')
    await w.find('.st-modal input.st-input').setValue('CI bot')
    await w.find('.st-modal input[type="radio"][value="scoped"]').setValue(true)
    return w
  }
  const create = async (w: ReturnType<typeof mount>) => {
    const b = w.findAll('.st-modal-footer button').find(x => /create/i.test(x.text()))!
    await b.trigger('click'); await flushPromises()
  }

  it('offers the same choices and sends the chosen ones', async () => {
    const w = await openSettingsForm()
    const box = w.find('[data-testid="st-key-scopes"]')
    expect(box.findAll('input[type="checkbox"]').map(i => (i.element as HTMLInputElement).value)).toEqual(['mcp:tools', 'keys:manage'])
    await w.find('[data-testid="st-key-scope-mcp:tools"]').setValue(true)
    await create(w)
    const made = h.post.mock.calls.find(c => c[0] === '/auth/api-keys')
    expect(made?.[1]).toMatchObject({ key_name: 'CI bot', scopes: ['mcp:tools'] })
    w.unmount()
  })

  it('sends nothing when the narrow choice has nothing ticked, and says so in the form', async () => {
    const w = await openSettingsForm()
    await create(w)
    expect(h.post.mock.calls.filter(c => c[0] === '/auth/api-keys')).toHaveLength(0)
    expect(w.find('[data-testid="st-key-scope-error"]').text()).toBe(NONE_CHOSEN.text)
    w.unmount()
  })
})
