import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

/**
 * V0683 83-DW: the account's device removals that wait, and the cancel any of its enrolled devices gives.
 *
 * A removal no enrolled device confirmed waits a day. Each is listed with the devices it removes, when, and how it was
 * asked; "Cancel this removal" takes an enrolled device's fingerprint (the registry answers 428, device only): on a
 * device that holds an enrolled key it is confirmed right here, elsewhere the dialog points to Approvals on another
 * enrolled device and sends the cancel once that one approved. Screens read their devices again when a removal is
 * asked, cancelled or carried out anywhere on the account.
 * BASE (V0683 83-PC, 12c6a3c84): no such list (this file cannot import it).
 * The registry says whether its cancel cancelled anything: one that found the removal gone meanwhile (carried out, or
 * cancelled elsewhere) is said as such, and a refusal sent as an object's JSON text is said in its words.
 * BASE (4b8942a6a): every answer read as cancelled; the JSON text was shown as it came.
 * V0683 83-DX: a cancel that met the removal at its time names the devices it kept and the ones the removal already took;
 * the dialog carries no "declined" text (its prompt cannot be declined).
 * BASE (a089184e7): such a cancel read as a whole cancel; the dialog carried a declined text no answer could show.
 * V0684 84-DA: a sentence that opens with a device with no name starts with a capital, as the approver lines name it;
 * a name a person chose stays as they wrote it.
 * BASE (fe0bba062): "a device with no name is removed from your account ..." in lower case.
 */
const h = vi.hoisted(() => ({
  cancel: vi.fn(), devApprove: vi.fn(), check: vi.fn(), canSign: false,
  bus: [] as Record<string, (d: any) => void>[],
}))
vi.mock('@/services/api/liability', () => ({
  liabilityApi: { cancelDeviceRemoval: h.cancel, pendingChallenges: vi.fn(async () => ({ challenges: [{ id: 'lch_c' }] })) },
}))
vi.mock('@/composables/useThisDeviceApproval', async () => {
  const { ref } = await import('vue')
  return {
    useThisDeviceApproval: () => {
      const canSign = ref(false)
      return { canSign, known: ref(true), mayHoldKey: ref(false), approve: h.devApprove,
               check: h.check.mockImplementation(async () => { canSign.value = h.canSign; return h.canSign }) }
    },
  }
})
vi.mock('@/composables/useCockpitBus', () => ({ useCockpitBus: (hs: Record<string, (d: any) => void>) => { h.bus.push(hs) } }))

import WaitingRemovals from './WaitingRemovals.vue'
import type { RemovalGroup } from '@/services/cockpit/deviceKey'

const DAY = 86_400_000
const REMOVAL: RemovalGroup = {
  id: 'drm_a', kind: 'revoke_key', via: 'totp', requestedAt: new Date().toISOString(),
  dueAt: new Date(Date.now() + DAY).toISOString(), devices: [{ id: 5, name: 'Phone A' }, { id: 6, name: null }],
}
const stepUp = () => Object.assign(new Error('Request failed with status code 428'), {
  response: { status: 428, data: { error: 'step_up_required', step_up: {
    reason: 'waiting for an enrolled device', challenge_id: 'lch_c', challenge_hash: 'cc', methods: ['device'],
    expires_at: new Date(Date.now() + 120_000).toISOString(), facts: { action: 'device_removal.cancel' } } } },
})
const stubs = { Icon: true, Teleport: true, teleport: true }

function open(removals: RemovalGroup[] = [REMOVAL]) {
  return mount(WaitingRemovals, { props: { removals }, global: { stubs } })
}
async function pressCancel(w: ReturnType<typeof open>) {
  await w.find('[data-testid="wr-cancel-drm_a"]').trigger('click')
  await flushPromises()
}

describe("the account's waiting device removals", () => {
  beforeEach(() => {
    h.cancel.mockReset(); h.devApprove.mockReset(); h.check.mockReset(); h.canSign = false; h.bus.length = 0
  })

  it('each one is listed with the devices it removes, when, and how it was asked', () => {
    const w = open()
    const row = w.find('[data-testid="wr-removal-drm_a"]').text()
    expect(w.find('[data-testid="wr-removals"]').text()).toContain('A device removal waits')
    expect(row).toContain('Phone A, a device with no name stops confirming actions for you on ')
    expect(row).toContain('It was asked with your authenticator code.')
    expect(row).toContain('Not you? Cancel it')
    const admin = open([{ ...REMOVAL, id: 'drm_b', kind: 'delete', via: 'admin' }, { ...REMOVAL, id: 'drm_c' }])
    expect(admin.find('[data-testid="wr-removals"]').text()).toContain('2 device removals wait')
    expect(admin.find('[data-testid="wr-removal-drm_b"]').text()).toContain('is removed from your account')
    expect(admin.find('[data-testid="wr-removal-drm_b"]').text()).toContain('Support asked it, as an account recovery.')
  })

  it('a sentence that opens with a device with no name starts with a capital; a chosen name stays as written', () => {
    const w = open([{ ...REMOVAL, kind: 'delete', devices: [{ id: 6, name: null }] }])
    expect(w.find('[data-testid="wr-removal-drm_a"]').text()).toContain('A device with no name is removed from your account on ')
    const named = open([{ ...REMOVAL, devices: [{ id: 5, name: 'pixel of mine' }, { id: 6, name: null }] }])
    expect(named.find('[data-testid="wr-removal-drm_a"]').text())
      .toContain('pixel of mine, a device with no name stops confirming actions for you on ')
  })

  it('nothing is shown while nothing waits', () => {
    expect(open([]).find('[data-testid="wr-removals"]').exists()).toBe(false)
  })

  it("on a device that holds an enrolled key the cancel is confirmed here, then sent with that confirmation", async () => {
    h.canSign = true
    h.cancel.mockRejectedValueOnce(stepUp()).mockResolvedValue({ ok: true, removal_id: 'drm_a', cancelled: true, devices: [] })
    h.devApprove.mockResolvedValue(undefined)
    const w = open()
    await pressCancel(w)
    expect(h.cancel).toHaveBeenCalledWith('drm_a')
    expect(w.find('[data-testid="stepup-confirm"]').exists(), 'the console asks').toBe(true)
    expect(w.find('[data-testid="stepup-code"]').exists(), 'a code never cancels a removal').toBe(false)
    await w.find('[data-testid="stepup-sign-here"]').trigger('click')
    await flushPromises()
    expect(h.devApprove).toHaveBeenCalledWith(expect.objectContaining({ challengeId: 'lch_c' }))
    expect(h.cancel).toHaveBeenLastCalledWith('drm_a', { challenge_id: 'lch_c' })
    expect(w.find('[data-testid="stepup-confirm"]').exists(), 'the dialog closes').toBe(false)
    expect(w.find('[data-testid="wr-msg"]').text()).toContain('The removal was cancelled')
    expect(w.emitted('changed'), 'the devices are read again').toHaveLength(1)
  })

  it('on a device that cannot sign, Approvals on another enrolled device is named, and the cancel is sent once that one approved', async () => {
    h.cancel.mockRejectedValueOnce(stepUp()).mockResolvedValue({ ok: true, removal_id: 'drm_a', cancelled: true, devices: [] })
    const w = open()
    await pressCancel(w)
    expect(w.find('[data-testid="stepup-sign-here"]').exists()).toBe(false)
    expect(w.find('[data-testid="stepup-approvals-door"]').exists()).toBe(true)
    expect(h.cancel).toHaveBeenCalledTimes(1)
    w.findComponent({ name: 'StepUpConfirm' }).vm.$emit('approved', 'lch_c')
    await flushPromises()
    expect(h.devApprove).not.toHaveBeenCalled()
    expect(h.cancel).toHaveBeenLastCalledWith('drm_a', { challenge_id: 'lch_c' })
    expect(w.emitted('changed')).toHaveLength(1)
  })

  it('the cancel is said even once nothing waits any more (the devices read again empty the list)', async () => {
    h.canSign = true
    h.cancel.mockRejectedValueOnce(stepUp()).mockResolvedValue({ ok: true, removal_id: 'drm_a', cancelled: true, devices: [] })
    h.devApprove.mockResolvedValue(undefined)
    const w = open()
    await pressCancel(w)
    await w.find('[data-testid="stepup-sign-here"]').trigger('click')
    await flushPromises()
    await w.setProps({ removals: [] })
    expect(w.find('[data-testid="wr-removal-drm_a"]').exists()).toBe(false)
    expect(w.find('[data-testid="wr-msg"]').exists(), 'the confirmation went with the list').toBe(true)
    expect(w.find('[data-testid="wr-msg"]').text()).toContain('The removal was cancelled')
    expect(w.text()).not.toMatch(/removals? waits?/)
  })

  it('a cancel the registry refuses is said, and nothing is read again', async () => {
    h.cancel.mockRejectedValue(Object.assign(new Error('Request failed with status code 404'), {
      response: { status: 404, data: { detail: { message: 'No such removal waits on this account.' } } } }))
    const w = open()
    await pressCancel(w)
    expect(w.find('[data-testid="wr-msg"]').text()).toBe('The removal could not be cancelled: No such removal waits on this account.')
    expect(w.emitted('changed')).toBeUndefined()
  })

  it('a cancel that found nothing left to cancel says so, never that it cancelled', async () => {
    h.canSign = true
    h.cancel.mockRejectedValueOnce(stepUp()).mockResolvedValue({ ok: true, removal_id: 'drm_a', cancelled: false, devices: [] })
    h.devApprove.mockResolvedValue(undefined)
    const w = open()
    await pressCancel(w)
    await w.find('[data-testid="stepup-sign-here"]').trigger('click')
    await flushPromises()
    const said = w.find('[data-testid="wr-msg"]').text()
    expect(said).toContain('This removal was no longer waiting')
    expect(said).not.toContain('The removal was cancelled')
    expect(w.emitted('changed'), 'the devices are read again').toHaveLength(1)
  })

  it('a cancel that met the removal at its time names what it kept and what was already taken', async () => {
    h.canSign = true
    h.cancel.mockRejectedValueOnce(stepUp()).mockResolvedValue({ ok: true, removal_id: 'drm_a', cancelled: true, devices: [5],
      kept: ['Phone A'], no_longer_waiting: ['device 6'] })
    h.devApprove.mockResolvedValue(undefined)
    const w = open()
    await pressCancel(w)
    await w.find('[data-testid="stepup-sign-here"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="wr-msg"]').text())
      .toBe('The removal was cancelled for Phone A. It had already taken effect for device 6. Your devices are told.')
    expect(w.emitted('changed')).toHaveLength(1)
  })

  it("control: a whole cancel says so as before", async () => {
    h.canSign = true
    h.cancel.mockRejectedValueOnce(stepUp()).mockResolvedValue({ ok: true, removal_id: 'drm_a', cancelled: true, devices: [5, 6],
      kept: ['Phone A', 'device 6'], no_longer_waiting: [] })
    h.devApprove.mockResolvedValue(undefined)
    const w = open()
    await pressCancel(w)
    await w.find('[data-testid="stepup-sign-here"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="wr-msg"]').text()).toBe('The removal was cancelled. Your devices are told.')
  })

  it('the dialog carries no declined text: its prompt cannot be declined', async () => {
    h.cancel.mockRejectedValueOnce(stepUp())
    const w = open()
    await pressCancel(w)
    expect(w.findComponent({ name: 'StepUpConfirm' }).props('deniedText')).toBe('')
  })

  it("a refusal sent as an object's JSON text is said in its words", async () => {
    const detail = JSON.stringify({ error: 'removal_unknown', message: 'No such removal waits on this account.' })
    h.cancel.mockRejectedValue(Object.assign(new Error('Request failed with status code 404'), {
      response: { status: 404, data: { detail, error: { detail } } } }))
    const w = open()
    await pressCancel(w)
    expect(w.find('[data-testid="wr-msg"]').text()).toBe('The removal could not be cancelled: No such removal waits on this account.')
  })

  it('a removal asked, cancelled or carried out elsewhere reads the devices again; other cues do not', () => {
    const w = open()
    const cue = (d: any) => h.bus.forEach((hs) => hs['liability.cue']?.(d))
    cue({ kind: 'device.enrol' })
    expect(w.emitted('changed')).toBeUndefined()
    cue({ kind: 'device.removal', status: 'cancelled' })
    expect(w.emitted('changed')).toHaveLength(1)
  })
})
