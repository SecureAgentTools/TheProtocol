import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/**
 * V0683 83-PC: a device whose key the account cannot reach any more can be removed with the account's code.
 * V0683 83-DW: the code is asked in the console's own dialog (StepUpConfirm), never the browser's prompt, and a removal
 * the code confirmed waits 24 hours (the registry answers 202, scheduled): the screen says what happens next. An enrolled
 * device's approval removes it at once, as before.
 *
 * Removing a device that holds a signing key asks for a step-up (428). The registry takes an enrolled device's approval or,
 * where the account has an authenticator app, a current code.
 * BASE (V0683 83-PC, 12c6a3c84): window.prompt asks for the code, and a removal is said as done whatever the answer.
 * The dialog shows the code the registry gave this screen, for the enrolled device that approves the removal to type;
 * a refusal the registry sends as an object's JSON text is said in its words.
 * BASE (4b8942a6a): no code shown; the JSON text shown as it came.
 * V0683 83-DX: a removal's prompt cannot be declined; the dialog's refused text names what refuses one (the approving
 * device typed another code three times).
 * BASE (a089184e7): the dialog said the removal was declined on an enrolled device.
 */
const h = vi.hoisted(() => ({ listMine: vi.fn(), remove: vi.fn(), bus: [] as Record<string, (d: any) => void>[] }))
vi.mock('@/composables/useCockpitBus', () => ({ useCockpitBus: (hs: Record<string, (d: any) => void>) => { h.bus.push(hs) } }))
vi.mock('@/services/api/developer', () => ({ developerApi: { createApiKey: vi.fn(), listApiKeys: vi.fn().mockResolvedValue([]), deleteApiKey: vi.fn() } }))   // 87-PP: the page lists the account's pairings too
vi.mock('@/services/api/devicePush', () => ({
  devicePushApi: { getConfig: vi.fn().mockResolvedValue({}), listMine: h.listMine, remove: h.remove },
  randomNtfyTopic: () => 'pf-topic',
}))
vi.mock('qrcode', () => ({ default: { toCanvas: vi.fn() } }))
vi.mock('@/composables/useFrames', async () => {
  const { ref } = await import('vue')
  return { useFrames: () => ({ localCurrency: ref('ECU') }) }
})

import PocketFrame from './PocketFrame.vue'

const DESK = { id: 5, platform: 'web', rail: 'local', target: 'device:aa', label: 'Chrome on Linux', enabled: true }
const stepUp = (methods: string[], facts: Record<string, unknown> = { action: 'device_key_remove' }) =>
  Object.assign(new Error('Request failed with status code 428'), {
    response: { status: 428, data: { error: 'step_up_required', step_up: {
      reason: 'this device holds a signing key', challenge_id: 'lch_rm1', challenge_hash: 'ab', methods,
      expires_at: new Date(Date.now() + 120_000).toISOString(), facts } } },
  })
const stubs = { Icon: true, ReadFailedNotice: true, teleport: true, Teleport: true,
  ConfirmActionModal: { name: 'ConfirmActionModal', props: ['show', 'message'], emits: ['confirm', 'close'], template: '<div data-testid="cam" />' } }

async function pressRemove() {
  const w = mount(PocketFrame, { global: { stubs } })
  await flushPromises()
  await w.find('button[title="Remove device"]').trigger('click')
  await flushPromises()
  w.findComponent({ name: 'ConfirmActionModal' }).vm.$emit('confirm')
  await flushPromises()
  return w
}

describe('removing a device that holds a signing key', () => {
  let prompt: ReturnType<typeof vi.fn>
  beforeEach(() => {
    setActivePinia(createPinia())
    h.listMine.mockReset().mockResolvedValue({ devices: [DESK] })
    h.remove.mockReset()
    h.bus.length = 0
    prompt = vi.fn().mockReturnValue('123456'); vi.stubGlobal('prompt', prompt)
  })
  afterEach(() => { vi.unstubAllGlobals() })

  const dialog = (w: ReturnType<typeof mount>) => w.find('[data-testid="stepup-confirm"]')
  async function enterCode(w: ReturnType<typeof mount>, code: string) {
    await w.find('[data-testid="stepup-code"]').setValue(code)
    await w.find('[data-testid="stepup-code"]').element.closest('form')!.dispatchEvent(new Event('submit'))
    await flushPromises()
  }

  it("where the registry takes the code, the console's own dialog asks for it, and a removal by code is said to wait 24 hours", async () => {
    const due = new Date(Date.now() + 86_400_000).toISOString()
    h.remove.mockRejectedValueOnce(stepUp(['device', 'totp']))
      .mockResolvedValue({ ok: true, id: 5, scheduled: true, removal: { id: 'drm_1', kind: 'delete', via: 'totp', due_at: due } })
    const w = await pressRemove()
    expect(prompt, 'never the browser prompt').not.toHaveBeenCalled()
    expect(dialog(w).exists(), 'the console asks').toBe(true)
    await enterCode(w, ' 123456 ')
    expect(h.remove).toHaveBeenCalledTimes(2)
    expect(h.remove.mock.calls[1]).toEqual([5, { totp_code: '123456' }])
    expect(dialog(w).exists(), 'the dialog closes').toBe(false)
    expect(w.find('.pf-err').exists(), 'not an error').toBe(false)
    expect(w.find('[data-testid="pf-info"]').text()).toContain('24 hours')
    expect(w.find('[data-testid="pf-info"]').text()).toContain('cancel')
    expect(h.listMine, 'the list is read again').toHaveBeenCalledTimes(2)
    w.unmount()
  })

  it('a code that is not accepted says so in the dialog, and asks for a current one', async () => {
    h.remove.mockRejectedValueOnce(stepUp(['device', 'totp'])).mockRejectedValueOnce(stepUp(['device', 'totp']))
    const w = await pressRemove()
    await enterCode(w, '000000')
    expect(w.find('[data-testid="stepup-error"]').text()).toContain('That code was not accepted')
    expect(dialog(w).exists(), 'still asking').toBe(true)
    w.unmount()
  })

  it('approved on an enrolled device: sent with that approval, and gone at once', async () => {
    h.remove.mockRejectedValueOnce(stepUp(['device', 'totp'])).mockResolvedValue({ ok: true, id: 5 })
    const w = await pressRemove()
    w.findComponent({ name: 'StepUpConfirm' }).vm.$emit('approved', 'lch_rm1')
    await flushPromises()
    expect(h.remove.mock.calls[1]).toEqual([5, { challenge_id: 'lch_rm1' }])
    expect(w.find('[data-testid="pf-info"]').exists(), 'nothing waits').toBe(false)
    expect(dialog(w).exists()).toBe(false)
    w.unmount()
  })

  it("a refused removal is said as the code's mismatch, never as a decline", async () => {
    h.remove.mockRejectedValueOnce(stepUp(['device', 'totp']))
    const w = await pressRemove()
    const said = String(w.findComponent({ name: 'StepUpConfirm' }).props('deniedText'))
    expect(said).toContain('did not match')
    expect(said).not.toMatch(/declined/i)
    w.unmount()
  })

  it('where the registry takes only a device, the dialog asks no code and points to Approvals', async () => {
    h.remove.mockRejectedValueOnce(stepUp(['device']))
    const w = await pressRemove()
    expect(prompt).not.toHaveBeenCalled()
    expect(h.remove).toHaveBeenCalledTimes(1)
    expect(dialog(w).exists()).toBe(true)
    expect(w.find('[data-testid="stepup-code"]').exists(), 'no code field').toBe(false)
    expect(w.find('[data-testid="stepup-approvals-door"]').exists(), 'Approvals on an enrolled device').toBe(true)
    w.unmount()
  })
})

describe("a removal's code and refusals, on Pocket Frame", () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    h.listMine.mockReset().mockResolvedValue({ devices: [DESK] })
    h.remove.mockReset()
    h.bus.length = 0
  })

  it('the dialog shows the code the registry gave this screen, for the approving device to type', async () => {
    h.remove.mockRejectedValueOnce(stepUp(['device', 'totp'], { action: 'device_key_remove', code: 'HWQ-WPH' }))
    const w = await pressRemove()
    expect(w.find('[data-testid="stepup-match-code"]').text()).toContain('HWQ-WPH')
    w.unmount()
  })

  it('a refusal after an enrolled device approved is said in the dialog, in its words', async () => {
    const detail = JSON.stringify({ error: 'device_gone', message: 'This device is not on the account any more.' })
    h.remove.mockRejectedValueOnce(stepUp(['device', 'totp'])).mockRejectedValueOnce(Object.assign(
      new Error('Request failed with status code 404'), { response: { status: 404, data: { detail, error: { detail } } } }))
    const w = await pressRemove()
    w.findComponent({ name: 'StepUpConfirm' }).vm.$emit('approved', 'lch_rm1')
    await flushPromises()
    expect(w.find('[data-testid="stepup-error"]').text()).toBe('This device is not on the account any more.')
    w.unmount()
  })

  it("a refusal sent as an object's JSON text is said in its words", async () => {
    const detail = JSON.stringify({ error: 'removal_waits', message: 'A removal of this device already waits.' })
    h.remove.mockRejectedValue(Object.assign(new Error('Request failed with status code 409'), {
      response: { status: 409, data: { detail, error: { detail } } } }))
    const w = await pressRemove()
    expect(w.find('.pf-err').text()).toBe('A removal of this device already waits.')
    w.unmount()
  })
})

describe('the removals that wait, on Pocket Frame', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    h.listMine.mockReset().mockResolvedValue({ devices: [DESK] })
    h.bus.length = 0
  })

  it('a removal asked elsewhere shows while the page is open (the cue reads the devices again)', async () => {
    const w = mount(PocketFrame, { global: { stubs } })
    await flushPromises()
    expect(w.find('[data-testid="wr-removals"]').exists()).toBe(false)
    h.listMine.mockResolvedValue({ devices: [{ ...DESK, removal: { id: 'drm_7', kind: 'delete', via: 'totp',
      requested_at: new Date().toISOString(), due_at: new Date(Date.now() + 86_400_000).toISOString() } }] })
    h.bus.forEach((hs) => hs['liability.cue']?.({ kind: 'device.removal', status: 'waiting' }))
    await flushPromises()
    expect(w.find('[data-testid="wr-removal-drm_7"]').exists(), 'the waiting removal is not shown').toBe(true)
    w.unmount()
  })
})
