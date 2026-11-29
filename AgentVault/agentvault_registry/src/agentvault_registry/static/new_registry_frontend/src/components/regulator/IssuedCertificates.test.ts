import { describe, it, expect, vi, afterEach } from 'vitest'
import { mount } from '@vue/test-utils'
import V from '@/services/regulator/regulator.vectors.json'
import type { IssuedCertificate } from '@/services/regulator/regulator'
import IssuedCertificates from './IssuedCertificates.vue'

/**
 * V0674 74-RF1: the regulator's issued certificates, on its own page. Each row says what it permits, its state and its delivery (with the registry's own error);
 * deliver again is offered only to a live one; withdrawing goes behind a confirmation that asks for the reason, so a certificate cannot be withdrawn by one click.
 */
const NOW = new Date('2026-12-01T00:00:00Z')
const row = (over: Partial<IssuedCertificate> = {}): IssuedCertificate => ({
  hash: V.certificate_hash, subject_trust_domain: 'sandbox-alpha.theprotocol.cloud', subject_name: 'Sandbox Alpha', certificate: V.certificate,
  issued_at: '2026-11-20T09:00:00+00:00', expires_at: '2027-02-20T09:00:00+00:00', delivered_at: '2026-11-20T09:01:00+00:00', delivery_error: null,
  withdrawn_at: null, withdrawn_reason: null, ...over,
})
const mountIt = (rows: IssuedCertificate[], busyHash: string | null = null) =>
  mount(IssuedCertificates, { props: { rows, busyHash, now: NOW }, global: { stubs: { Icon: true, teleport: true } } })

afterEach(() => { vi.unstubAllGlobals() })

describe('the issued certificates', () => {
  it('marks a demonstration regulator\'s certificate, and no other (V0674 74-DM)', () => {
    expect(mountIt([row({ demonstration: true })]).find('[data-testid="rg-cert-demonstration"]').text()).toMatch(/Demonstration/)
    expect(mountIt([row()]).find('[data-testid="rg-cert-demonstration"]').exists()).toBe(false)
  })

  it('says when there are none', () => {
    const w = mountIt([])
    expect(w.find('[data-testid="rg-issued-empty"]').exists()).toBe(true)
    expect(w.find('[data-testid="rg-cert-state"]').exists()).toBe(false)
  })

  it('shows the frame, what the certificate permits, when, its state and its delivery', () => {
    const w = mountIt([row()])
    const r = w.find('[data-testid^="rg-cert-"]')
    expect(r.text()).toContain('Sandbox Alpha')
    expect(r.text()).toContain('sandbox-alpha.theprotocol.cloud')
    expect(w.find('[data-testid="rg-cert-state"]').text()).toBe('live')
    // V0677 77-RW: the acts in words, each id on hover
    expect(w.find('[data-testid="rg-cert-scope"]').text()).toContain('AGORA listing')
    expect(w.find('[data-testid="rg-cert-scope"]').text()).toContain('the purchase lane')
    expect(w.find('[data-testid="rg-cert-scope"]').text()).not.toMatch(/exchange\.listing|fiat\.lane/)
    expect(w.find('[data-act="exchange.listing"]').attributes('title')).toBe('exchange.listing: its name in the API')
    expect(w.find('[data-testid="rg-cert-scope"]').text()).toContain('CH · financial')
    expect(w.find('[data-testid="rg-cert-delivery"]').attributes('data-delivery')).toBe('delivered')
  })

  it('a failed delivery names the registry\'s own error, a waiting one says it was not delivered yet, and a live one can be delivered again', async () => {
    const failed = mountIt([row({ delivered_at: null, delivery_error: '502 unreachable: connection refused' })])
    expect(failed.find('[data-testid="rg-cert-delivery"]').text()).toContain('502 unreachable: connection refused')
    expect(failed.find('[data-testid="rg-cert-delivery"]').attributes('data-delivery')).toBe('failed')
    expect(mountIt([row({ delivered_at: null })]).find('[data-testid="rg-cert-delivery"]').attributes('data-delivery')).toBe('waiting')
    await failed.find('[data-testid="rg-deliver"]').trigger('click')
    expect(failed.emitted('deliver')).toEqual([[V.certificate_hash]])
  })

  it('a withdrawn certificate says so with the reason and offers neither deliver nor withdraw; an expired one offers only withdraw', () => {
    const w = mountIt([row({ withdrawn_at: '2026-11-25T10:00:00+00:00', withdrawn_reason: 'the frame was suspended' })])
    expect(w.find('[data-testid="rg-cert-state"]').text()).toBe('withdrawn')
    expect(w.find('[data-testid="rg-cert-withdrawn"]').text()).toContain('the frame was suspended')
    expect(w.find('[data-testid="rg-deliver"]').exists()).toBe(false)
    expect(w.find('[data-testid="rg-withdraw"]').exists()).toBe(false)
    const e = mountIt([row({ expires_at: '2026-11-30T00:00:00+00:00' })])
    expect(e.find('[data-testid="rg-cert-state"]').text()).toBe('expired')
    expect(e.find('[data-testid="rg-deliver"]').exists()).toBe(false)
    expect(e.find('[data-testid="rg-withdraw"]').exists()).toBe(true)
  })

  it('withdrawing asks first, needs a stated reason, and sends nothing until it is confirmed', async () => {
    const w = mountIt([row()])
    expect(w.find('.ca-overlay').exists()).toBe(false)
    await w.find('[data-testid="rg-withdraw"]').trigger('click')
    expect(w.find('.ca-overlay').exists()).toBe(true)
    expect(w.text()).toContain('Sandbox Alpha')
    expect(w.text()).toMatch(/cannot be undone/i)
    const confirm = () => w.find('.ca-btn:not(.ca-btn--ghost)')
    expect((confirm().element as HTMLButtonElement).disabled).toBe(true)
    await w.find('textarea').setValue('short')
    expect((confirm().element as HTMLButtonElement).disabled).toBe(true)                      // under 8 characters is no reason
    expect(w.emitted('withdraw')).toBeUndefined()
    await w.find('textarea').setValue('the frame was suspended by the authority')
    expect((confirm().element as HTMLButtonElement).disabled).toBe(false)
    await confirm().trigger('click')
    expect(w.emitted('withdraw')).toEqual([[{ hash: V.certificate_hash, reason: 'the frame was suspended by the authority' }]])
    expect(w.find('.ca-overlay').exists()).toBe(false)
  })

  it('"keep it" closes the question and withdraws nothing', async () => {
    const w = mountIt([row()])
    await w.find('[data-testid="rg-withdraw"]').trigger('click')
    await w.find('.ca-btn--ghost').trigger('click')
    expect(w.find('.ca-overlay').exists()).toBe(false)
    expect(w.emitted('withdraw')).toBeUndefined()
  })

  it('while one action is in flight no other can start', () => {
    const w = mountIt([row(), row({ hash: 'b'.repeat(64), subject_name: 'Beta' })], V.certificate_hash)
    for (const b of w.findAll('[data-testid="rg-deliver"], [data-testid="rg-withdraw"]')) expect((b.element as HTMLButtonElement).disabled).toBe(true)
  })

  it('copies the certificate text as it is', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } })
    const w = mountIt([row()])
    await w.find('[data-testid="rg-copy"]').trigger('click')
    expect(writeText).toHaveBeenCalledWith(V.certificate)
  })
})
