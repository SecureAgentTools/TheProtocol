import { describe, it, expect, vi, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import V from '@/services/regulator/regulator.vectors.json'
import { readWithdrawalList, type Jwk, type WithdrawalList } from '@/services/regulator/certificate'
import type { LicenceChain } from '@/services/regulator/licenceChain'
import CertificateChecker from './CertificateChecker.vue'

/**
 * V0674 74-RF1: "verify a certificate" on the public Regulator page. A visitor pastes a certificate and reads, checked in the browser against the regulator's published key,
 * who issued it, to whom, for what, until when, and whether it is withdrawn. A good, a changed-byte and a withdrawn certificate each read as what they are; what could not be
 * checked says so; and nothing pasted is sent anywhere. The certificates are the registry's own signing code's (regulator.vectors.json).
 */
const KEY = V.jwk as Jwk
const TD = 'sandbox-r.theprotocol.cloud'
let LIST: WithdrawalList
const CHAIN = (ok: boolean | null, reason = 'signed by genesis-test.theprotocol.cloud, active on its list'): LicenceChain => ({ ok, reason, steps: [], genesis: null, licenceHash: null, signedKey: null })

afterEach(() => { vi.unstubAllGlobals(); vi.useRealTimers() })

async function open(props: Partial<{ keyJwk: Jwk | null; list: WithdrawalList | null; regulatorTrustDomain: string | null; licence: LicenceChain | null }> = {}) {
  LIST = await readWithdrawalList(V.withdrawal_list, KEY)
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-12-01T12:00:00Z'))                     // inside the vector certificate's dates
  return mount(CertificateChecker, { props: { keyJwk: KEY, regulatorTrustDomain: TD, list: LIST, licence: CHAIN(true), ...props }, global: { stubs: { Icon: true } } })
}

async function check(w: ReturnType<typeof mount>, text: string) {
  await w.find('[data-testid="rg-paste"]').setValue(text)
  await w.find('[data-testid="rg-run"]').trigger('click')
  // the verdict of a PREVIOUS check in the same test is still on the page until this one ends: wait for the run to finish (the button is disabled while it runs), not for "a verdict exists"
  await vi.waitFor(() => {
    expect(w.find('[data-testid="rg-run"]').attributes('disabled')).toBeUndefined()
    expect(w.find('[data-testid="rg-verdict"]').exists()).toBe(true)
  })
  await flushPromises()
}

function tampered(): string {
  const [h, p, s] = V.certificate.split('.')
  const body = JSON.parse(atob(p.replace(/-/g, '+').replace(/_/g, '/')))
  body.jurisdiction = 'DE'
  return [h, btoa(JSON.stringify(body)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, ''), s].join('.')
}

describe('verify a certificate', () => {
  it('a demonstration regulator\'s certificate says Demonstration beside its facts, a real one does not (V0674 74-DM)', async () => {
    const [h, p, sig] = V.certificate.split('.')
    const body = JSON.parse(atob(p.replace(/-/g, '+').replace(/_/g, '/')))
    body.demonstration = true
    const demo = [h, btoa(JSON.stringify(body)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, ''), sig].join('.')
    const w = await open()
    await check(w, demo)
    expect(w.find('[data-testid="rg-f-demonstration"]').text()).toMatch(/Demonstration/)
    await check(w, V.certificate)
    expect(w.find('[data-testid="rg-f-demonstration"]').exists()).toBe(false)
  })

  it('says first that nothing pasted leaves the browser, and offers nothing to check until something is pasted', async () => {
    const w = await open()
    expect(w.find('[data-testid="rg-private"]').text()).toMatch(/never sent anywhere/i)
    expect((w.find('[data-testid="rg-run"]').element as HTMLButtonElement).disabled).toBe(true)
    await w.find('[data-testid="rg-paste"]').setValue('  ')
    expect((w.find('[data-testid="rg-run"]').element as HTMLButtonElement).disabled).toBe(true)
    expect(w.find('[data-testid="rg-verdict"]').exists()).toBe(false)
  })

  it('a good certificate: genuine and in force, every check passed, and who, to whom, for what and until when', async () => {
    const w = await open()
    await check(w, V.certificate)
    expect(w.find('[data-testid="rg-verdict"]').attributes('data-verdict')).toBe('in_force')
    expect(w.find('[data-testid="rg-verdict"]').text()).toMatch(/genuine, and in force/i)
    const checks = w.findAll('[data-testid^="rg-check-"]')
    expect(checks.map((c) => c.attributes('data-testid'))).toEqual(['rg-check-format', 'rg-check-type', 'rg-check-key', 'rg-check-signature', 'rg-check-regulator', 'rg-check-licence', 'rg-check-period', 'rg-check-withdrawn'])
    expect(checks.every((c) => c.attributes('data-ok') === 'true')).toBe(true)
    expect(w.find('[data-testid="rg-facts"] h4').text()).toBe('What it certifies')
    expect(w.find('[data-testid="rg-f-issuer"]').text()).toBe(TD)
    expect(w.find('[data-testid="rg-f-subject"]').text()).toBe('Sandbox Alpha (Prüfung) (sandbox-alpha.theprotocol.cloud)')
    // V0677 77-RW: the acts in words, each id on hover
    expect(w.find('[data-testid="rg-f-scope"]').text()).toContain('AGORA listing')
    expect(w.find('[data-testid="rg-f-scope"]').text()).toContain('the purchase lane')
    expect(w.find('[data-testid="rg-f-scope"]').text()).not.toMatch(/exchange\.listing|fiat\.lane/)
    expect(w.find('[data-testid="rg-f-scope"] [data-act="fiat.lane"]').attributes('title')).toBe('fiat.lane: its name in the API')
    expect(w.find('[data-testid="rg-f-scope"]').text()).toContain('CH · financial')
    expect(w.find('[data-testid="rg-f-until"]').text()).toMatch(/2027/)
    expect(w.find('[data-testid="rg-f-hash"]').text()).toBe(V.certificate_hash)
  })

  it('a changed byte: not genuine, the signature check failed, and the facts are labelled as only what the text says', async () => {
    const w = await open()
    await check(w, tampered())
    expect(w.find('[data-testid="rg-verdict"]').attributes('data-verdict')).toBe('forged')
    expect(w.find('[data-testid="rg-verdict"]').text()).toMatch(/not genuine/i)
    expect(w.find('[data-testid="rg-check-signature"]').attributes('data-ok')).toBe('false')
    expect(w.find('[data-testid="rg-facts"] h4').text()).toMatch(/not confirmed/i)
    expect(w.find('[data-testid="rg-facts"] h4').text()).not.toBe('What it certifies')
  })

  it('a withdrawn certificate: genuine, withdrawn, and when', async () => {
    const w = await open()
    await check(w, V.certificate_other)
    expect(w.find('[data-testid="rg-verdict"]').attributes('data-verdict')).toBe('withdrawn')
    expect(w.find('[data-testid="rg-verdict"]').text()).toMatch(/withdrawn/i)
    expect(w.find('[data-testid="rg-verdict"]').text()).toMatch(/2022|Nov/)                     // the time it went on the list, in the reader's own locale
    expect(w.find('[data-testid="rg-check-withdrawn"]').attributes('data-ok')).toBe('false')
    expect(w.find('[data-testid="rg-check-signature"]').attributes('data-ok')).toBe('true')
  })

  it('takes the JSON a regulator hands out as well as the bare certificate', async () => {
    const w = await open()
    await check(w, JSON.stringify({ hash: V.certificate_hash, certificate: V.certificate }))
    expect(w.find('[data-testid="rg-verdict"]').attributes('data-verdict')).toBe('in_force')
  })

  it('what is no certificate says so, and a signed list pasted by mistake is not taken for one', async () => {
    const w = await open()
    await check(w, 'hello')
    expect(w.find('[data-testid="rg-verdict"]').attributes('data-verdict')).toBe('malformed')
    await check(w, V.withdrawal_list)
    expect(w.find('[data-testid="rg-verdict"]').attributes('data-verdict')).toBe('malformed')
    expect(w.find('[data-testid="rg-check-type"]').attributes('data-ok')).toBe('false')
    expect(w.find('[data-testid="rg-facts"]').exists()).toBe(false)
  })

  it('names what it could not check: no published key, or a withdrawal list it could not read', async () => {
    const noKey = await open({ keyJwk: null })
    expect(noKey.find('[data-testid="rg-nokey"]').exists()).toBe(true)
    await check(noKey, V.certificate)
    expect(noKey.find('[data-testid="rg-verdict"]').attributes('data-verdict')).toBe('unverifiable')
    expect(noKey.find('[data-testid="rg-check-signature"]').attributes('data-ok')).toBe('null')
    const noList = await open({ list: { state: 'unavailable', withdrawn: [] } })
    await check(noList, V.certificate)
    expect(noList.find('[data-testid="rg-verdict"]').attributes('data-verdict')).toBe('genuine_unchecked')
    expect(noList.find('[data-testid="rg-check-withdrawn"]').attributes('data-ok')).toBe('null')
  })

  it('clears what was pasted and the verdict', async () => {
    const w = await open()
    await check(w, V.certificate)
    await w.find('[data-testid="rg-clear"]').trigger('click')
    expect((w.find('[data-testid="rg-paste"]').element as HTMLTextAreaElement).value).toBe('')
    expect(w.find('[data-testid="rg-verdict"]').exists()).toBe(false)
  })

  it('sends nothing anywhere while it checks', async () => {
    const f = vi.fn()
    vi.stubGlobal('fetch', f)
    const w = await open()
    await check(w, V.certificate)
    await check(w, tampered())
    expect(f).not.toHaveBeenCalled()
  })

  it('"in force" shows the licence check among the others, passed', async () => {
    const w = await open()
    await check(w, V.certificate)
    expect(w.find('[data-testid="rg-verdict"]').attributes('data-verdict')).toBe('in_force')
    expect(w.find('[data-testid="rg-check-licence"]').attributes('data-ok')).toBe('true')
    expect(w.find('[data-testid="rg-check-licence"]').text()).toMatch(/licence verifies to the network's genesis/)
    expect(w.find('[data-testid="rg-verdict"] .rgc-why').text()).toMatch(/licence verifies to the network's genesis/)
  })

  it('a licence that does not verify: not in force, the reason on its row, and the facts are not shown as certified', async () => {
    const w = await open({ licence: CHAIN(false, 'the genesis signature on the licence does not verify') })
    await check(w, V.certificate)
    const v = w.find('[data-testid="rg-verdict"]')
    expect(v.attributes('data-verdict')).toBe('licence_failed')
    expect(v.find('h3').text()).toMatch(/licence does not verify/)
    expect(w.find('[data-testid="rg-check-licence"]').attributes('data-ok')).toBe('false')
    expect(w.find('[data-testid="rg-check-licence"]').text()).toContain('the genesis signature on the licence does not verify')
    expect(w.find('[data-testid="rg-facts"] h4').text()).toMatch(/not confirmed/)
    expect(v.find('.rgc-why').text()).toContain('the genesis signature on the licence does not verify')
  })

  it('a licence that could not be checked: genuine but not "in force", and the verdict says which part could not be checked', async () => {
    const w = await open({ licence: CHAIN(null, 'https://api.genesis-test.theprotocol.cloud could not be reached') })
    await check(w, V.certificate)
    const v = w.find('[data-testid="rg-verdict"]')
    expect(v.attributes('data-verdict')).toBe('genuine_unchecked')
    expect(v.find('h3').text()).toMatch(/licence/)
    expect(v.find('h3').text()).not.toMatch(/withdrawn/)
    expect(w.find('[data-testid="rg-check-licence"]').attributes('data-ok')).toBe('null')
    expect(w.find('[data-testid="rg-check-licence"]').text()).toMatch(/not checked here/)
    expect(w.find('[data-testid="rg-check-licence"]').text()).toContain('could not be reached')
  })

  it('both the licence and the withdrawal list unchecked: the verdict names both', async () => {
    const w = await open({ licence: CHAIN(null, 'no genesis'), list: { state: 'unavailable', withdrawn: [] } as WithdrawalList })
    await check(w, V.certificate)
    const t = w.find('[data-testid="rg-verdict"] h3').text()
    expect(t).toMatch(/licence/)
    expect(t).toMatch(/withdrawal list|withdrawn/)
  })

  it('no licence result handed in is "not checked", never a pass', async () => {
    const w = await open({ licence: null })
    await check(w, V.certificate)
    expect(w.find('[data-testid="rg-verdict"]').attributes('data-verdict')).toBe('genuine_unchecked')
  })
})
