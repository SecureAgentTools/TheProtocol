// V0674 74-RF2 (the Regulator in the console, a certified frame's side): the admin's "Certificates" view: the regulatory certificates this frame holds
// (state live, withdrawn or expired) and the frame's regulator binding (shown, set, removed behind a confirmation), each refusal shown as the API words it,
// a read that failed said so and never drawn as "none".
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ held: vi.fn(), binding: vi.fn(), put: vi.fn(), del: vi.fn(), flags: { platform: true, federation: true } }))
vi.mock('@/services/api/regulatoryAdmin', async (orig) => ({
  ...(await orig<any>()),
  regulatoryAdminApi: { held: h.held, binding: h.binding, putBinding: h.put, deleteBinding: h.del },
}))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ user: { is_admin: false, admin_platform: h.flags.platform, admin_federation: h.flags.federation } }) }))

import AdminCertificates from './AdminCertificates.vue'

const FUTURE = '2027-06-01T00:00:00+00:00'
const cert = (over: Record<string, unknown> = {}) => ({
  hash: 'h-' + Math.random().toString(16).slice(2, 8), regulator: 'Rosa Regulator', jurisdiction: 'CH', domain: 'payments',
  permitted_actions: ['stock_exchange', 'fiat_onramp'], expires_at: FUTURE, withdrawn_at: null, co_hosted: false, warning: null, ...over,
})
const stubs = {
  Icon: true, ViewAmbient: true,
  ConfirmActionModal: { props: ['show', 'title', 'message'], emits: ['close', 'confirm'],
    template: '<div v-if="show" data-testid="confirm"><span data-testid="confirm-title">{{ title }}</span><button data-testid="confirm-yes" @click="$emit(\'confirm\')">yes</button><button data-testid="confirm-no" @click="$emit(\'close\')">no</button></div>' },
}
async function view(opts: { held?: any; binding?: any } = {}) {
  h.held.mockReset(); h.binding.mockReset(); h.put.mockReset(); h.del.mockReset()
  if (opts.held instanceof Error) h.held.mockRejectedValue(opts.held)
  else h.held.mockResolvedValue(opts.held ?? { available: true, mode: 'shadow', certificates: [] })
  if (opts.binding instanceof Error) h.binding.mockRejectedValue(opts.binding)
  else h.binding.mockResolvedValue(opts.binding ?? { stored: false, path: '/.well-known/regulator-binding.json' })
  const w = mount(AdminCertificates, { global: { stubs } })
  await flushPromises()
  return w
}
const rows = (w: any) => w.findAll('[data-testid="crt-held-row"]')

beforeEach(() => { h.flags.platform = true; h.flags.federation = true })

describe('the certificates this frame holds', () => {
  it('shows a held certificate\'s regulated acts in words, each id on hover (77-RW)', async () => {
    const w = await view({ held: { available: true, mode: 'enforce', certificates: [cert({ hash: 'live', permitted_actions: ['exchange.ipo', 'registry.operation'] })] } })
    const acts = rows(w)[0].find('[data-testid="crt-acts"]')
    expect(acts.text()).toBe("AGORA launch, the registry's own operation")
    expect(acts.find('[data-act="exchange.ipo"]').attributes('title')).toBe('exchange.ipo: its name in the API')
  })

  it('lists each with its regulator, jurisdiction, domain, permitted actions, end and state, live first', async () => {
    const w = await view({ held: { available: true, mode: 'enforce', certificates: [
      cert({ hash: 'old', expires_at: '2026-01-01T00:00:00+00:00' }),
      cert({ hash: 'wd', withdrawn_at: '2026-11-10T00:00:00+00:00' }),
      cert({ hash: 'live' }),
    ] } })
    const r = rows(w)
    expect(r.map((x: any) => x.attributes('data-state'))).toEqual(['live', 'withdrawn', 'expired'])
    const first = r[0].text()
    expect(first).toContain('Rosa Regulator')
    expect(first).toContain('CH')
    expect(first).toContain('payments')
    expect(first).toContain('stock_exchange')
    expect(first).toContain('fiat_onramp')
    // V0677 77-RW: an id the words table does not know is shown as itself, with no hover
    expect(r[0].find('[data-act="stock_exchange"]').attributes('title')).toBeUndefined()
    expect(r[0].find('[data-testid="crt-state"]').text().toLowerCase()).toBe('live')
    expect(r[1].find('[data-testid="crt-state"]').text().toLowerCase()).toBe('withdrawn')
    expect(r[2].find('[data-testid="crt-state"]').text().toLowerCase()).toBe('expired')
    expect(w.find('[data-testid="crt-mode"]').text()).toContain('enforce')
  })

  it('shows the warning the registry gives (another country than the certificate names) and says when the regulator shares the host', async () => {
    const w = await view({ held: { available: true, mode: 'shadow', certificates: [
      cert({ warning: 'this frame declares its country as DE, the certificate names CH', co_hosted: true })] } })
    expect(rows(w)[0].text()).toContain('this frame declares its country as DE, the certificate names CH')
    expect(rows(w)[0].find('[data-testid="crt-cohosted"]').exists()).toBe(true)
  })

  it('a rail that is off says so (a 404 is not "none held")', async () => {
    const w = await view({ held: { available: false, mode: 'off', certificates: [] } })
    expect(w.find('[data-testid="crt-held-off"]').exists()).toBe(true)
    expect(w.find('[data-testid="crt-held-empty"]').exists()).toBe(false)
    expect(rows(w)).toHaveLength(0)
  })

  it('an empty list says this frame holds none', async () => {
    const w = await view()
    expect(w.find('[data-testid="crt-held-empty"]').exists()).toBe(true)
  })

  it('a failed read says so, with Try again, and does not claim the frame holds none', async () => {
    const w = await view({ held: new Error('boom') })
    expect(w.find('[data-testid="crt-held"] [data-read-failed]').exists()).toBe(true)
    expect(w.find('[data-testid="crt-held-empty"]').exists()).toBe(false)
    h.held.mockResolvedValue({ available: true, mode: 'shadow', certificates: [cert()] })
    await w.find('[data-testid="crt-held"] [data-testid="read-failed-retry"]').trigger('click')
    await flushPromises()
    expect(rows(w)).toHaveLength(1)
  })
})

describe('the regulator binding', () => {
  it('none stored: says so and offers the form', async () => {
    const w = await view()
    expect(w.find('[data-testid="crt-binding-none"]').exists()).toBe(true)
    expect(w.find('[data-testid="crt-binding-input"]').exists()).toBe(true)
    expect(w.find('[data-testid="crt-binding-remove"]').exists()).toBe(false)
  })

  it('stored and verifying: shows its hash, trust domain and valid-until, and offers the removal', async () => {
    const w = await view({ binding: { stored: true, verifies: true, sha256: 'a'.repeat(64), trust_domain: 'asia.theprotocol.cloud', valid_until: '2027-05-01T00:00:00+00:00', licence_key: 'k1', updated_at: '2026-11-20T10:00:00+00:00' } })
    const t = w.find('[data-testid="crt-binding-ok"]').text()
    expect(t).toContain('a'.repeat(64))
    expect(t).toContain('asia.theprotocol.cloud')
    expect(t).toContain('2027')
    expect(w.find('[data-testid="crt-binding-remove"]').exists()).toBe(true)
  })

  it('stored and NOT verifying: shows the API\'s own reason, not a green tick', async () => {
    const w = await view({ binding: { stored: true, verifies: false, why: 'the binding names another licence key', sha256: 'b'.repeat(64) } })
    expect(w.find('[data-testid="crt-binding-ok"]').exists()).toBe(false)
    expect(w.find('[data-testid="crt-binding-broken"]').text()).toContain('the binding names another licence key')
  })

  it('a failed read of the binding says so and does not say none is stored', async () => {
    const w = await view({ binding: new Error('boom') })
    expect(w.find('[data-testid="crt-binding-box"] [data-read-failed]').exists()).toBe(true)
    expect(w.find('[data-testid="crt-binding-none"]').exists()).toBe(false)
  })

  it('sets the document EXACTLY as pasted, then reads the status again and says it is stored', async () => {
    const w = await view()
    const doc = '{\n "payload": {"trust_domain": "x"},\n "signature": "s"\n}\n'
    h.put.mockResolvedValue({ stored: true, sha256: 'c'.repeat(64) })
    h.binding.mockResolvedValue({ stored: true, verifies: true, sha256: 'c'.repeat(64) })
    await w.find('[data-testid="crt-binding-input"]').setValue(doc)
    await w.find('[data-testid="crt-binding-set"]').trigger('click')
    await flushPromises()
    expect(h.put).toHaveBeenCalledWith(doc)
    expect(w.find('[data-testid="crt-msg"]').text().toLowerCase()).toContain('stored')
    expect(w.find('[data-testid="crt-binding-ok"]').exists()).toBe(true)
  })

  it('shows a refusal as the API words it and claims nothing stored', async () => {
    const w = await view()
    h.put.mockRejectedValue({ response: { status: 403, data: { detail: 'the regulator role is not switched on here (REGULATOR_ROLE_ENABLED)' } } })
    await w.find('[data-testid="crt-binding-input"]').setValue('{"a":1}')
    await w.find('[data-testid="crt-binding-set"]').trigger('click')
    await flushPromises()
    const msg = w.find('[data-testid="crt-msg"]')
    expect(msg.text()).toContain('the regulator role is not switched on here (REGULATOR_ROLE_ENABLED)')
    expect(msg.attributes('data-ok')).toBe('0')
    expect(w.find('[data-testid="crt-binding-ok"]').exists()).toBe(false)
  })

  it('does not send what cannot be a binding: nothing, not JSON, or over 16 KB (the problem is said, no request goes)', async () => {
    const w = await view()
    const set = w.find('[data-testid="crt-binding-set"]')
    expect(set.attributes('disabled')).toBeDefined()
    await w.find('[data-testid="crt-binding-input"]').setValue('not json')
    await set.trigger('click')
    expect(w.find('[data-testid="crt-binding-problem"]').text()).toMatch(/JSON/)
    await w.find('[data-testid="crt-binding-input"]').setValue(JSON.stringify({ a: 'x'.repeat(16 * 1024) }))
    await set.trigger('click')
    expect(w.find('[data-testid="crt-binding-problem"]').text()).toMatch(/16 KB/)
    expect(h.put).not.toHaveBeenCalled()
  })

  it('removes it only after a confirmation, and shows a refusal as the API words it', async () => {
    const w = await view({ binding: { stored: true, verifies: true, sha256: 'd'.repeat(64) } })
    await w.find('[data-testid="crt-binding-remove"]').trigger('click')
    expect(h.del).not.toHaveBeenCalled()
    expect(w.find('[data-testid="confirm"]').exists()).toBe(true)
    await w.find('[data-testid="confirm-no"]').trigger('click')
    expect(h.del).not.toHaveBeenCalled()
    h.del.mockRejectedValue({ response: { data: { detail: 'only a mainframe holds a regulator binding' } } })
    await w.find('[data-testid="crt-binding-remove"]').trigger('click')
    await w.find('[data-testid="confirm-yes"]').trigger('click')
    await flushPromises()
    expect(h.del).toHaveBeenCalledTimes(1)
    expect(w.find('[data-testid="crt-msg"]').text()).toContain('only a mainframe holds a regulator binding')
  })

  it('after a confirmed removal reads the status again', async () => {
    const w = await view({ binding: { stored: true, verifies: true, sha256: 'e'.repeat(64) } })
    h.del.mockResolvedValue({ removed: true })
    h.binding.mockResolvedValue({ stored: false })
    await w.find('[data-testid="crt-binding-remove"]').trigger('click')
    await w.find('[data-testid="confirm-yes"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="crt-binding-none"]').exists()).toBe(true)
  })
})

describe('what a person without the federation flag sees', () => {
  it('the binding is shown but not changed: no form, no removal (the API would refuse them), and the page says which flag it wants', async () => {
    h.flags.federation = false
    const w = await view({ binding: { stored: true, verifies: true, sha256: 'f'.repeat(64) } })
    expect(w.find('[data-testid="crt-binding-input"]').exists()).toBe(false)
    expect(w.find('[data-testid="crt-binding-remove"]').exists()).toBe(false)
    expect(w.find('[data-testid="crt-binding-flag"]').exists()).toBe(true)
  })
})
