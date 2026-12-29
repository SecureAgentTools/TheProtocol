// V0685 85-B3: the admin's "Partner roots" view: each treaty with a partner root (active, draining, severed), its open dead
// letters and its frames' FX caps, the withdrawal (a drain) and the emergency sever behind a confirmation, each refusal shown
// as the API words it, and a read that failed said so, never drawn as "no treaty".
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import fs from 'node:fs'
import path from 'node:path'

const h = vi.hoisted(() => ({ status: vi.fn(), withdraw: vi.fn(), flags: { federation: true }, locale: 'en' }))
vi.mock('@/services/appLocale', async (orig) => ({ ...(await orig<any>()), appLocale: () => h.locale }))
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

beforeEach(() => { h.status.mockReset(); h.withdraw.mockReset(); h.flags.federation = true; h.locale = 'en' })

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

// V0686 86-AG: the four switches per treaty, the live audit grants, and what a withdrawal would do to them.
const acts = (over: Record<string, string> = {}) => ['guild', 'contracts', 'a2a', 'audit_grants'].map((a) => ({
  act: a, label: a, mode: over[a] ?? 'off',
}))

describe('the acts a treaty carries (86-AG)', () => {
  it('shows the four switches with their mode, in words, and the live audit grants', async () => {
    const w = await view(answer([treaty({ acts: acts({ audit_grants: 'on', contracts: 'closing' }), live_audit_grants: 3 })]))
    const rows = w.findAll('[data-testid="ptn-act"]')
    expect(rows.map((r: any) => r.attributes('data-act'))).toEqual(['guild', 'contracts', 'a2a', 'audit_grants'])
    expect(rows.map((r: any) => r.find('[data-testid="ptn-act-mode"]').text())).toEqual(['off', 'closing', 'off', 'on'])
    expect(rows[3].text()).toContain('Audit grants')
    expect(w.find('[data-testid="ptn-live-grants"]').text()).toBe('3')
  })

  it('a withdrawal with the audit switch on says no new grant opens and the live ones read on, with their number', async () => {
    const w = await view(answer([treaty({ acts: acts({ audit_grants: 'on' }), live_audit_grants: 2 })]))
    const s = w.find('[data-testid="ptn-drain-effect"]').text()
    expect(s).toContain('no new audit grant opens')
    expect(s).toContain('the live grants (2) read on until they end')
    expect(s).toContain('revokes them and tells the audited side')
  })

  it('with the switch off it says a live grant is paused and nothing is revoked; with none held it says so', async () => {
    const off = await view(answer([treaty({ acts: acts(), live_audit_grants: 4 })]))
    const s = off.find('[data-testid="ptn-drain-effect"]').text()
    expect(s).toContain('is paused (nothing is revoked)')
    expect(s).toContain('A sever revokes the live grants')
    const none = await view(answer([treaty({ acts: acts({ audit_grants: 'closing' }), live_audit_grants: 0 })]))
    expect(none.find('[data-testid="ptn-drain-effect"]').text()).toContain('No live grant is held')
  })

  it('a count that could not be read says so, never 0, and says a sever is not brought forward for it', async () => {
    const w = await view(answer([treaty({ acts: acts({ audit_grants: 'on' }), live_audit_grants: null })]))
    expect(w.find('[data-testid="ptn-live-grants"]').text()).toBe('could not be read')
    expect(w.find('[data-testid="ptn-drain-effect"]').text()).toContain('could not be counted')
  })

  it('a severed treaty shows its switches but no "what a withdrawal would do"; an answer without acts (an older registry) draws none of it', async () => {
    const sev = await view(answer([treaty({ treaty: 'severed', severed_at: '2026-12-12T11:00:00+00:00', sever_reason: 'x', acts: acts(), live_audit_grants: 0, frames: [] })]))
    expect(sev.find('[data-testid="ptn-act"]').exists()).toBe(true)
    expect(sev.find('[data-testid="ptn-drain-effect"]').exists()).toBe(false)
    const old = await view(answer([treaty()]))
    expect(old.find('[data-testid="ptn-acts"]').exists()).toBe(false)
  })
})

describe('the new words, in all nine languages (86-AG)', () => {
  const KEYS = ['actsTitle', 'actGuild', 'actContracts', 'actA2a', 'actAuditGrants', 'actSend', 'modeOn', 'modeClosing', 'modeOff', 'liveGrants', 'drainOff', 'drainUnread', 'drainNone', 'drainLive']
  const block = (l: string) => JSON.parse(fs.readFileSync(path.resolve(__dirname, `../i18n/locales/${l}.json`), 'utf8')).adminPartners as Record<string, string>
  it('every bundle carries each key with the placeholders the English has; a translation is not the English text', () => {
    const E = block('en')
    for (const l of ['en', 'de', 'es', 'fr', 'ja', 'ko', 'pt', 'ru', 'zh']) {
      const b = block(l)
      for (const k of KEYS) {
        expect(typeof b[k], `${l}.${k}`).toBe('string')
        const ph = (x: string) => [...x.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort()
        expect(ph(b[k]), `${l}.${k} placeholders`).toEqual(ph(E[k]))
        if (l !== 'en' && !['actA2a'].includes(k)) expect(b[k], `${l}.${k} is still the English`).not.toBe(E[k])
      }
    }
  })
})

// V0686 86-TP: each partner frame in both directions (what it takes from our reserve, what we take from its), the open
// reservations, how the treaty stands on both sides, one sentence per agent-payment switch state. Every state below is built from
// fixed data; an amount that could not be read is "not read" and never 0, and a unit that is not named is said, not guessed.
const inboundOf = (over: Record<string, unknown> = {}) => ({
  currency: 'ECU', cap: '5000', moved: '120.5', work_moved: '20.5', reserved: '15', room: '4864.5', window_hours: 24,
  open: [{ id: 'crr_in1', act: 'a2a', payee_did: 'did:theprotocol:ours:agent-in', amount: '15', since: '2026-12-17T18:02:11+00:00' }],
  error: null, ...over,
})
const reservation = (over: Record<string, unknown> = {}) => ({
  id: 'crr_out1', act: 'a2a', reference: 'pay_123', state: 'open', payee_did: 'did:theprotocol:partner:agent-out', amount: '20', currency: 'ECU',
  reserved_amount: '21.2', reserved_currency: 'PTNU', since: '2026-12-17T18:02:11+00:00', ends_at: '2026-12-17T18:32:11+00:00', waits: null, swap_id: null, ...over,
})
const outboundOf = (over: Record<string, unknown> = {}, numbers: Record<string, unknown> | null = {}) => ({
  said_at: '2026-12-17T18:20:03+00:00', tried_at: '2026-12-17T18:20:03+00:00', error: null,
  numbers: numbers === null ? null : { currency: 'PTNU', window_hours: 24, cap: '3000', moved: '75', work_moved: '40', reserved: '21.2', room: '2903.8',
    reserved_by_act: { a2a: { open: 2, amount: '21.2' } }, ...numbers },
  shares: { work_pct: '50', a2a_pct: '20' },
  treaty: { state: 'active', until: null, why: null },
  reservations: [reservation()], ...over,
})
const richFrame = (over: Record<string, unknown> = {}) => ({
  trust_domain: 'frame1.beta.example', fx_cap: '3000', fx_used: '75', inbound: inboundOf(), outbound: outboundOf(), ...over,
})
const rich = (frame: Record<string, unknown> = {}, tr: Record<string, unknown> = {}) => answer([treaty({ frames: [richFrame(frame)], ...tr })])
const num = (w: any, dir: 'in' | 'out', row: string) => w.find(`[data-testid="ptn-dir-${dir}"] [data-row="${row}"] dd`)

describe('both directions of one partner frame (86-TP)', () => {
  it('shows what the frame takes from us and what we take from it, side by side, each amount with its unit', async () => {
    const w = await view(rich())
    expect(w.findAll('[data-testid="ptn-frame"]')).toHaveLength(1)
    expect(w.find('[data-testid="ptn-fp-name"]').text()).toBe('frame1.beta.example')
    const inn = w.find('[data-testid="ptn-dir-in"]')
    const out = w.find('[data-testid="ptn-dir-out"]')
    expect(inn.text()).toContain('What this frame takes from our reserve')
    expect(out.text()).toContain('What we take from this frame\'s reserve')
    expect(num(w, 'in', 'cap').text()).toBe('5,000 ECU')
    expect(num(w, 'in', 'workMoved').text()).toBe('20.5 ECU')
    expect(num(w, 'in', 'plainMoved').text()).toBe('100 ECU')
    expect(num(w, 'in', 'reserved').text()).toBe('15 ECU')
    expect(num(w, 'in', 'room').text()).toBe('4,864.5 ECU')
    expect(num(w, 'out', 'cap').text()).toBe('3,000 PTNU')
    expect(num(w, 'out', 'workMoved').text()).toBe('40 PTNU')
    expect(num(w, 'out', 'plainMoved').text()).toBe('35 PTNU')
    expect(num(w, 'out', 'room').text()).toBe('2,903.8 PTNU')
    expect(inn.find('[data-testid="ptn-in-window"]').text()).toBe('Moved amounts cover the last 24 hours.')
  })

  it('works the two parts out of our own shares, in the outbound column only, and says whose settings decide the other column', async () => {
    const w = await view(rich())
    expect(num(w, 'out', 'partWork').text()).toBe('1,500 PTNU')          // 3000 x 50 %
    expect(num(w, 'out', 'partA2a').text()).toBe('300 PTNU')            // 1500 x 20 %
    expect(w.find('[data-testid="ptn-dir-in"] [data-row="partWork"]').exists()).toBe(false)
    expect(w.find('[data-testid="ptn-dir-in"] [data-row="partA2a"]').exists()).toBe(false)
    expect(w.find('[data-testid="ptn-in-parts"]').text()).toContain('set by its own settings, which this registry does not see')
  })

  it('shows what is reserved and how much of it each act holds', async () => {
    const w = await view(rich())
    expect(num(w, 'out', 'reserved').text()).toContain('21.2 PTNU')
    expect(num(w, 'out', 'reserved').find('[data-testid="ptn-num-sub"]').text()).toBe('A2A payments: 2 open, 21.2 PTNU')
  })

  it('names the room a plain send keeps, in its numbers and in its row (90-HS)', async () => {
    const w = await view(rich({ outbound: outboundOf({ reservations: [reservation({ act: 'send', reference: 'send_1' })] },
      { reserved_by_act: { send: { open: 1, amount: '5' } } }) }))
    expect(num(w, 'out', 'reserved').find('[data-testid="ptn-num-sub"]').text()).toBe('Plain sends: 1 open, 5 PTNU')
    expect(w.find('[data-testid="ptn-rsv-act"]').text()).toBe('Plain sends')
  })

  it('shows numbers and times in the reader\'s format', async () => {
    h.locale = 'de'
    const w = await view(rich())
    expect(num(w, 'in', 'room').text()).toBe('4.864,5 ECU')
    expect(num(w, 'out', 'room').text()).toBe('2.903,8 PTNU')
    expect(w.find('[data-testid="ptn-out-said"]').text()).toContain(new Date('2026-12-17T18:20:03+00:00').toLocaleString('de'))
  })

  it('amounts that are decimal strings are read exactly, even in a long or an exponent form', async () => {
    const w = await view(rich({ inbound: inboundOf({ cap: '0.123456789012345678', moved: '5E+3', work_moved: '0E-18', room: '3' }) }))
    expect(num(w, 'in', 'cap').text()).toBe('0.123456789012345678 ECU')
    expect(num(w, 'in', 'workMoved').text()).toBe('0 ECU')               // a real zero, read as one
    expect(num(w, 'in', 'plainMoved').text()).toBe('5,000 ECU')
  })
})

describe('what the page does not know (86-TP)', () => {
  it('an amount that could not be read says "not read" and is never 0, and what depends on it is not read either', async () => {
    const w = await view(rich({ inbound: inboundOf({ cap: null, moved: null, room: null }), outbound: outboundOf({}, { cap: null, work_moved: null }) }))
    for (const [dir, row] of [['in', 'cap'], ['in', 'workMoved' ], ['in', 'room'], ['out', 'cap'], ['out', 'partWork'], ['out', 'partA2a'], ['out', 'workMoved'], ['out', 'plainMoved']] as const) {
      const cell = num(w, dir, row)
      if (dir === 'in' && row === 'workMoved') { expect(cell.text()).toBe('20.5 ECU'); continue }       // that one was read
      expect(cell.text(), `${dir}.${row}`).toBe('not read')
      expect(cell.element.parentElement!.getAttribute('data-read'), `${dir}.${row} data-read`).toBe('0')
    }
    expect(num(w, 'in', 'plainMoved').text()).toBe('not read')       // moved is not read, so the plain part is not either
    expect(num(w, 'in', 'reserved').text()).toBe('15 ECU')           // a number that was read stays
  })

  it('a unit that is not named is said once per direction and no unit is guessed', async () => {
    const w = await view(rich({ inbound: inboundOf({ currency: null }), outbound: outboundOf({}, { currency: null }) }))
    expect(w.find('[data-testid="ptn-in-unit"]').text()).toContain('Unit not named')
    expect(w.find('[data-testid="ptn-out-unit"]').text()).toContain('Unit not named')
    expect(num(w, 'in', 'cap').text()).toBe('5,000')
    expect(num(w, 'out', 'cap').text()).toBe('3,000')
    const named = await view(rich())
    expect(named.find('[data-testid="ptn-in-unit"]').exists()).toBe(false)
    expect(named.find('[data-testid="ptn-out-unit"]').exists()).toBe(false)
  })

  it('the other side\'s numbers are a copy: the time they were read is always shown', async () => {
    const w = await view(rich())
    expect(w.find('[data-testid="ptn-out-said"]').text()).toContain('These numbers are a copy')
    expect(w.find('[data-testid="ptn-out-said"]').text()).toContain(new Date('2026-12-17T18:20:03+00:00').toLocaleString('en'))
    expect(w.find('[data-testid="ptn-out-error"]').exists()).toBe(false)
  })

  it('when the last try failed it says since when and why, and still shows the copy it has', async () => {
    const w = await view(rich({ outbound: outboundOf({ tried_at: '2026-12-17T19:20:03+00:00', error: 'the partner ledger refused: 503' }) }))
    expect(w.find('[data-testid="ptn-out-error"]').text()).toBe(`The last try, at ${new Date('2026-12-17T19:20:03+00:00').toLocaleString('en')}, failed: the partner ledger refused: 503`)
    expect(w.find('[data-testid="ptn-out-said"]').text()).toContain(new Date('2026-12-17T18:20:03+00:00').toLocaleString('en'))
    expect(num(w, 'out', 'cap').text()).toBe('3,000 PTNU')
  })

  it('before the first answer nothing is drawn as a number, and a partner of an older version is named as a cause', async () => {
    const w = await view(rich({ outbound: outboundOf({ said_at: null, tried_at: '2026-12-17T19:20:03+00:00', error: 'no answer' }, null) }))
    expect(w.find('[data-testid="ptn-out-never"]').text()).toContain('Nothing has been read from the partner\'s ledger yet')
    expect(w.find('[data-testid="ptn-out-never"]').text()).toContain('older version sends no numbers')
    expect(w.find('[data-testid="ptn-out-said"]').exists()).toBe(false)
    expect(w.find('[data-testid="ptn-out-error"]').text()).toContain('no answer')
    for (const row of ['cap', 'partWork', 'partA2a', 'workMoved', 'plainMoved', 'reserved', 'room']) expect(num(w, 'out', row).text(), row).toBe('not read')
  })

  it('an answer whose frame carries neither direction (an older registry) says so in each column and draws no number', async () => {
    const w = await view(rich({ inbound: null, outbound: null }))
    expect(w.find('[data-testid="ptn-in-missing"]').text()).toContain('an older version sends none')
    expect(w.find('[data-testid="ptn-out-missing"]').text()).toContain('an older version sends none')
    expect(w.findAll('[data-testid="ptn-num-value"]')).toHaveLength(0)
    expect(w.find('[data-testid="ptn-res-out-unread"]').exists()).toBe(true)
    expect(w.find('[data-testid="ptn-res-in-unread"]').exists()).toBe(true)
  })

  it('our own ledger not read for the frame says why and shows the numbers it did read', async () => {
    const w = await view(rich({ inbound: inboundOf({ open: null, error: 'the ledger did not answer' }) }))
    expect(w.find('[data-testid="ptn-in-error"]').text()).toBe('Our own ledger could not be read for this frame: the ledger did not answer')
    expect(w.find('[data-testid="ptn-res-in-unread"]').text()).toBe('The open ones could not be read.')
    expect(num(w, 'in', 'cap').text()).toBe('5,000 ECU')
  })

  it('a frame without the two directions keeps the plain cap-and-use table beside one that has them', async () => {
    const w = await view(answer([treaty({ frames: [richFrame(), { trust_domain: 'old.beta.example', fx_cap: '10', fx_used: '1' }] })]))
    expect(w.findAll('table [data-testid="ptn-frame"]')).toHaveLength(1)
    expect(w.findAll('section[data-testid="ptn-frame"]')).toHaveLength(1)
    expect(w.find('table').text()).toContain('old.beta.example')
  })
})

describe('the open reservations (86-TP)', () => {
  it('lists the ones we hold on their ledger: act, payee, payment, both amounts, state, since, until and what each waits for', async () => {
    const w = await view(rich({ outbound: outboundOf({ reservations: [reservation({ waits: 'the price moved past the margin' })] }) }))
    const r = w.find('[data-testid="ptn-rsv"]')
    expect(r.attributes('data-state')).toBe('open')
    expect(r.find('[data-testid="ptn-rsv-act"]').text()).toBe('A2A payments')
    expect(r.find('[data-testid="ptn-rsv-payee"]').text()).toBe('did:theprotocol:partner:agent-out')
    expect(r.find('[data-testid="ptn-rsv-ref"]').text()).toBe('pay_123')
    expect(r.find('[data-testid="ptn-rsv-amount"]').text()).toBe('20 ECU')
    expect(r.find('[data-testid="ptn-rsv-reserved"]').text()).toBe('21.2 PTNU')
    expect(r.find('[data-testid="ptn-rsv-state"]').text()).toBe('open')
    expect(r.find('[data-testid="ptn-rsv-since"]').text()).toBe(new Date('2026-12-17T18:02:11+00:00').toLocaleString('en'))
    expect(r.find('[data-testid="ptn-rsv-until"]').text()).toBe(new Date('2026-12-17T18:32:11+00:00').toLocaleString('en'))
    expect(r.find('[data-testid="ptn-rsv-waits"]').text()).toBe('the price moved past the margin')
    expect(r.find('[data-testid="ptn-rsv-swap"]').exists()).toBe(false)
  })

  it('a reservation still being asked says the payment is not made yet', async () => {
    const w = await view(rich({ outbound: outboundOf({ reservations: [reservation({ state: 'asked' })] }) }))
    expect(w.find('[data-testid="ptn-rsv"]').attributes('data-state')).toBe('asked')
    expect(w.find('[data-testid="ptn-rsv-state"]').text()).toContain('the payment is not made yet')
  })

  it('a payout whose outcome is not known says nobody should try again by hand, and names the id in the Parked routes list', async () => {
    const w = await view(rich({ outbound: outboundOf({ reservations: [reservation({ swap_id: 'swap_77' })] }) }))
    expect(w.find('[data-testid="ptn-rsv-swap"]').text()).toBe('A payout ran and its outcome is not known yet. Do not try it again by hand: the Parked routes list on the Cross-Frame FX Desk shows it under swap_77.')
  })

  it('an amount of a reservation that could not be read is not drawn as 0', async () => {
    const w = await view(rich({ outbound: outboundOf({ reservations: [reservation({ amount: null, reserved_amount: null })] }) }))
    expect(w.find('[data-testid="ptn-rsv-amount"]').text()).toBe('not read')
    expect(w.find('[data-testid="ptn-rsv-reserved"]').text()).toBe('not read')
  })

  it('lists the ones that frame holds on our reserve', async () => {
    const w = await view(rich())
    const r = w.find('[data-testid="ptn-rsv-in"]')
    expect(r.find('[data-testid="ptn-rsvin-act"]').text()).toBe('A2A payments')
    expect(r.find('[data-testid="ptn-rsvin-payee"]').text()).toBe('did:theprotocol:ours:agent-in')
    expect(r.find('[data-testid="ptn-rsvin-amount"]').text()).toBe('15 ECU')
    expect(r.find('[data-testid="ptn-rsvin-since"]').text()).toBe(new Date('2026-12-17T18:02:11+00:00').toLocaleString('en'))
  })

  it('none open says so; an open list that could not be read says so and is never drawn as none', async () => {
    const none = await view(rich({ inbound: inboundOf({ open: [] }), outbound: outboundOf({ reservations: [] }) }))
    expect(none.find('[data-testid="ptn-res-out-none"]').text()).toBe('None open.')
    expect(none.find('[data-testid="ptn-res-in-none"]').text()).toBe('None open.')
    const unread = await view(rich({ inbound: inboundOf({ open: null }), outbound: outboundOf({ reservations: null }) }))
    expect(unread.find('[data-testid="ptn-res-out-unread"]').exists()).toBe(true)
    expect(unread.find('[data-testid="ptn-res-in-unread"]').exists()).toBe(true)
    expect(unread.find('[data-testid="ptn-res-out-none"]').exists()).toBe(false)
    expect(unread.find('[data-testid="ptn-res-in-none"]').exists()).toBe(false)
  })

  it('there is no way to end one by hand: no button in the reservations, and the page says why', async () => {
    const w = await view(rich())
    expect(w.find('[data-testid="ptn-res-out"] button').exists()).toBe(false)
    expect(w.find('[data-testid="ptn-res-out"] a').exists()).toBe(false)
    expect(w.find('[data-testid="ptn-rsv-no-end"]').text()).toContain('cannot be ended by hand yet')
  })
})

describe('how the treaty stands on both sides (86-TP)', () => {
  it('shows our side and their side next to the frame, with a wind-down\'s end on either', async () => {
    const w = await view(rich({ outbound: outboundOf({ treaty: { state: 'winding_down', until: '2026-12-20T18:00:00+00:00', why: 'their audit lapsed' } }) },
      { treaty: 'draining', sunset_at: '2026-12-22T10:00:00+00:00', drain_started_at: '2026-12-15T10:00:00+00:00', drain_reason: 'withdrawn' }))
    expect(w.find('[data-testid="ptn-ours"]').text()).toBe(`Our side: draining · ends ${new Date('2026-12-22T10:00:00+00:00').toLocaleString('en')}`)
    expect(w.find('[data-testid="ptn-theirs"]').text()).toBe(`Their side: winding down · ends ${new Date('2026-12-20T18:00:00+00:00').toLocaleString('en')}`)
    expect(w.find('[data-testid="ptn-theirs"]').attributes('data-state')).toBe('winding_down')
    expect(w.find('[data-testid="ptn-theirs-why"]').text()).toBe('their audit lapsed')
  })

  it('their side active, ended and never said each read in words', async () => {
    const a = await view(rich({ outbound: outboundOf({ treaty: { state: 'active', until: null, why: null } }) }))
    expect(a.find('[data-testid="ptn-theirs"]').text()).toBe('Their side: active')
    expect(a.find('[data-testid="ptn-theirs-why"]').exists()).toBe(false)
    const e = await view(rich({ outbound: outboundOf({ treaty: { state: 'ended', until: null, why: 'severed by the partner' } }) }))
    expect(e.find('[data-testid="ptn-theirs"]').text()).toBe('Their side: ended')
    const n = await view(rich({ outbound: outboundOf({ treaty: null }) }))
    expect(n.find('[data-testid="ptn-theirs"]').text()).toBe('Their side: not said yet')
    const missing = await view(rich({ outbound: null }))
    expect(missing.find('[data-testid="ptn-theirs"]').text()).toBe('Their side: not said yet')
  })

  it('the rule of a wind-down shows when either side winds down, and not otherwise', async () => {
    const rule = 'only what was promised before is paid, up to the amount that was reserved'
    const theirs = await view(rich({ outbound: outboundOf({ treaty: { state: 'winding_down', until: null, why: null } }) }))
    expect(theirs.find('[data-testid="ptn-wind-down-rule"]').text()).toContain(rule)
    const ours = await view(rich({}, { treaty: 'draining' }))
    expect(ours.find('[data-testid="ptn-wind-down-rule"]').text()).toContain(rule)
    const neither = await view(rich())
    expect(neither.find('[data-testid="ptn-wind-down-rule"]').exists()).toBe(false)
  })
})

describe('one sentence per agent-payment switch state (86-TP)', () => {
  it.each([
    ['on', 'On: an agent here can authorize a payment to an agent of that network. The room is kept on that network\'s ledger until the payment is settled, released or expires.'],
    ['closing', 'Closing: payments already authorized still settle; no new one is made.'],
    ['off', 'Off: no new payment is made, and one already authorized waits; nothing moves.'],
  ])('%s', async (mode, sentence) => {
    const w = await view(rich({}, { acts: acts({ a2a: mode }) }))
    const s = w.findAll('[data-testid="ptn-a2a-sentence"]')
    expect(s).toHaveLength(1)
    expect(s[0].text()).toBe(sentence)
    expect(s[0].attributes('data-mode')).toBe(mode)
  })

  it('only the agent-payment row carries one, and an answer without acts draws none', async () => {
    const w = await view(rich({}, { acts: acts({ a2a: 'on', guild: 'on' }) }))
    expect(w.findAll('[data-testid="ptn-act"]')).toHaveLength(4)
    expect(w.findAll('[data-testid="ptn-a2a-sentence"]')).toHaveLength(1)
    const old = await view(rich())
    expect(old.find('[data-testid="ptn-a2a-sentence"]').exists()).toBe(false)
  })
})

// V0687 87-TG: Guild work under the treaty: one sentence per switch state, the orders under way on both sides' boards, what becomes of them at the
// treaty's end, and a Guild reservation that leads to its order.
describe('Guild work under the treaty (87-TG)', () => {
  const guild = (mode: string, work: any, tr: Record<string, unknown> = {}, frame: Record<string, unknown> = {}) =>
    view(rich(frame, { acts: acts({ guild: mode }), guild_work: work, ...tr }))
  const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)

  it.each([
    ['on', 'On: while that network\'s switch is on too, its agents see the open orders here, bid on them and are awarded, and agents here do the same there. '
      + 'From the award on, the worker\'s ledger keeps room for the payment.'],
    ['closing', 'Closing: no new bid and no new award. Work already awarded is handed in and paid.'],
    ['off', 'Off: no new bid and no new award. Work already awarded waits: it is neither handed in nor paid, and an award still ends by its own deadline.'],
  ])('says what the switch means: %s', async (mode, sentence) => {
    const w = await guild(mode, { here: 0, there: 0 })
    expect(tid(w, 'ptn-guild-sentence').text()).toBe(sentence)
    expect(tid(w, 'ptn-guild-sentence').attributes('data-mode')).toBe(mode)
    expect(w.findAll('[data-testid="ptn-guild-sentence"]')).toHaveLength(1)                     // the Guild's row alone carries it
  })

  it('counts the work of both sides\' boards, says when a side could not be read, and draws a real 0', async () => {
    const w = await guild('on', { here: 2, there: 3 })
    expect([tid(w, 'ptn-guild-here').text(), tid(w, 'ptn-guild-there').text()]).toEqual(['2', '3'])
    const unread = await guild('on', { here: 0, there: null })
    expect([tid(unread, 'ptn-guild-here').text(), tid(unread, 'ptn-guild-there').text()]).toEqual(['0', 'could not be read'])
  })

  it('says what becomes of the work at the treaty\'s end while there is any, or when that is not known', async () => {
    for (const work of [{ here: 1, there: 0 }, { here: 0, there: 1 }, { here: null, there: 0 }, { here: 0, there: null }]) {
      const said = tid(await guild('off', work), 'ptn-guild-end')
      expect(said.text(), JSON.stringify(work)).toContain('goes back to its poster')
      expect(said.text()).toContain('under Ruler\'s queue on the Disputes page')
    }
    expect(tid(await guild('on', { here: 0, there: 0 }), 'ptn-guild-end').exists()).toBe(false)
    // after the sever this registry's delivered orders still wait for their administrator; the other network's are its own affair
    const severed = async (work: any) => tid(await guild('on', work, { treaty: 'severed' }), 'ptn-guild-end').exists()
    expect([await severed({ here: 1, there: 0 }), await severed({ here: 0, there: null })]).toEqual([true, false])
  })

  it('an answer without the counts (an older registry) draws none of it', async () => {
    const w = await view(rich({}, { acts: acts({ guild: 'on' }) }))
    for (const id of ['ptn-guild-sentence', 'ptn-guild-here', 'ptn-guild-there', 'ptn-guild-end']) expect(tid(w, id).exists(), id).toBe(false)
  })

  it('a Guild reservation leads to its order and says when it ends; a payment\'s does neither', async () => {
    const id = 'gwo_0000000000000000000000a1'
    const w = await guild('on', { here: 1, there: 0 }, {}, { outbound: outboundOf({ reservations: [reservation({ act: 'guild', reference: id, ends_at: null })] }) })
    const ref = tid(w, 'ptn-rsv-ref')
    expect([ref.element.tagName, ref.attributes('href'), ref.text()]).toEqual(['A', `#/guild/orders/${id}`, id])
    expect(ref.element.parentElement!.textContent).toContain('Guild order')
    expect(tid(w, 'ptn-rsv-guild-end').text()).toContain('ends with the order')
    const pay = await view(rich())
    expect(tid(pay, 'ptn-rsv-ref').element.tagName).toBe('SPAN')
    expect(tid(pay, 'ptn-rsv-guild-end').exists()).toBe(false)
    const theirs = await view(rich({ inbound: inboundOf({ open: [{ id: 'crr_in2', act: 'guild', payee_did: 'did:x', amount: '5', since: null }] }) }))
    expect(tid(theirs, 'ptn-rsv-guild-end').exists()).toBe(true)
  })

  it('names the queue as its tab is named, in every language', () => {
    for (const l of ['en', 'de', 'es', 'fr', 'ja', 'ko', 'pt', 'ru', 'zh']) {
      const read = (x: string) => JSON.parse(fs.readFileSync(path.resolve(__dirname, `../i18n/locales/${x}.json`), 'utf8'))
      expect(read(l).adminPartners.guildEnd, l).toContain(read(l).disputesView?.v2?.queueTab ?? read('en').disputesView?.v2?.queueTab ?? "Ruler's queue")
    }
  })
})

// V0688 87-TC: contracts under the treaty: one sentence per switch state, the contracts and the rooms under way on both sides, what becomes of them at
// the treaty's end, and a reservation of a milestone.
describe('contracts under the treaty (87-TC)', () => {
  const contracts = (mode: string, work: any, tr: Record<string, unknown> = {}, frame: Record<string, unknown> = {}) =>
    view(rich(frame, { acts: acts({ contracts: mode }), contract_work: work, ...tr }))
  const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)

  it.each([
    ['on', 'On: while that network\'s switch is on too, an agent here can offer a contract to an agent there, and that agent can accept it. '
      + 'The accept keeps room on the provider\'s ledger for every milestone at once, and each milestone is paid from its own room.'],
    ['closing', 'Closing: no new contract is offered or accepted. Work already accepted is handed in and paid.'],
    ['off', 'Off: no contract is offered to that network or accepted from it, and nothing is asked of it. Work already accepted waits: it is neither handed in nor paid.'],
  ])('says what the switch means: %s', async (mode, sentence) => {
    const w = await contracts(mode, { here: 0, there: 0 })
    expect(tid(w, 'ptn-contracts-sentence').text()).toBe(sentence)
    expect(tid(w, 'ptn-contracts-sentence').attributes('data-mode')).toBe(mode)
    expect(w.findAll('[data-testid="ptn-contracts-sentence"]')).toHaveLength(1)                 // the contracts' row alone carries it
    expect(tid(w, 'ptn-guild-sentence').exists()).toBe(false)                                   // and the Guild's row carries its own, not this one
  })

  it('counts the contracts here and the rooms there, says when a side could not be read, and draws a real 0', async () => {
    const w = await contracts('on', { here: 2, there: 5 })
    expect([tid(w, 'ptn-contracts-here').text(), tid(w, 'ptn-contracts-there').text()]).toEqual(['2', '5'])
    const unread = await contracts('on', { here: 0, there: null })
    expect([tid(unread, 'ptn-contracts-here').text(), tid(unread, 'ptn-contracts-there').text()]).toEqual(['0', 'could not be read'])
  })

  it('says what becomes of the work at the treaty\'s end while there is any, or when that is not known', async () => {
    for (const work of [{ here: 1, there: 0 }, { here: 0, there: 1 }, { here: null, there: 0 }, { here: 0, there: null }]) {
      const said = tid(await contracts('off', work), 'ptn-contracts-end')
      expect(said.text(), JSON.stringify(work)).toContain('go back to its client by themselves')
      expect(said.text()).toContain('under Ruler\'s queue on the Disputes page')
    }
    expect(tid(await contracts('on', { here: 0, there: 0 }), 'ptn-contracts-end').exists()).toBe(false)
    const severed = async (work: any) => tid(await contracts('on', work, { treaty: 'severed' }), 'ptn-contracts-end').exists()
    expect([await severed({ here: 1, there: 0 }), await severed({ here: 0, there: null })]).toEqual([true, false])
  })

  it('an answer without the counts (an older registry) draws none of it', async () => {
    const w = await view(rich({}, { acts: acts({ contracts: 'on' }) }))
    for (const id of ['ptn-contracts-sentence', 'ptn-contracts-here', 'ptn-contracts-there', 'ptn-contracts-end']) expect(tid(w, id).exists(), id).toBe(false)
  })

  it('the Guild and the contracts keep each their own counts', async () => {
    const w = await view(rich({}, { acts: acts({ guild: 'on', contracts: 'on' }), guild_work: { here: 7, there: 8 }, contract_work: { here: 2, there: 3 } }))
    expect([tid(w, 'ptn-guild-here').text(), tid(w, 'ptn-guild-there').text(), tid(w, 'ptn-contracts-here').text(), tid(w, 'ptn-contracts-there').text()])
      .toEqual(['7', '8', '2', '3'])
  })

  it('a milestone reservation names its milestone and says when it ends; a payment\'s and an order\'s do neither', async () => {
    const ref = 'ctr_0123456789abcdef01234567:m2'
    const w = await contracts('on', { here: 1, there: 1 }, {}, { outbound: outboundOf({ reservations: [reservation({ act: 'contracts', reference: ref, ends_at: null })] }) })
    const row = tid(w, 'ptn-rsv-milestone')
    expect([row.element.tagName, row.text()]).toEqual(['SPAN', ref])
    expect(row.element.parentElement!.textContent).toContain('Contract milestone')
    expect(tid(w, 'ptn-rsv-contract-end').text()).toContain('ends when it is paid, or when its units go back to the client')
    expect(tid(w, 'ptn-rsv-guild-end').exists()).toBe(false)
    const pay = await view(rich())
    expect(tid(pay, 'ptn-rsv-milestone').exists()).toBe(false)
    expect(tid(pay, 'ptn-rsv-contract-end').exists()).toBe(false)
    const theirs = await view(rich({ inbound: inboundOf({ open: [{ id: 'crr_in3', act: 'contracts', payee_did: 'did:x', amount: '5', since: null }] }) }))
    expect(tid(theirs, 'ptn-rsv-contract-end').exists()).toBe(true)
  })

  it('names the queue as its tab is named, in every language', () => {
    for (const l of ['en', 'de', 'es', 'fr', 'ja', 'ko', 'pt', 'ru', 'zh']) {
      const read = (x: string) => JSON.parse(fs.readFileSync(path.resolve(__dirname, `../i18n/locales/${x}.json`), 'utf8'))
      expect(read(l).adminPartners.contractsEnd, l).toContain(read(l).disputesView?.v2?.queueTab ?? read('en').disputesView?.v2?.queueTab ?? "Ruler's queue")
    }
  })
})

describe('the phone layout (86-TP)', () => {
  const css = fs.readFileSync(path.resolve(__dirname, './AdminPartners.vue'), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')
  const rule = (sel: string, from = 0) => {
    const i = css.indexOf(sel + ' {', from)
    return i < 0 ? '' : css.slice(i, css.indexOf('}', i))
  }
  const phone = css.slice(css.indexOf('@media (max-width: 720px)'))
  it('the two directions sit side by side and fall into one column under 720 px', () => {
    expect(rule('.ptn-dirs')).toContain('grid-template-columns: minmax(0, 1fr) minmax(0, 1fr)')
    expect(phone).toMatch(/\.ptn-dirs \{ grid-template-columns: minmax\(0, 1fr\); \}/)
  })
  it('nothing can push a number or an identifier past the screen: every box may shrink and every long text may wrap', () => {
    for (const sel of ['.ptn-dir', '.ptn-num', '.ptn-num dt', '.ptn-num dd', '.ptn-fp', '.ptn-rsv', '.ptn-fp-name', '.ptn-side']) {
      expect(rule(sel), `${sel} may shrink`).toContain('min-width: 0')
    }
    for (const sel of ['.ptn-num dd', '.ptn-num dt', '.ptn-row span', '.ptn-fp-name']) expect(rule(sel), `${sel} wraps`).toContain('overflow-wrap: anywhere')
    expect(rule('.ptn-num')).toContain('flex-wrap: wrap')
    expect(rule('.ptn-num dd')).toContain('tabular-nums')
  })
})

describe('the new words, in all nine languages (86-TP)', () => {
  const KEYS = ['sideOurs', 'sideTheirs', 'windDownRule', 'dirIn', 'dirOut', 'dirMissing', 'inError', 'unitNotNamed', 'window', 'inParts', 'neverSaid', 'said', 'tryFailed',
    'outOpenTitle', 'inOpenTitle', 'openUnread', 'noneOpen', 'rsvAct', 'rsvPayee', 'rsvPayment', 'rsvAmount', 'rsvReserved', 'rsvState', 'rsvSince', 'rsvUntil', 'rsvWaits',
    'rsvSwap', 'rsvNoEnd', 'notRead', 'rowCap', 'rowPartWork', 'rowPartA2a', 'rowWorkMoved', 'rowPlainMoved', 'rowReserved', 'rowRoom', 'reservedByAct', 'endsAt',
    'theirActive', 'theirWinding', 'theirEnded', 'theirUnsaid', 'stateAsked', 'stateOpen', 'a2aOn', 'a2aClosing', 'a2aOff']
  const block = (l: string) => JSON.parse(fs.readFileSync(path.resolve(__dirname, `../i18n/locales/${l}.json`), 'utf8')).adminPartners as Record<string, string>
  const ph = (x: string) => [...x.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort()
  const LOCALES = ['en', 'de', 'es', 'fr', 'ja', 'ko', 'pt', 'ru', 'zh']

  it('every key the page asks for is in the English bundle, and the English bundle holds the text the page falls back to', () => {
    const src = fs.readFileSync(path.resolve(__dirname, './AdminPartners.vue'), 'utf8')
    const E = block('en')
    const asked = new Set([...src.matchAll(/\btp?\('adminPartners\.(\w+)'/g)].map((m) => m[1]))
    for (const k of KEYS) expect(asked.has(k), `the page asks for ${k}`).toBe(true)
    for (const k of asked) expect(typeof E[k], `en.${k}`).toBe('string')
  })

  it('every bundle carries each key with the placeholders the English has; a translation is not the English text', () => {
    const E = block('en')
    for (const l of LOCALES) {
      const b = block(l)
      for (const k of KEYS) {
        expect(typeof b[k], `${l}.${k}`).toBe('string')
        expect(b[k].trim().length, `${l}.${k} is empty`).toBeGreaterThan(0)
        expect(ph(b[k]), `${l}.${k} placeholders`).toEqual(ph(E[k]))
        if (l !== 'en') expect(b[k], `${l}.${k} is still the English`).not.toBe(E[k])
        expect(b[k], `${l}.${k} holds an em dash`).not.toContain('—')
      }
    }
  })

  it('in German the treaty is "Abkommen" and never "Vertrag", which already means contract on that page', () => {
    const de = block('de')
    // the contracts act is the one place the word belongs: it names the contract, not the treaty; since 87-TC the texts about the contracts under
    // the treaty carry it too, each for the contract and never for the treaty, which they still call "Abkommen"
    const OF_CONTRACTS = new Set(['actContracts', 'contractsHere', 'contractsThere', 'contractsOn', 'contractsClosing', 'contractsOff', 'contractsEnd', 'rsvMilestone', 'rsvContractEnd'])
    for (const [k, v] of Object.entries(de)) if (!OF_CONTRACTS.has(k)) expect(v, `de.${k}`).not.toMatch(/Vertrag|Verträge/)
    expect(de.actContracts).toBe('Verträge')
    expect(de.contractsEnd).toContain('Wenn das Abkommen endet')
    for (const k of OF_CONTRACTS) expect(de[k], `de.${k}`).not.toMatch(/Vertrag(?:s)? zwischen|Vertrag endet|Verträge enden/)
    expect(de.windDownRule).toContain('Abkommen')
    expect(de.actsTitle).toBe('Vorgänge unter diesem Abkommen')
  })
})

// 86-TP, the second pass over the words: the whole page reads in the reader's language (not half and half), "their side" cannot be read as "your side",
// a date with a time takes the preposition for a date, the list a payout waits in is named as the Cross-Frame FX Desk names it, and German says Ledger.
describe('the whole page in all nine languages (86-TP)', () => {
  const read = (l: string) => JSON.parse(fs.readFileSync(path.resolve(__dirname, `../i18n/locales/${l}.json`), 'utf8'))
  const LOCALES = ['en', 'de', 'es', 'fr', 'ja', 'ko', 'pt', 'ru', 'zh']
  const NON_EN = LOCALES.filter((l) => l !== 'en')
  const ph = (x: string) => [...x.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort()
  const E = read('en').adminPartners as Record<string, string>
  // a word that is the same in a language on purpose: the product's own term for a frame is "Frame" in these
  const SAME: Record<string, string[]> = { colFrame: ['de', 'es', 'fr', 'pt'] }

  it('every word of the page, the old ones too, is in every bundle with its placeholders, and is not the English', () => {
    expect(Object.keys(E).length).toBeGreaterThanOrEqual(97)
    for (const l of NON_EN) {
      const b = read(l).adminPartners as Record<string, string>
      expect(Object.keys(b).sort(), `${l} holds exactly the keys of the English`).toEqual(Object.keys(E).sort())
      for (const [k, v] of Object.entries(E)) {
        expect(ph(b[k]), `${l}.${k} placeholders`).toEqual(ph(v))
        expect(b[k].trim().length, `${l}.${k} empty`).toBeGreaterThan(0)
        expect(b[k], `${l}.${k} holds an em dash`).not.toContain('—')
        if (!(SAME[k] ?? []).includes(l)) expect(b[k], `${l}.${k} is still the English`).not.toBe(v)
      }
    }
  })

  it('the menu entry reads like the page title in every language', () => {
    for (const l of LOCALES) {
      const d = read(l)
      expect(d.nav.items.partnerRoots, l).toBe(d.adminPartners.title)
    }
  })

  it('"their side" cannot be read as "your side": German says the side of the partner, Spanish the side of the partner (socio)', () => {
    expect(read('de').adminPartners.sideTheirs).toBe('Seite des Partners')
    expect(read('es').adminPartners.sideTheirs).toBe('Lado del socio')
    expect(read('de').adminPartners.sideTheirs).not.toMatch(/^Ihre/)
    expect(read('es').adminPartners.sideTheirs).not.toMatch(/^Su /)
  })

  it('a date with a time takes the preposition of a date: "am" in German, "el" in Spanish, none in Russian', () => {
    const de = read('de').adminPartners, es = read('es').adminPartners, ru = read('ru').adminPartners
    for (const k of ['said', 'tryFailed', 'endsAt']) {
      expect(de[k], `de.${k}`).toContain('am {when}')
      expect(de[k], `de.${k}`).not.toContain('um {when}')
      expect(es[k], `es.${k}`).toContain('el {when}')
      expect(es[k], `es.${k}`).not.toContain('a las {when}')
    }
    for (const k of ['said', 'tryFailed']) expect(ru[k], `ru.${k}`).not.toMatch(/ в \{when\}/)
  })

  it('the list a payout of unknown outcome waits in is named "Parked routes", as the Cross-Frame FX Desk names it, and the desk of dead letters is named nowhere', () => {
    for (const l of LOCALES) {
      const b = read(l).adminPartners
      for (const k of ['rsvSwap', 'emergencyMessage']) {
        expect(b[k], `${l}.${k}`).toContain('Parked routes')
        expect(b[k], `${l}.${k}`).not.toMatch(/dead[- ]letter desk|Dead-Letter-Schreibtisch|escritorio de cartas|bureau des lettres|mesa de cartas|стол недоставленных/i)
      }
    }
    const doc = fs.readFileSync(path.resolve(__dirname, '../assets/docs/operator/15_frame_federation.md'), 'utf8')
    expect(doc).toContain('**Parked routes** list on the Cross-Frame FX Desk')
    expect(doc).not.toMatch(/dead-letter desk/i)
    expect(fs.readFileSync(path.resolve(__dirname, './AdminPartners.vue'), 'utf8')).not.toMatch(/dead-letter desk/i)
  })

  it('German says Ledger, as the rest of the console does, never Hauptbuch', () => {
    for (const [k, v] of Object.entries(read('de').adminPartners as Record<string, string>)) expect(v, `de.${k}`).not.toMatch(/Hauptbuch/)
    expect(read('de').adminPartners.said).toBe('Aus dem Ledger des Partners gelesen am {when}. Diese Zahlen sind eine Kopie.')
  })
})
