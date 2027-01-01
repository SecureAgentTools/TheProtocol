/** 92-CN: the key pages say which key made a key, and revoking one offers the keys it made. Both pages, mounted. */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { keysMadeBy, makerName } from './apiKeyMade'

const h = vi.hoisted(() => ({ list: vi.fn(), del: vi.fn(), get: vi.fn(), cdel: vi.fn(), notify: vi.fn(), success: vi.fn() }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ user: { developer_id: 1, email: 'dev@example.org' }, token: 'tok', isAdmin: false }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showNotification: h.notify, showError: vi.fn(), showSuccess: h.success, showInfo: vi.fn(), showWarning: vi.fn() }) }))
vi.mock('@/services/api/developer', () => ({ developerApi: { createApiKey: vi.fn(), getApiKeys: h.list, listApiKeys: h.list, deleteApiKey: h.del } }))
vi.mock('@/services/api/client', () => {
  const c = { get: h.get, post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: h.cdel }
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
import ConfirmActionModal from '@/components/common/ConfirmActionModal.vue'

const stubs = { Icon: true, MultiFrameConsole: true, TwoFactorSettings: true, ThemeStudio: true,
  NotificationsPanel: true, PocketNotificationLog: true, InvitationsPanel: true, SpendApprovalsPanel: true, UserAvatar: true,
  McpAuditLogPanel: true, AuditAccessPanel: true, Teleport: true, teleport: true, RouterLink: true, NeuralCard: { template: '<div><slot /></div>' },
  NeuralIcon: true, ReadFailedNotice: true }

const key = (id: number, description: string, made_by_key_id: number | null = null) =>
  ({ id, description, made_by_key_id, key_prefix: `avreg_${id}`, is_active: true, scopes: ['*'], created_at: `2027-01-0${id}T00:00:00Z`, expires_at: null })
const KEYS = () => [key(1, 'root'), key(2, 'child', 1), key(3, 'grandchild', 2), key(4, 'other'), key(5, 'orphan', 99)]

beforeEach(() => {
  h.list.mockReset().mockImplementation(async () => KEYS())
  h.get.mockReset().mockImplementation(async (url: string) => ({ data: String(url).includes('api-keys') ? KEYS() : {} }))
  h.del.mockReset().mockResolvedValue({ also_revoked: 2 })
  h.cdel.mockReset().mockResolvedValue({ data: { also_revoked: 2 } })
  h.notify.mockReset(); h.success.mockReset()
  vi.stubGlobal('fetch', vi.fn(async () => ({ ok: false, status: 404, json: async () => ({}) })))
})

describe('92-CN: the keys a key made', () => {
  it('are followed through the whole chain, and a maker that is not listed is named by its number', () => {
    expect(keysMadeBy(KEYS(), 1).sort()).toEqual([2, 3])
    expect(keysMadeBy(KEYS(), 4)).toEqual([])
    expect(keysMadeBy([key(1, 'a', 2), key(2, 'b', 1)], 1)).toEqual([2])
    expect(makerName(KEYS(), 1)).toBe('root')
    expect(makerName(KEYS(), 99)).toBe('#99')
  })

  it('the five lines stand in all nine bundles', () => {
    const locales = import.meta.glob('../i18n/locales/*.json', { eager: true, import: 'default' }) as Record<string, any>
    expect(Object.keys(locales)).toHaveLength(9)
    for (const [file, bundle] of Object.entries(locales)) {
      expect(bundle.apiKeys.made.by, file).toContain('{name}')
      expect(bundle.apiKeys.made.also, file).toContain('{n}')
      expect(bundle.apiKeys.made.done, file).toContain('{n}')
    }
  })
})

async function apiKeysPage() {
  const w = mount(ApiKeys, { global: { stubs } })
  await flushPromises()
  return w
}
const openDelete = async (w: ReturnType<typeof mount>, at: number) => {
  await w.findAll('button[title="Delete API key"]')[at].trigger('click'); await flushPromises()
}
const confirmDeleteButton = async (w: ReturnType<typeof mount>) => {
  const all = w.findAll('button').filter(b => /delete/i.test(b.text()))
  await all[all.length - 1].trigger('click'); await flushPromises()
}

describe('92-CN: the API keys page', () => {
  it('names the maker of each made key', async () => {
    const w = await apiKeysPage()
    expect(w.findAll('[data-testid="ak-made-by"]').map(p => p.text())).toEqual(['made by root', 'made by child', 'made by #99'])
  })

  it('offers the keys it made, sends the wish only when ticked, and takes them off the list', async () => {
    const w = await apiKeysPage()
    await openDelete(w, 0)
    expect(w.text()).toContain('Also revoke the keys it made (2)')
    await w.find('[data-testid="ak-delete-also-made"]').setValue(true)
    await confirmDeleteButton(w)
    expect(h.del).toHaveBeenCalledWith('1', true)
    expect(w.findAll('[data-testid="ak-made-by"]').map(p => p.text())).toEqual(['made by #99'])
    expect(h.notify).toHaveBeenCalledWith(expect.objectContaining({ message: expect.stringContaining('revoked with it: 2.') }))
  })

  it('leaves them when the box is not ticked, and offers nothing for a key that made none', async () => {
    const w = await apiKeysPage()
    await openDelete(w, 0)
    await confirmDeleteButton(w)
    expect(h.del).toHaveBeenCalledWith('1', false)
    expect(w.findAll('[data-testid="ak-made-by"]')).toHaveLength(3)
    await openDelete(w, 2)
    expect(w.find('[data-testid="ak-delete-also-made"]').exists()).toBe(false)
  })
})

describe('92-CN: the key list in Settings', () => {
  async function settingsKeys() {
    const w = mount(Settings, { global: { stubs } })
    await flushPromises()
    await vi.waitFor(() => expect(w.findAll('.st-key-row').length).toBe(5))
    return w
  }
  const revoke = async (w: ReturnType<typeof mount>, name: string) => {
    const row = w.findAll('.st-key-row').find(r => r.find('.st-key-desc').text() === name)!
    await row.find('button').trigger('click'); await flushPromises()
  }
  const confirm = async (w: ReturnType<typeof mount>) => {
    w.findAllComponents(ConfirmActionModal).find(m => m.props('show'))!.vm.$emit('confirm', ''); await flushPromises()
  }

  it('names the maker, offers the made keys and revokes them with the ticked box', async () => {
    const w = await settingsKeys()
    expect(w.findAll('[data-testid="st-key-made-by"]').map(p => p.text().replace(/^·\s*/, '')).sort()).toEqual(['made by #99', 'made by child', 'made by root'])
    await revoke(w, 'root')
    expect(w.text()).toContain('Also revoke the keys it made (2)')
    await w.find('[data-testid="st-revoke-also-made"]').setValue(true)
    await confirm(w)
    expect(h.cdel).toHaveBeenCalledWith('/auth/api-keys/1', { params: { also_made: true } })
    expect(w.findAll('.st-key-row').map(r => r.find('.st-key-desc').text()).sort()).toEqual(['orphan', 'other'])
    expect(h.success.mock.calls[0][1]).toContain('revoked with it: 2.')
  })

  it('sends no wish without the tick', async () => {
    const w = await settingsKeys()
    await revoke(w, 'root')
    await confirm(w)
    expect(h.cdel).toHaveBeenCalledWith('/auth/api-keys/1')
    expect(w.findAll('.st-key-row')).toHaveLength(4)
  })
})
