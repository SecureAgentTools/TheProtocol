import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/**
 * V0684 84-DA: the device list names each device as the approvals do, so the device a way out names (remove the device
 * you cannot reach, with a code from the authenticator app) is the one found here.
 *
 * - A row with only the name every unnamed device was once given ("This device"), or with none, is "A device with no
 *   name": on any other device, "This device" read as that one.
 * - A row that holds an enrolled key carries what the approver lines say of it (phone or desk, when its key was
 *   enrolled, when it last signed), to be matched to them.
 * - The row whose key this browser holds is marked "this device", and only that one.
 *
 * BASE (fe0bba062): the label as stored ("This device", or "(unlabeled)"), nothing of the key, no mark.
 */
const h = vi.hoisted(() => ({ listMine: vi.fn(), localCred: null as string | null }))
vi.mock('@/composables/useCockpitBus', () => ({ useCockpitBus: () => {} }))
vi.mock('@/services/api/developer', () => ({ developerApi: { createApiKey: vi.fn(), listApiKeys: vi.fn().mockResolvedValue([]), deleteApiKey: vi.fn() } }))   // 87-PP: the page lists the account's pairings too
vi.mock('@/services/api/devicePush', () => ({
  devicePushApi: { getConfig: vi.fn().mockResolvedValue({}), listMine: h.listMine, remove: vi.fn() },
  randomNtfyTopic: () => 'pf-topic',
}))
vi.mock('qrcode', () => ({ default: { toCanvas: vi.fn() } }))
vi.mock('@/composables/useFrames', async () => {
  const { ref } = await import('vue')
  return { useFrames: () => ({ localCurrency: ref('ECU') }) }
})
vi.mock('@/composables/usePocketLock', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/composables/usePocketLock')>()),
  pocketCredentialId: () => h.localCred, noteConfirmKey: vi.fn(), forgetConfirmKey: vi.fn(),
}))

import PocketFrame from './PocketFrame.vue'

// the paired key that is out of reach: the registry gave it the name every unnamed device was once given
const OLD_KEY = { id: 11, platform: 'web', rail: 'local', target: 'device:k1', label: 'This device', enabled: true,
  webauthn_enrolled: true, webauthn_credential_id: 'KEY_OLD', webauthn_enrolled_at: '2026-12-05T09:12:00Z', form: null,
  last_signed_at: null }
// this browser's own enrolled key, with a name of its own
const DESK = { id: 12, platform: 'web', rail: 'local', target: 'device:k2', label: 'Chrome on Linux', enabled: true,
  webauthn_enrolled: true, webauthn_credential_id: 'KEY_DESK', webauthn_enrolled_at: '2026-12-01T08:00:00Z', form: 'desk',
  last_signed_at: '2026-12-10T18:30:00Z' }
// a push subscription that holds no key and has no name
const PUSH = { id: 13, platform: 'android', rail: 'ntfy', target: 'pf-topic-x', label: null, enabled: true }

const stubs = { Icon: true, ReadFailedNotice: true, teleport: true, Teleport: true, ConfirmActionModal: true }
async function open() {
  const w = mount(PocketFrame, { global: { stubs } })
  await flushPromises()
  return w
}
const titles = (w: ReturnType<typeof mount>) => w.findAll('.pf-dev-title').map((e) => e.text())
const facts = (w: ReturnType<typeof mount>, id: number) => w.find(`[data-testid="pf-key-facts-${id}"]`)

describe('the device list names each device as the approvals do', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    h.listMine.mockReset().mockResolvedValue({ devices: [OLD_KEY, DESK, PUSH] })
    h.localCred = 'KEY_DESK'
  })

  it('a device with only the shared name, or none, is a device with no name; a named one keeps its name', async () => {
    const w = await open()
    const [old, desk, push] = titles(w)
    expect(old, 'never "This device" for a device this one is not').toMatch(/^A device with no name /)
    expect(desk).toMatch(/^Chrome on Linux /)
    expect(push).toMatch(/^A device with no name /)
    w.unmount()
  })

  it('a row holding an enrolled key says what the approvals say of it, to be matched to them', async () => {
    const w = await open()
    expect(facts(w, 11).exists(), 'the key that is out of reach: what is known of it').toBe(true)
    const old = facts(w, 11).text()
    expect(old.startsWith('phone or desk · enrolled ')).toBe(true)
    expect(old).toContain('2026')
    expect(old.endsWith(' · no use recorded')).toBe(true)
    expect(facts(w, 12).text()).toContain('desk · enrolled ')
    expect(facts(w, 12).text()).toContain(' · last used ')
    expect(facts(w, 13).exists(), 'a push subscription holds no key').toBe(false)
    w.unmount()
  })

  it('the row whose key this browser holds is marked, and only that one', async () => {
    const w = await open()
    expect(w.find('[data-testid="pf-this-device-12"]').exists(), "this browser's own key").toBe(true)
    expect(w.findAll('[data-testid^="pf-this-device-"]').length).toBe(1)
    w.unmount()
    h.localCred = null   // a browser that holds no key marks no row
    const w2 = await open()
    expect(w2.findAll('[data-testid^="pf-this-device-"]').length).toBe(0)
    w2.unmount()
  })
})
