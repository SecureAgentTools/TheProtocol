// V0685 85-B3: the admin's "Partner roots" view: each treaty with a partner root (active, draining, severed), its open dead
// letters and its frames' FX caps, the withdrawal (a drain) and the emergency sever behind a confirmation, each refusal shown
// as the API words it, and a read that failed said so, never drawn as "no treaty".
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ status: vi.fn(), withdraw: vi.fn(), flags: { federation: true } }))
vi.mock('@/services/api/partnerTreaty', async (orig) => ({
  ...(await orig<any>()),
  partnerTreatyApi: { status: h.status, withdraw: h.withdraw },
}))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ user: { is_admin: false, admin_federation: h.flags.federation } }) }))

import AdminPartners from './AdminPartners.vue'

const treaty = (over: Record<string, unknown> = {}) => ({
  trust_domain: 'beta.example', treaty: 'active', genesis_hash: 'a'.repeat(64), opted_in_at: '2026-12-01T00:00:00+00:00',
  drain_started_at: null, drain_reason: null, drain_note: null, drain_sunset_seconds: null, sunset_at: null,
  severed_at: null, sever_reason: null, withdrawn_at: null, sever_report: null,
  open_dead_letters: [], open_dead_letter_count: 0,
  frames: [{ trust_domain: 'frame1.beta.example', fx_cap: '500', fx_used: '20' }], ...over,
})
const answer = (opt_ins: any[], over: Record<string, unknown> = {}) => ({
  roots: [], root_unreadable: null, opt_ins, fx_window_hours: 24, fx_peers_error: null, settle_seconds: 600, partner_rows: [], ...over,
})
const stubs = {
  Icon: true,
  ReadFailedNotice: { template: '<div data-testid="read-failed" />' },
  ConfirmActionModal: { props: ['show', 'title', 'message'], emits: ['close', 'confirm'],
    template: '<div v-if="show" data-testid="confirm"><span data-testid="confirm-title">{{ title }}</span><button data-testid="confirm-yes" @click="$emit(\'confirm\')">yes</button><button data-testid="confirm-no" @click="$emit(\'close\')">no</button></div>' },
}
async function view(status: any) {
  if (status instanceof Error) h.status.mockRejectedValue(status)
  else h.status.mockResolvedValue(status)
  const w = mount(AdminPartners, { global: { stubs } })
  await flushPromises()
  return w
}
const cards = (w: any) => w.findAll('[data-testid="ptn-treaty"]')

beforeEach(() => { h.status.mockReset(); h.withdraw.mockReset(); h.flags.federation = true })

describe('the treaties this frame holds', () => {
  it('shows each treaty with its state, its open dead letters and each frame\'s FX cap and use', async () => {
    const w = await view(answer([
      treaty(),
      treaty({ trust_domain: 'gamma.example', treaty: 'draining', drain_started_at: '2026-12-12T10:00:00+00:00', drain_reason: 'partner_revoked',
               sunset_at: '2026-12-15T10:00:00+00:00', open_dead_letter_count: 2, frames: [] }),
      treaty({ trust_domain: 'delta.example', treaty: 'severed', severed_at: '2026-12-12T11:00:00+00:00', sever_reason: 'the emergency withdrawal severs at once',
               sever_report: { spire_left: ['delta.example'] }, frames: [] }),
    ]))
    const c = cards(w)
    expect(c.map((x: any) => x.attributes('data-state'))).toEqual(['active', 'draining', 'severed'])
    expect(c[0].find('[data-testid="ptn-state"]').text()).toBe('active')
    expect(c[0].find('[data-testid="ptn-frame"]').text()).toContain('frame1.beta.example')
    expect(c[0].find('[data-testid="ptn-frame"]').text()).toContain('500')
    expect(c[0].find('[data-testid="ptn-frame"]').text()).toContain('20')
    expect(c[1].find('[data-testid="ptn-drain-why"]').text()).toBe('the partner revoked its certificate for this network')
    expect(c[1].find('[data-testid="ptn-dead-letters"]').text()).toBe('2')
    expect(c[1].find('[data-testid="ptn-sunset"]').text()).not.toBe('—')
    expect(c[2].find('[data-testid="ptn-sever-why"]').text()).toBe('the emergency withdrawal severs at once')
    expect(c[2].find('[data-testid="ptn-spire-left"]').text()).toContain('delta.example')
  })

  it('a count that could not be read says so, never 0', async () => {
    const w = await view(answer([treaty({ open_dead_letter_count: null, open_dead_letters: null })]))
    expect(cards(w)[0].find('[data-testid="ptn-dead-letters"]').text()).toBe('could not be read')
  })

  it('no treaty says so; a read that failed is never drawn as "no treaty"', async () => {
    const empty = await view(answer([]))
    expect(empty.find('[data-testid="ptn-none"]').exists()).toBe(true)
    const failed = await view(new Error('boom'))
    expect(failed.find('[data-testid="read-failed"]').exists()).toBe(true)
    expect(failed.find('[data-testid="ptn-none"]').exists()).toBe(false)
  })
})

describe('the withdrawal', () => {
  it('an active treaty offers the drain and the emergency sever; a draining one only the sever; a severed one neither', async () => {
    const w = await view(answer([treaty(), treaty({ trust_domain: 'g.example', treaty: 'draining' }), treaty({ trust_domain: 's.example', treaty: 'severed' })]))
    const c = cards(w)
    expect(c[0].find('[data-testid="ptn-withdraw"]').exists()).toBe(true)
    expect(c[0].find('[data-testid="ptn-emergency"]').exists()).toBe(true)
    expect(c[1].find('[data-testid="ptn-withdraw"]').exists()).toBe(false)
    expect(c[1].find('[data-testid="ptn-emergency"]').exists()).toBe(true)
    expect(c[2].find('[data-testid="ptn-withdraw"]').exists()).toBe(false)
    expect(c[2].find('[data-testid="ptn-emergency"]').exists()).toBe(false)
  })

  it('without the federation flag nothing can be withdrawn', async () => {
    h.flags.federation = false
    const w = await view(answer([treaty()]))
    expect(cards(w)[0].find('[data-testid="ptn-withdraw"]').exists()).toBe(false)
    expect(cards(w)[0].find('[data-testid="ptn-emergency"]').exists()).toBe(false)
  })

  it('withdraws only after the confirmation, with the reason, as a drain', async () => {
    const w = await view(answer([treaty()]))
    h.withdraw.mockResolvedValue({ trust_domain: 'beta.example', treaty: 'draining', teg_stop: { asked: true, ok: true } })
    await cards(w)[0].find('[data-testid="ptn-reason"]').setValue('  their audit lapsed  ')
    await cards(w)[0].find('[data-testid="ptn-withdraw"]').trigger('click')
    expect(h.withdraw).not.toHaveBeenCalled()
    await w.find('[data-testid="confirm-yes"]').trigger('click')
    await flushPromises()
    expect(h.withdraw).toHaveBeenCalledTimes(1)
    expect(h.withdraw).toHaveBeenCalledWith('beta.example', 'their audit lapsed', false)
    expect(w.find('[data-testid="ptn-msg"]').attributes('data-ok')).toBe('1')
    expect(w.find('[data-testid="ptn-msg"]').text()).toContain('draining')
    expect(h.status).toHaveBeenCalledTimes(2)   // read again after the act
  })

  it('the emergency sever asks with its own words and sends emergency', async () => {
    const w = await view(answer([treaty()]))
    h.withdraw.mockResolvedValue({ trust_domain: 'beta.example', treaty: 'severed', teg_stop: { asked: true, ok: false, error: 'ConnectError' } })
    await cards(w)[0].find('[data-testid="ptn-emergency"]').trigger('click')
    expect(w.find('[data-testid="confirm-title"]').text()).toBe('Sever this treaty now?')
    await w.find('[data-testid="confirm-yes"]').trigger('click')
    await flushPromises()
    expect(h.withdraw).toHaveBeenCalledWith('beta.example', '', true)
    expect(w.find('[data-testid="ptn-msg"]').text()).toContain('the ledger was not reached')
  })

  it('a refusal is shown as the API words it', async () => {
    const w = await view(answer([treaty()]))
    h.withdraw.mockRejectedValue({ response: { status: 404, data: { detail: 'this frame holds no opt-in to beta.example' } } })
    await cards(w)[0].find('[data-testid="ptn-withdraw"]').trigger('click')
    await w.find('[data-testid="confirm-yes"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="ptn-msg"]').attributes('data-ok')).toBe('0')
    expect(w.find('[data-testid="ptn-msg"]').text()).toBe('this frame holds no opt-in to beta.example')
  })

  it('cancelling the confirmation sends nothing', async () => {
    const w = await view(answer([treaty()]))
    await cards(w)[0].find('[data-testid="ptn-withdraw"]').trigger('click')
    await w.find('[data-testid="confirm-no"]').trigger('click')
    await flushPromises()
    expect(h.withdraw).not.toHaveBeenCalled()
  })
})
