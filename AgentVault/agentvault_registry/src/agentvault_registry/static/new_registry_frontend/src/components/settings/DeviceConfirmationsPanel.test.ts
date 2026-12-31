/**
 * V0684 84-DA: Settings, Approvals lists the account's device confirmations beside its spend approvals.
 *
 * Settings, Approvals said "Nothing waiting on you" while a new device waited for the account's approval: it listed
 * spend approvals only. It now lists the device confirmations too (a new device, a key's removal, an account recovery,
 * the cancel of a waiting removal), each with where it is answered (Approvals on an enrolled device, with that device's
 * fingerprint or screen lock; never a code, never from here), the enrolled devices that answer it, and, for a new
 * device, the way out with the time left of a removal that already waits. Nothing here approves.
 *
 * BASE (fe0bba062): the panel does not exist, and Settings' approvals tab mounts the spend approvals alone.
 */
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const NOW = Date.now()
const iso = (ms: number) => new Date(NOW + ms).toISOString()
const h = vi.hoisted(() => ({ pending: vi.fn(), listMine: vi.fn(), localCred: null as string | null }))
vi.mock('@/services/api/liability', () => ({ liabilityApi: { pendingChallenges: h.pending } }))
vi.mock('@/services/api/devicePush', () => ({ devicePushApi: { listMine: h.listMine } }))
vi.mock('@/composables/usePocketLock', () => ({ pocketCredentialId: () => h.localCred, noteConfirmKey: vi.fn(), forgetConfirmKey: vi.fn() }))

import DeviceConfirmationsPanel from './DeviceConfirmationsPanel.vue'

const prompt = (id: string, action_type: string, action_ref = `${action_type}:x`) => ({
  id, action_type, action_ref, created_at: iso(-60_000), expires_at: iso(60_000), facts: {}, methods: ['device'] })
const DEVICES = [
  { id: 3, label: 'Pixel 9', form: 'phone', webauthn_enrolled: true, webauthn_credential_id: 'P9',
    webauthn_enrolled_at: '2026-12-01T09:00:00Z', last_signed_at: null },
  { id: 4, label: 'Old desk', form: 'desk', webauthn_enrolled: true, webauthn_credential_id: 'D1',
    webauthn_enrolled_at: '2026-11-01T09:00:00Z', last_signed_at: null,
    removal: { id: 'rm_1', kind: 'by_code', via: 'totp', requested_at: iso(-3_600_000), due_at: iso((3 * 60 + 30) * 60_000) } },
]
async function open() {
  const w = mount(DeviceConfirmationsPanel, { global: { stubs: { Icon: true } } })
  await flushPromises()
  await flushPromises()
  return w
}

describe('Settings, Approvals: the device confirmations', () => {
  beforeEach(() => {
    h.localCred = null
    h.listMine.mockReset().mockResolvedValue({ devices: DEVICES, total: 2 })
  })

  it('lists a waiting new device with where and how it is answered, the devices that answer it, and the way out', async () => {
    h.pending.mockReset().mockResolvedValue({ challenges: [prompt('ch-add', 'device_add'), prompt('ch-chat', 'chat.approval')] })
    const w = await open()
    expect(w.findAll('[data-testid^="dcp-row-"]').map((r) => r.attributes('data-testid')), 'device confirmations only')
      .toEqual(['dcp-row-ch-add'])
    const r = w.find('[data-testid="dcp-row-ch-add"]').text()
    expect(r).toContain('A new device asks to be added to your account. Approve it only if you are adding it yourself')
    expect(r).toContain('asked ')
    expect(r).toContain('expires ')
    expect(w.find('[data-testid="dcp-door-ch-add"]').attributes('href')).toBe('#/pocket/approvals')
    expect(w.text()).toContain(
      "with that device's fingerprint or screen lock. A code from your authenticator app does not approve them")
    const approvers = w.findAll('[data-testid="dcp-approvers"] li').map((li) => li.text())
    expect(approvers[0].startsWith('Pixel 9 · phone · enrolled ')).toBe(true)
    expect(approvers[1].startsWith('Old desk · desk · enrolled ')).toBe(true)
    expect(w.find('[data-testid="dcp-way-out"]').text()).toContain('waits 24 hours')
    expect(w.find('[data-testid="dcp-removal-left-rm_1"]').text()).toContain('(3 h 30 min left)')
    expect(w.find('[data-testid="dcp-way-out-door"]').attributes('href')).toBe('#/pocket-frame')
    expect(w.find('button').exists(), 'nothing here approves').toBe(false)
    w.unmount()
  })

  it("a removal's and a recovery's prompt are listed, without the new device's way out", async () => {
    h.pending.mockReset().mockResolvedValue({ challenges: [prompt('ch-rm', 'device_key_remove'),
      prompt('ch-rec', 'device_keys.recovery'), prompt('ch-cx', 'device_removal.cancel')] })
    const w = await open()
    expect(w.findAll('[data-testid^="dcp-row-"]')).toHaveLength(3)
    expect(w.find('[data-testid="dcp-row-ch-rm"]').text()).toContain("A device key's removal waits for your approval")
    expect(w.find('[data-testid="dcp-row-ch-rec"]').text()).toContain('An account recovery waits for your approval')
    expect(w.find('[data-testid="dcp-row-ch-cx"]').text()).toContain('The cancel of a waiting device removal')
    expect(w.find('[data-testid="dcp-way-out"]').exists()).toBe(false)
    w.unmount()
  })

  it("this device's own request says it waits for an enrolled device, with no door to answer it here", async () => {
    h.localCred = 'MINE'
    const { deviceAddTail } = await import('@/services/cockpit/deviceKey')
    const tail = await deviceAddTail('MINE')
    h.pending.mockReset().mockResolvedValue({ challenges: [prompt('ch-own', 'device_add', `device_add:wreg_1:${tail}`)] })
    const w = await open()
    // the panel knows its own request once the digest of this device's key has answered: wait for the words, not for a moment
    await vi.waitFor(() => expect(w.find('[data-testid="dcp-row-ch-own"]').text()).toContain('This device asks to be added to your account.'))
    expect(w.find('[data-testid="dcp-door-ch-own"]').exists()).toBe(false)
    w.unmount()
  })

  it('nothing waiting: says so; a registry without confirmations: the panel is not shown', async () => {
    h.pending.mockReset().mockResolvedValue({ challenges: [] })
    const w = await open()
    expect(w.find('[data-testid="dcp-empty"]').text()).toContain('No device confirmation waits.')
    w.unmount()
    h.pending.mockReset().mockRejectedValue(Object.assign(new Error('404'), { response: { status: 404 } }))
    const off = await open()
    expect(off.find('[data-testid="dcp-root"]').exists()).toBe(false)
    off.unmount()
  })

  it('a failed read says so, and offers it again', async () => {
    h.pending.mockReset().mockRejectedValue(Object.assign(new Error('502'), { response: { status: 502 } }))
    const w = await open()
    expect(w.find('[data-testid="read-failed"]').exists()).toBe(true)
    w.unmount()
  })

  it("Settings' approvals tab mounts it beside the spend approvals", () => {
    const src = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), '..', '..', 'views', 'Settings.vue'), 'utf8')
    const tab = src.slice(src.indexOf("v-if=\"activeTab === 'approvals'\""))
    const block = tab.slice(0, tab.indexOf('</div>\n      </div>') + 20)
    expect(block).toContain('<DeviceConfirmationsPanel />')
    expect(block).toContain('<SpendApprovalsPanel />')
    expect(src).toContain("import DeviceConfirmationsPanel from '@/components/settings/DeviceConfirmationsPanel.vue'")
  })
})
