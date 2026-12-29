/** V0689 89-LI: a signed-out phone can refuse a sign-in as well as approve it, with the same proof. */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ challenge: vi.fn(), approveDirect: vi.fn(), deny: vi.fn(), denyDirect: vi.fn(), sign: vi.fn(), signedIn: false }))
vi.mock('vue-router', () => ({ useRoute: () => ({ query: { id: 'lgn_one' } }) }))
vi.mock('@/services/api/pushLogin', () => ({
  pushLoginApi: { challenge: h.challenge, detail: h.challenge, approveDirect: h.approveDirect, deny: h.deny, denyDirect: h.denyDirect },
}))
vi.mock('@/services/cockpit/thisDeviceKey', () => ({ signWithThisDevice: h.sign }))
vi.mock('@/services/auth', () => ({ authService: { isAuthenticated: () => h.signedIn } }))

import PocketApproveLogin from './PocketApproveLogin.vue'

const assertion = { credential_id: 'c', authenticator_data: 'a', client_data_json: 'j', signature: 's' }

async function screen() {
  const w = mount(PocketApproveLogin, { global: { stubs: { Icon: true } } })
  await flushPromises()
  return w
}
async function press(w: any, cls: string) { await w.find(cls).trigger('click'); await flushPromises() }

beforeEach(() => {
  h.signedIn = false
  h.challenge.mockReset().mockResolvedValue({ challenge_hash: 'hash-one', requested_ip: '198.51.100.7', expires_at: new Date(Date.now() + 90_000).toISOString() })
  h.deny.mockReset().mockResolvedValue({ ok: true, status: 'denied' })
  h.denyDirect.mockReset().mockResolvedValue({ ok: true, status: 'denied' })
  h.sign.mockReset().mockResolvedValue({ assertion })
})
let w: any
afterEach(() => { w?.unmount() })

describe('no needs no more than yes', () => {
  it('signed out, deny takes the fingerprint and goes the way without a session', async () => {
    w = await screen()
    await press(w, '.pal-no')
    expect(h.sign).toHaveBeenCalledTimes(1)
    expect(h.sign.mock.calls[0][0]).toBe('hash-one')
    expect(h.denyDirect).toHaveBeenCalledWith('lgn_one', assertion)
    expect(h.deny).not.toHaveBeenCalled()
    expect(w.find('.pal-msg').text()).toMatch(/denied/i)
  })

  it('signed in, deny stays one press', async () => {
    h.signedIn = true
    w = await screen()
    await press(w, '.pal-no')
    expect(h.deny).toHaveBeenCalledWith('lgn_one')
    expect(h.sign).not.toHaveBeenCalled()
    expect(h.denyDirect).not.toHaveBeenCalled()
  })

  it('signed in as another account, deny takes the fingerprint instead of saying it was done', async () => {
    h.signedIn = true
    h.deny.mockRejectedValueOnce(Object.assign(new Error('Unknown approval'), { response: { status: 404 } }))
    w = await screen()
    await press(w, '.pal-no')
    expect(h.denyDirect).toHaveBeenCalledWith('lgn_one', assertion)
    expect(w.find('.pal-msg').text()).toMatch(/denied/i)
  })

  it('any other failure of the signed-in refusal is said, not turned into a fingerprint', async () => {
    h.signedIn = true
    vi.spyOn(console, 'error').mockImplementation(() => {})
    h.deny.mockRejectedValueOnce(Object.assign(new Error('boom'), { response: { status: 500 } }))
    w = await screen()
    await press(w, '.pal-no')
    expect(h.denyDirect).not.toHaveBeenCalled()
    expect(w.find('.pal-msg').text()).toMatch(/deny failed/i)
  })

  it('a fingerprint not given sends nothing and can be asked again', async () => {
    h.sign.mockRejectedValueOnce(new DOMException('not allowed', 'NotAllowedError'))
    w = await screen()
    await press(w, '.pal-no')
    expect(h.denyDirect).not.toHaveBeenCalled()
    expect(w.find('.pal-msg').text()).toMatch(/nothing was sent/i)
    expect((w.find('.pal-no').element as HTMLButtonElement).disabled).toBe(false)
  })
})
