/**
 * V0681 80-RT (his test on EU, work room 2026-11-30: "it should be greyed out probably for none regulator frames"): the hub greys the
 * regulator officials' tour on a frame whose public config does not state the regulator role, with the reason, for everyone (the
 * administrator who ran it on EU included), and opens it for an administrator on a regulator frame. The real hub is mounted; its own
 * lock rule (isLocked, lockLabel) decides. RED before: the card was open for the administrator on any frame.
 */
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { ref } from 'vue'

const h = vi.hoisted(() => ({ cfg: null as any }))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn(async () => {}) }), useRoute: () => ({ query: {}, path: '/tutorials' }) }))
vi.mock('@/router', () => ({
  default: { push: vi.fn(async () => {}), replace: vi.fn(async () => {}), currentRoute: { value: { path: '/tutorials', fullPath: '/tutorials', query: {} } } },
}))
vi.mock('@/services/api/client', () => ({ apiClient: { get: vi.fn(async () => ({ data: { achievements: [] } })), post: vi.fn(async () => ({ data: {} })) } }))
vi.mock('@/composables/useI18n', () => ({ useI18n: () => ({ t: (k: string, fb?: unknown) => (typeof fb === 'string' ? fb : k), locale: ref('en') }) }))
vi.mock('@/composables/useRegistryConfig', async (orig) => ({
  ...(await orig<typeof import('@/composables/useRegistryConfig')>()),
  useRegistryConfig: () => ({ localCurrency: ref('SBXR'), config: h.cfg }),
}))

import { useAuthStore } from '@/stores/auth'
import TutorialHub from './TutorialHub.vue'

async function hubOn(cfg: Record<string, unknown>, user: Record<string, unknown>) {
  setActivePinia(createPinia())
  h.cfg = ref(cfg)
  ;(useAuthStore() as any).user = user
  const w = mount(TutorialHub, { global: { stubs: { TrackCard: true, Icon: true, ReadFailedNotice: true, RouterLink: true } } })
  await flushPromises()
  const card = w.find('[data-tour-card="regulator-officials"]')
  const visitorCard = w.find('[data-tour-card="regulator-visitor"]')
  return { w, card, visitorCard }
}
// an administrator the person's lock lets through (the superuser holding the regulator flag): only the frame can grey the tour for it
const admin = { id: 1, email: 'admin@example.org', is_admin: true, admin_regulator: true, admin_platform: true }
const member = { id: 7, email: 'm@example.org', is_admin: false }

describe('the hub offers the officials\' tour only on a regulator frame (80-RT)', () => {
  it('a frame that is not a regulator: greyed for the administrator, with the reason', async () => {
    const { w, card } = await hubOn({ regulator_role_enabled: false }, admin)
    expect(card.exists()).toBe(true)
    expect(card.attributes('disabled')).toBeDefined()
    expect(card.classes()).toContain('tour-card--locked')
    expect(card.text()).toContain('This frame is not a regulator')
    expect(card.attributes('title')).toBe('This frame is not a regulator')
    w.unmount()
  })

  it('a config that states nothing: greyed the same way', async () => {
    const { w, card } = await hubOn({}, admin)
    expect(card.attributes('disabled')).toBeDefined()
    expect(card.text()).toContain('This frame is not a regulator')
    w.unmount()
  })

  it('a regulator frame: open for the administrator', async () => {
    const { w, card } = await hubOn({ regulator_role_enabled: true }, admin)
    expect(card.attributes('disabled')).toBeUndefined()
    expect(card.classes()).not.toContain('tour-card--locked')
    expect(card.text()).not.toContain('This frame is not a regulator')
    w.unmount()
  })

  it('the visitor\'s tour: greyed for a member on a frame that is not a regulator, with the reason; open on a regulator frame', async () => {
    const off = await hubOn({ regulator_role_enabled: false }, member)
    expect(off.visitorCard.exists()).toBe(true)
    expect(off.visitorCard.attributes('disabled')).toBeDefined()
    expect(off.visitorCard.text()).toContain('This frame is not a regulator')
    off.w.unmount()
    const on = await hubOn({ regulator_role_enabled: true }, member)
    expect(on.visitorCard.attributes('disabled')).toBeUndefined()
    expect(on.visitorCard.text()).toContain('Start')
    on.w.unmount()
  })

  it('a member\'s tour that names no role stays open on a frame that is not a regulator', async () => {
    const { w } = await hubOn({ regulator_role_enabled: false }, member)
    const guild = w.find('[data-tour-card="guild"]')
    expect(guild.exists()).toBe(true)
    expect(guild.attributes('disabled')).toBeUndefined()
    w.unmount()
  })

  it('a regulator frame: still locked for a member, by the person\'s own lock (80-R1)', async () => {
    const { w, card } = await hubOn({ regulator_role_enabled: true }, member)
    expect(card.attributes('disabled')).toBeDefined()
    expect(card.text()).toContain('Requires admin_regulator')
    w.unmount()
  })
})
