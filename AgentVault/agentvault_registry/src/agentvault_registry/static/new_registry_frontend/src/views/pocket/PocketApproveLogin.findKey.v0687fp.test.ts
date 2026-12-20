import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'

/**
 * V0687 87-FP (A4): the phone's sign-in approval uses the same signer as every screen. The registry hands the keys it will
 * accept for this sign-in with the challenge (no session is needed to read it), so a phone whose note of its key is missing
 * or names a key nobody honours looks among those, in the same fingerprint, instead of ending in an error.
 * BASE (6b7221f3d): the list came with the challenge and was dropped; the phone signed with its note or said it had none.
 */
const h = vi.hoisted(() => ({ challenge: vi.fn(), approveDirect: vi.fn(), sign: vi.fn(), note: null as string | null, noted: vi.fn() }))
const route = reactive({ query: { id: 'lgn_1' } as Record<string, string> })
vi.mock('vue-router', () => ({ useRoute: () => route }))
vi.mock('@/services/api/pushLogin', () => ({ pushLoginApi: { challenge: h.challenge, approveDirect: h.approveDirect, deny: vi.fn() } }))
vi.mock('@/composables/useDeviceSigner', () => ({ useDeviceSigner: () => ({ supported: true, sign: h.sign }) }))
vi.mock('@/composables/usePocketLock', () => ({ pocketCredentialId: () => h.note, noteConfirmKey: (i: string) => h.noted(i), forgetConfirmKey: vi.fn() }))
vi.mock('@/services/auth', () => ({ authService: { isAuthenticated: () => false } }))
import PocketApproveLogin from './PocketApproveLogin.vue'

const answer = (id: string) => ({ credential_id: id, authenticator_data: 'a', client_data_json: 'j', signature: 's' })
const soon = () => new Date(Date.now() + 90_000).toISOString()
const opts = { global: { stubs: { Icon: true } } }
beforeEach(() => {
  h.note = null
  h.challenge.mockReset().mockResolvedValue({ challenge_hash: 'hh', credential_ids: ['DESK', 'P9'], requested_ip: '198.51.100.7', expires_at: soon() })
  h.approveDirect.mockReset().mockResolvedValue({ ok: true })
  h.sign.mockReset(); h.noted.mockReset()
})
const approve = async () => {
  const w = mount(PocketApproveLogin, opts)
  await flushPromises()
  await w.find('.pal-ok').trigger('click')
  await flushPromises()
  return w
}

describe('a signed-out phone approving a sign-in', () => {
  it('with no note it looks among the keys the registry listed, signs with the one that answers, and notes it', async () => {
    h.sign.mockResolvedValue(answer('P9'))
    const w = await approve()
    expect(h.sign).toHaveBeenCalledWith('hh', ['DESK', 'P9'], { internalOnly: true })
    expect(h.approveDirect).toHaveBeenCalledWith('lgn_1', answer('P9'))
    expect(h.noted).toHaveBeenCalledWith('P9')
    expect(w.find('.pal-msg').text()).toMatch(/approved/i)
    w.unmount()
  })

  it('with a note naming a listed key, that key alone is asked for', async () => {
    h.note = 'P9'
    h.sign.mockResolvedValue(answer('P9'))
    await approve()
    expect(h.sign).toHaveBeenCalledWith('hh', 'P9')
  })

  it('an answer that is not one of the listed keys is refused: nothing is sent, nothing is noted, and it is not said as approved', async () => {
    h.sign.mockResolvedValue(answer('SOMEONE_ELSES'))
    const w = await approve()
    expect(h.approveDirect).not.toHaveBeenCalled()
    expect(h.noted).not.toHaveBeenCalled()
    expect(w.find('.pal-msg').text()).not.toMatch(/approved/i)
    expect(w.find('.pal-msg').text()).toContain('for this web address')
    w.unmount()
  })

  it('no key is listed for this account: the browser is not asked, and it says so', async () => {
    h.challenge.mockResolvedValue({ challenge_hash: 'hh', credential_ids: [], requested_ip: '198.51.100.7', expires_at: soon() })
    const w = await approve()
    expect(h.sign).not.toHaveBeenCalled()
    expect(h.approveDirect).not.toHaveBeenCalled()
    expect(w.find('.pal-msg').text().length).toBeGreaterThan(10)
    w.unmount()
  })

  it('a registry that sends no list (an older one) is asked as before: the note\'s key, or none', async () => {
    h.challenge.mockResolvedValue({ challenge_hash: 'hh', requested_ip: '198.51.100.7', expires_at: soon() })
    h.note = 'P9'
    h.sign.mockResolvedValue(answer('P9'))
    await approve()
    expect(h.sign).toHaveBeenCalledWith('hh')
  })
})
