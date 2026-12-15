/**
 * V0685 85-PM (design 84-PM section 5): the Menu is a search that finds every capability, GO TO (the places that are not on the tab bar,
 * Customize beside the heading), HELP (contact support, the app tour), APP (Settings, the full console) and Sign out: eleven rows at most
 * in Basic. A place on the bar leaves Go to. BASE (V0684 cut): the More page, a long list of settings with five groups.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'

const h = vi.hoisted(() => ({
  route: null as any, push: vi.fn(async () => {}), get: vi.fn(), put: vi.fn(), post: vi.fn(), logout: vi.fn(async () => {}),
  tour: vi.fn(), mode: vi.fn(), desk: null as any,
}))
vi.mock('vue-router', () => ({ useRoute: () => h.route, useRouter: () => ({ push: h.push }) }))
vi.mock('@/services/api/client', () => ({
  default: { get: (...a: unknown[]) => h.get(...a), put: (...a: unknown[]) => h.put(...a), post: (...a: unknown[]) => h.post(...a) },
  apiClient: { get: (...a: unknown[]) => h.get(...a), put: (...a: unknown[]) => h.put(...a), post: (...a: unknown[]) => h.post(...a) },
}))
vi.mock('@/services/auth', () => ({ authService: { isAuthenticated: () => true } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ user: { email: 'mira@example.test' }, logout: h.logout }) }))
vi.mock('@/views/Tutorials/guided/tourStore', () => ({ useGuidedTourStore: () => ({ start: h.tour }) }))
vi.mock('@/services/uiMode', async (importOriginal) => ({ ...(await importOriginal<Record<string, unknown>>()), rememberUiMode: (m: string) => h.mode(m) }))
vi.mock('@/composables/useRegistryConfig', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>()
  const { ref } = await import('vue')
  h.desk = ref(true)
  return { ...actual, useRegistryConfig: () => ({ cockpitDeskEnabled: h.desk }) }
})

import PocketMenu from './PocketMenu.vue'
import { _resetPocketMenu } from '@/composables/usePocketMenu'

const link = { props: ['to'], template: '<a :href="typeof to === \'string\' ? to : JSON.stringify(to)"><slot /></a>' }
const stubs = { Icon: true, RouterLink: link, 'router-link': link }

async function menu(query: Record<string, string> = {}) {
  h.route = reactive({ path: '/pocket/menu', query })
  const w = mount(PocketMenu, { global: { stubs } })
  await flushPromises()
  return w
}
const goTo = (w: Awaited<ReturnType<typeof menu>>) => w.findAll('[data-testid^="pmn-go-"]').map((r) => r.attributes('data-testid')!.replace('pmn-go-', ''))

beforeEach(() => {
  localStorage.clear(); _resetPocketMenu()
  h.push.mockClear(); h.logout.mockClear(); h.tour.mockClear(); h.mode.mockClear(); h.post.mockReset()
  h.get.mockReset().mockResolvedValue({ data: { value: null } })
  h.put.mockReset().mockResolvedValue({ data: {} })
  h.desk.value = true
})

describe('Basic', () => {
  it('Go to lists every place that is not on the bar, with the same words as the bar and the page titles', async () => {
    const w = await menu()
    expect(goTo(w)).toEqual(['market', 'work', 'agents', 'orgs', 'governance', 'desk'])
    const text = w.find('[data-testid="pmn-goto"]').text()
    for (const word of ['Market', 'Work', 'Agents', 'Organizations', 'Governance', 'Desk']) expect(text).toContain(word)
    expect(text).not.toContain('Chat')
  })

  it('each row goes where its tab would: the places\' own addresses', async () => {
    const w = await menu()
    const hrefs = Object.fromEntries(w.findAll('[data-testid^="pmn-go-"]').map((r) => [r.attributes('data-testid'), r.attributes('href')]))
    expect(hrefs).toEqual({
      'pmn-go-market': '/pocket/trade', 'pmn-go-work': '/pocket/payments', 'pmn-go-agents': '/pocket/agents',
      'pmn-go-orgs': '/pocket/orgs', 'pmn-go-governance': '/pocket/governance', 'pmn-go-desk': '/desk',
    })
  })

  it('the desk is listed only where the registry serves one', async () => {
    h.desk.value = false
    const w = await menu()
    expect(goTo(w)).not.toContain('desk')
  })

  it('is eleven rows or fewer (the design\'s own count)', async () => {
    const w = await menu()
    const rows = w.findAll('.pm-item')
    expect(rows.length).toBeLessThanOrEqual(11)
    expect(rows.length).toBeGreaterThanOrEqual(10)
  })

  it('Customize sits beside the Go to heading and opens the editor', async () => {
    const w = await menu()
    expect(w.find('[data-testid="pmn-customize"]').attributes('href')).toBe('/pocket/customize')
    expect(w.find('[data-testid="pmn-customize"]').text()).toBe('Customize')
  })

  it('Help has Contact support and the App tour; App has Settings and the Full console; then Sign out', async () => {
    const w = await menu()
    expect(w.find('[data-testid="pm-support"]').exists()).toBe(true)
    expect(w.find('[data-testid="pmn-tour"]').exists()).toBe(true)
    expect(w.find('[data-testid="pmn-settings"]').attributes('href')).toBe('/pocket/settings')
    expect(w.find('[data-testid="pmn-console"]').attributes('href')).toBe('#/mission-control')
    expect(w.find('[data-testid="pmn-signout"]').exists()).toBe(true)
  })

  it('what moved out is not here: no emergency row, no approvals row, no notification history, no organizations row beside Settings', async () => {
    const w = await menu()
    const text = w.text()
    for (const gone of ['Emergency', 'freeze', 'Approvals', 'Notification history', 'Devices & alerts', 'Biometric lock', 'Advanced mode']) expect(text).not.toContain(gone)
  })
})

describe('Custom', () => {
  it('a place on the bar leaves Go to, and returns when it leaves the bar', async () => {
    h.get.mockResolvedValue({ data: { value: { v: 1, places: ['market', 'chat'] } } })
    const w = await menu()
    expect(goTo(w)).toEqual(['work', 'agents', 'orgs', 'governance', 'desk'])
    expect(goTo(w)).not.toContain('market')
    expect(goTo(w)).not.toContain('chat')
  })
})

describe('Search everything', () => {
  it('finds a capability by name and opens it at its home, saying where that is', async () => {
    const w = await menu()
    await w.find('[data-testid="pmn-search"]').setValue('biom')
    const r = w.find('[data-testid="pmn-result-biometric"]')
    expect(r.exists()).toBe(true)
    expect(r.attributes('href')).toBe('/pocket/settings')
    expect(r.text()).toContain('Biometric lock')
    expect(r.text()).toContain('Menu, Settings, This device')
    expect(w.find('[data-testid="pmn-goto"]').exists(), 'the list gives way to the results').toBe(false)
  })

  it('the emergency freeze is found by its words and opens its confirmation', async () => {
    const w = await menu()
    await w.find('[data-testid="pmn-search"]').setValue('panic')
    expect(w.find('[data-testid="pmn-result-freeze"]').attributes('href')).toBe('/pocket/approvals?panic=1')
  })

  it('says so when nothing is found, and an empty box shows the list again', async () => {
    const w = await menu()
    await w.find('[data-testid="pmn-search"]').setValue('zzzzzz')
    expect(w.find('[data-testid="pmn-none"]').exists()).toBe(true)
    await w.find('[data-testid="pmn-search"]').setValue('')
    expect(w.find('[data-testid="pmn-none"]').exists()).toBe(false)
    expect(w.find('[data-testid="pmn-goto"]').exists()).toBe(true)
  })

  it('does not offer the desk where the registry has none', async () => {
    h.desk.value = false
    const w = await menu()
    await w.find('[data-testid="pmn-search"]').setValue('desk')
    expect(w.find('[data-testid="pmn-result-desk"]').exists()).toBe(false)
  })

  it('the full console result records the mode the way its row does', async () => {
    const w = await menu()
    await w.find('[data-testid="pmn-search"]').setValue('console')
    await w.find('[data-testid="pmn-result-console"]').trigger('click')
    expect(h.mode).toHaveBeenCalledWith('advanced')
  })
})

describe('Help and App', () => {
  it('Contact support opens its form; a ticket goes to the support rail and lands in its thread', async () => {
    h.post.mockResolvedValue({ data: { conversation_id: 'c42' } })
    const w = await menu()
    expect(w.find('[data-testid="pm-support-box"]').exists()).toBe(false)
    await w.find('[data-testid="pm-support"]').trigger('click')
    await w.find('[data-testid="pm-support-subject"]').setValue('Locked out')
    await w.find('[data-testid="pm-support-body"]').setValue('It will not let me in')
    await w.find('[data-testid="pm-support-send"]').trigger('click')
    await flushPromises()
    expect(h.post).toHaveBeenCalledWith('/chat/support/open', { subject: 'Locked out', message: 'It will not let me in' })
    expect(h.push).toHaveBeenCalledWith('/pocket/ourchat/c42')
  })

  it('a link with ?help=support opens the form at once (the chat settings\' support door)', async () => {
    const w = await menu({ help: 'support' })
    expect(w.find('[data-testid="pm-support-box"]').exists()).toBe(true)
  })

  it('the app tour replays the Pocket walkthrough', async () => {
    const w = await menu()
    await w.find('[data-testid="pmn-tour"]').trigger('click')
    expect(h.tour).toHaveBeenCalledWith('pocket')
  })

  it('the full console row records the mode and is a link to the console', async () => {
    const w = await menu()
    await w.find('[data-testid="pmn-console"]').trigger('click')
    expect(h.mode).toHaveBeenCalledWith('advanced')
  })

  it('Sign out signs out, says who is signed in, and goes to the login', async () => {
    const w = await menu()
    expect(w.find('[data-testid="pmn-signout"]').text()).toContain('mira@example.test')
    await w.find('[data-testid="pmn-signout"]').trigger('click')
    await flushPromises()
    expect(h.logout).toHaveBeenCalled()
    expect(h.push).toHaveBeenCalledWith('/login')
  })
})
