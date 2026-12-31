import { describe, it, expect, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

// 91-DL: before the deletion is asked for, Settings says what happens to the lines in OurChat, and how long a backup keeps one
// only where the registry says a number.
const h = vi.hoisted(() => ({ days: 0 }))
vi.mock('@/services/api/client', () => {
  const get = vi.fn(async (url: string) => ({
    data: String(url).includes('deletion-status')
      ? { deletion_status: null, deletion_requested_at: null, anonymizes_at: null, cooling_off_days: 14, chat_backup_keep_days: h.days }
      : String(url).includes('api-keys') ? [] : {},
  }))
  const c = { get, post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() }
  return { apiClient: c, default: c }
})
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ user: { developer_id: 1, email: 'dev@example.org', is_admin: false }, token: 'tok', isAdmin: false, refreshProfile: vi.fn() }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showError: vi.fn(), showSuccess: vi.fn(), showInfo: vi.fn(), showWarning: vi.fn() }) }))
vi.mock('@/services/api/inviteCodes', () => ({ getRegistrationConfig: vi.fn().mockResolvedValue({}) }))
vi.mock('vue-router', () => ({
  useRoute: () => ({ query: { tab: 'security' }, path: '/settings' }),
  useRouter: () => ({ replace: vi.fn().mockResolvedValue(undefined), push: vi.fn().mockResolvedValue(undefined) }),
}))

import Settings from './Settings.vue'

const opts = {
  global: {
    stubs: { Icon: true, MultiFrameConsole: true, TwoFactorSettings: true, ConfirmActionModal: true, ThemeStudio: true,
      NotificationsPanel: true, PocketNotificationLog: true, InvitationsPanel: true, SpendApprovalsPanel: true,
      UserAvatar: true, McpAuditLogPanel: true, Teleport: true, teleport: true, RouterLink: true },
  },
}

async function said(days: number): Promise<string> {
  h.days = days
  const w = mount(Settings, opts)
  await flushPromises()
  const text = w.find('[data-testid="st-danger-chat"]').text()
  w.unmount()
  return text
}

describe('the delete panel says what happens to the lines in OurChat', () => {
  it('says it before the button, and no number where none is set', async () => {
    const text = await said(0)
    expect(text).toContain('What you and your agents wrote in OurChat is erased within a day after that.')
    expect(text).toContain('stays until the dispute has ended.')
    expect(text).not.toContain('Backups keep')
  })

  it('says how long a backup keeps a line where the registry says it', async () => {
    expect(await said(35)).toContain('Backups keep such a line until they run out, here after 35 days.')
  })
})
