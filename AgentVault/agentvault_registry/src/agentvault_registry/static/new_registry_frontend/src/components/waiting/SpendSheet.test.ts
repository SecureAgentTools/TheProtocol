/**
 * 91-IN A7: the sheet that decides one spend request: what it shows, that "yes" and "no" make their own calls, that a payment to one's
 * own side offers no "yes", that whoever is second hears it, and that a request that is not one's to decide says so.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({
  api: { spendRequest: vi.fn(), approveSpend: vi.fn(), denySpend: vi.fn() },
  route: { query: {} as Record<string, string> },
  replace: vi.fn().mockResolvedValue(undefined),
}))
vi.mock('@/services/api/agentAuthz', () => ({ agentAuthzApi: h.api }))
vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  const route = reactive({ query: {} as Record<string, string> })
  h.route = route
  return { useRoute: () => route, useRouter: () => ({ replace: h.replace, push: vi.fn() }) }
})

import SpendSheet from './SpendSheet.vue'
import NeedsYou from '@/views/NeedsYou.vue'
import { waitingActs } from '@/services/waiting/number'
import { usePrivacy } from '@/composables/usePrivacy'

const later = (min: number) => new Date(Date.now() + min * 60_000).toISOString()
const request = (over: Record<string, any> = {}) => ({ id: 'spa_1', status: 'pending', amount: '5', currency: 'ECU', reason: 'x',
  created_at: later(-11), expires_at: later(19), agent: { did: 'did:theprotocol:r:aaaaaaaa-1111', name: 'Scout' },
  to: { did: 'did:theprotocol:r:bbbbbbbb-2222', name: 'Printer' }, organization: { id: 'o1', name: 'Harbor House' },
  you_are: 'organization_owner', may_allow: true, why_not: null, decided: null, usable_for_minutes: 15, ...over })
const stubs = { global: { stubs: { Icon: true, teleport: true } } }
const q = (w: any, id: string) => w.find(`[data-testid="${id}"]`)
async function sheet() { const w = mount(SpendSheet, { props: { id: 'spa_1' }, ...stubs }); await flushPromises(); return w }

beforeEach(() => { vi.clearAllMocks() })

describe('the spend sheet', () => {
  it('shows who asks, how much, to whom with the end of the DID, the organization and the time left', async () => {
    h.api.spendRequest.mockResolvedValue(request())
    const w = await sheet()
    expect(h.api.spendRequest).toHaveBeenCalledWith('spa_1')
    expect(q(w, 'sps-sum').text()).toContain('5')
    expect(q(w, 'sps-sum').text()).toContain('ECU')
    expect(q(w, 'sps-agent').text()).toContain('Scout')
    expect(q(w, 'sps-agent').text()).toContain('…aaa-1111')
    expect(q(w, 'sps-agent').text()).toContain('in Harbor House')
    expect(q(w, 'sps-to').text()).toContain('Printer')
    expect(q(w, 'sps-to').text()).toContain('…bbb-2222')
    expect(q(w, 'sps-left').text()).toMatch(/1[89]m left/)
    expect(q(w, 'sps-allow').text()).toBe('Allow this payment once')
    expect(q(w, 'sps-no').text()).toBe('No')
  })

  it("says what moves where the request has words of its own, and nothing where it has none", async () => {
    h.api.spendRequest.mockResolvedValue(request({ amount: '50', about: 'raises its open order "Index" from 40 to 50 ECU: 10 ECU leave now' }))
    const w = await sheet()
    expect(q(w, 'sps-about').text()).toBe('Scout raises its open order "Index" from 40 to 50 ECU: 10 ECU leave now')
    h.api.spendRequest.mockResolvedValue(request())
    expect(q(await sheet(), 'sps-about').exists()).toBe(false)
  })

  it('shows the sum also while amounts are hidden', async () => {
    h.api.spendRequest.mockResolvedValue(request({ amount: '12.5' }))
    const privacy = usePrivacy()
    privacy.hidden.value = true
    try {
      const w = await sheet()
      expect(privacy.money('12.5')).not.toBe('12.5')              // the mask is on
      expect(q(w, 'sps-sum').text()).toBe('12.5 ECU')
    } finally { privacy.hidden.value = false }
  })

  it('"yes" approves, says how long the agent may use it, and the waiting number is read again', async () => {
    h.api.spendRequest.mockResolvedValueOnce(request()).mockResolvedValue(request({ status: 'approved', decided: { as: 'organization_owner', at: later(0) }, expires_at: later(15) }))
    h.api.approveSpend.mockResolvedValue({})
    const w = await sheet()
    const before = waitingActs.value
    await q(w, 'sps-allow').trigger('click'); await flushPromises()
    expect(h.api.approveSpend).toHaveBeenCalledWith('spa_1')
    expect(h.api.denySpend).not.toHaveBeenCalled()
    expect(q(w, 'sps-outcome').text()).toBe('Allowed. The agent may use it for 15 minutes.')
    expect(q(w, 'sps-decided').text()).toContain("the organization's owner")
    expect(q(w, 'sps-allow').exists()).toBe(false)
    expect(waitingActs.value).toBe(before + 1)
  })

  it('"no" refuses', async () => {
    h.api.spendRequest.mockResolvedValueOnce(request()).mockResolvedValue(request({ status: 'denied' }))
    h.api.denySpend.mockResolvedValue({})
    const w = await sheet()
    await q(w, 'sps-no').trigger('click'); await flushPromises()
    expect(h.api.denySpend).toHaveBeenCalledWith('spa_1')
    expect(h.api.approveSpend).not.toHaveBeenCalled()
    expect(q(w, 'sps-outcome').text()).toBe('Refused. Nothing was paid.')
  })

  it("a payment to one's own side has no \"yes\", says why, and can still be refused", async () => {
    h.api.spendRequest.mockResolvedValue(request({ may_allow: false, why_not: 'own side' }))
    const w = await sheet()
    expect(q(w, 'sps-allow').exists()).toBe(false)
    expect(q(w, 'sps-own-side').text()).toContain('your own side')
    expect(q(w, 'sps-no').exists()).toBe(true)
  })

  it('whoever is second hears it in the registry\'s words and sees what stands', async () => {
    const said = 'Approval is denied: decided by the person who made the agent at 2026-12-28 04:00 UTC'
    h.api.spendRequest.mockResolvedValueOnce(request()).mockResolvedValue(request({ status: 'denied', decided: { as: 'maker', at: later(0) } }))
    h.api.approveSpend.mockRejectedValue({ response: { status: 409, data: { detail: said } } })
    const w = await sheet()
    const before = waitingActs.value
    await q(w, 'sps-allow').trigger('click'); await flushPromises()
    expect(q(w, 'sps-said').text()).toBe(said)
    expect(q(w, 'sps-outcome').text()).toBe('Refused. Nothing was paid.')
    expect(waitingActs.value).toBe(before)
  })

  it('a request that ran out has no buttons', async () => {
    h.api.spendRequest.mockResolvedValue(request({ expires_at: later(-1) }))
    const w = await sheet()
    expect(q(w, 'sps-allow').exists() || q(w, 'sps-no').exists()).toBe(false)
    expect(q(w, 'sps-outcome').text()).toContain('The time is up')
  })

  it("says so where the request is not one's to decide, and offers to ask again where the read failed", async () => {
    h.api.spendRequest.mockRejectedValue({ response: { status: 404 } })
    const none = await sheet()
    expect(q(none, 'sps-none').exists()).toBe(true)
    h.api.spendRequest.mockRejectedValueOnce(new Error('offline')).mockResolvedValue(request())
    const failed = await sheet()
    expect(q(failed, 'sps-read-failed').exists()).toBe(true)
    await q(failed, 'sps-read-failed').find('button').trigger('click'); await flushPromises()
    expect(q(failed, 'sps-allow').exists()).toBe(true)
  })
})

describe('the page that opens it', () => {
  it('shows the sheet for the request named in the address and takes it out again when closed', async () => {
    h.api.spendRequest.mockResolvedValue(request())
    h.route.query = { spend: 'spa_1', keep: 'me' }
    const w = mount(NeedsYou, { global: { stubs: { Icon: true, teleport: true, WaitingList: true } } })
    await flushPromises()
    expect(q(w, 'spend-sheet').exists()).toBe(true)
    await q(w, 'sps-close').trigger('click')
    expect(h.replace).toHaveBeenCalledWith({ path: '/needs-you', query: { keep: 'me' } })
    h.route.query = {}
    await flushPromises()
    expect(q(w, 'spend-sheet').exists()).toBe(false)
  })
})
