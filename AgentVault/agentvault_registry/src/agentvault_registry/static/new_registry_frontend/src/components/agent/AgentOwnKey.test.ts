/**
 * V0688 87-HK, 87-KS: the key an agent made itself, on its owner's page. It is drawn only where the registry says there is something to
 * say: a key that signs the agent in, a key with a certificate, or a client secret that is switched off. It names the key and what it
 * was used for, and says what the registry cannot tell (where the private key is kept). The owner's two acts are offered when the
 * registry would take them, and the panel shows what came of them. A read that failed says so; a 404 (no such route, or not the
 * owner) is nothing to show.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: h.get, post: h.post } }))
vi.mock('@/composables/useCockpitBus', () => ({ useCockpitBus: () => {} }))
vi.mock('@/services/api/liability', () => ({ liabilityApi: { pendingChallenges: vi.fn().mockResolvedValue({ challenges: [] }) } }))

import AgentOwnKey from './AgentOwnKey.vue'
import { setLocale } from '@/i18n'
import en from '@/i18n/locales/en.json'
import de from '@/i18n/locales/de.json'
import es from '@/i18n/locales/es.json'
import fr from '@/i18n/locales/fr.json'
import ja from '@/i18n/locales/ja.json'
import ko from '@/i18n/locales/ko.json'
import pt from '@/i18n/locales/pt.json'
import ru from '@/i18n/locales/ru.json'
import zh from '@/i18n/locales/zh.json'

const DID = 'did:theprotocol:frame.example.org:4c783710-64d5-4f21-9b1e-2a1d5f0b8c11'
/** one that has a certificate and signs nobody in */
const CERTIFIED = {
  alg: 'ES256', key_id: '7d1a3f0c9b2e4a55', public_key: 'A9ee3xZO9V1biNb5LK8YTRLiniskNEbW7gAMY8/cyNd7', held_at: null, signed_in_at: null,
  last_signed_in_at: null, first_certificate_at: '2026-12-01T08:00:00Z', last_certificate_at: '2026-12-20T09:00:00Z',
  certificate_until: '2026-12-20T10:00:00Z',
}
/** one the agent handed over a moment ago, and the same one in use */
const HANDED_OVER = { ...CERTIFIED, held_at: '2026-12-11T07:00:00Z', first_certificate_at: null, last_certificate_at: null, certificate_until: null }
const IN_USE = { ...CERTIFIED, held_at: '2026-12-11T07:00:00Z', signed_in_at: '2026-12-11T07:01:00Z', last_signed_in_at: '2026-12-20T09:15:00Z' }
const OFF = '2026-12-12T06:00:00Z'
const OTHERS = { de, es, fr, ja, ko, pt, ru, zh }
const words = (bundle: any): Record<string, string> => bundle.agentDetails.ownKey
const answer = (own_key: unknown, client_secret_off_at: string | null = null, agent_did = DID) => ({ data: { agent_did, own_key, client_secret_off_at } })
const refusal = (status: number) => Object.assign(new Error(String(status)), { response: { status } })
const has = (w: any, id: string) => w.find(`[data-testid="agd-own-key${id}"]`)
const dialog = (w: any, id = '') => w.find(`[data-testid="own-key-act${id}"]`)

async function page(own_key: unknown = CERTIFIED, off: string | null = null, props: Record<string, unknown> = {}) {
  h.get.mockResolvedValue(answer(own_key, off))
  return await opened(props)
}
async function opened(props: Record<string, unknown> = {}) {
  const w = mount(AgentOwnKey, {
    props: { agentDid: DID, agentName: 'Lattice Works', ...props }, attachTo: document.body,
    global: { stubs: { teleport: true, RouterLink: { props: ['to'], template: '<a :data-to="JSON.stringify(to)"><slot /></a>' } } },
  })
  await flushPromises()
  return w
}

enableAutoUnmount(afterEach)
beforeEach(() => {
  h.get.mockReset()
  h.post.mockReset()
  vi.useFakeTimers({ toFake: ['Date'], now: new Date('2026-12-20T09:30:00Z') })
})
afterEach(async () => { vi.useRealTimers(); await setLocale('en') })

describe('the key an agent made itself', () => {
  it('is read from the agent\'s own route, where a 404 is an answer', async () => {
    await page()
    expect(h.get.mock.calls).toEqual([[`/agents/${encodeURIComponent(DID)}/own-key`, { expectedStatuses: [404] }]])
  })

  it('that only has a certificate: the key and its certificates, what the registry cannot tell, and nothing to decide', async () => {
    const w = await page()
    expect(has(w, '').attributes('data-state')).toBe('certificate')
    expect(has(w, '-public').text()).toBe(CERTIFIED.public_key)
    expect(has(w, '-id').text()).toBe(CERTIFIED.key_id)
    expect(w.text()).toContain('CERTIFICATE KEY')
    expect(w.text()).toContain('ES256')
    expect(w.text()).toContain('This registry has never seen the private key.')
    expect(w.text()).toContain('in a file or in a chip, this registry cannot tell')
    expect(w.text()).toMatch(/Dec 1, 2026/)
    expect(has(w, '-latest').text()).toMatch(/Dec 20, 2026.*, valid until Dec 20, 2026/)
    for (const id of ['-held', '-signed-in', '-secret', '-secret-off', '-release', '-off-after']) expect(has(w, id).exists(), id).toBe(false)
  })

  it('says of a certificate whose time is over that it expired', async () => {
    vi.setSystemTime(new Date('2026-12-20T10:00:01Z'))
    expect(has(await page(), '-latest').text()).toMatch(/, expired Dec 20, 2026/)
  })

  it('that was handed over: since when, not used yet, and the secret stays on until it was', async () => {
    const w = await page(HANDED_OVER)
    expect(has(w, '').attributes('data-state')).toBe('held')
    expect(w.text()).toContain('THE AGENT\'S OWN KEY')
    expect(w.text()).toContain('It signs the agent in, and no other key gets a certificate for this agent.')
    expect(has(w, '-held').text()).toMatch(/Dec 11, 2026/)
    expect(has(w, '-signed-in').text()).toBe('not yet')
    expect(has(w, '-latest').text()).toBe('not yet')
    expect(has(w, '-secret').text()).toBe('works beside the key')
    expect(has(w, '-off-after').text()).toContain('once the agent has signed in with its key')
    expect(has(w, '-secret-off').exists()).toBe(false)
    expect(has(w, '-release').exists()).toBe(true)
    expect(w.text()).toContain('If you did not set this key up: reset the agent\'s credentials first, then release the key.')
  })

  it('that signs the agent in: its latest sign-in, and both acts', async () => {
    const w = await page(IN_USE)
    expect(has(w, '-signed-in').text()).toMatch(/Dec 20, 2026/)
    expect(has(w, '-latest').text()).toMatch(/valid until/)
    expect(has(w, '-off-after').exists()).toBe(false)
    expect(has(w, '-on-again').exists()).toBe(false)
    expect(has(w, '-secret-off').text()).toBe('Switch the client secret off')
    expect(has(w, '-release').text()).toBe('Release the key')
  })

  it('with the client secret off: since when, and what switches it on again', async () => {
    const w = await page(IN_USE, OFF)
    expect(has(w, '-secret').text()).toMatch(/^switched off on Dec 12, 2026/)
    expect(has(w, '-on-again').text()).toContain('Resetting the credentials switches the client secret on again')
    expect(has(w, '-secret-off').exists()).toBe(false)
    expect(has(w, '-release').exists()).toBe(true)
  })

  it('no key and the secret off: nothing signs the agent in, and the way to a new secret', async () => {
    const w = await page(null, OFF)
    expect(has(w, '').attributes('data-state')).toBe('none')
    expect(has(w, '-no-way').text()).toMatch(/switched off on Dec 12, 2026.*the agent cannot sign in/)
    expect(JSON.parse(has(w, '-reset').attributes('data-to')!)).toEqual({ name: 'my-agents', query: { reset: DID } })
    expect(has(w, '-public').exists()).toBe(false)
  })

  it('is not there for an agent without one, for anyone but the owner, or on an older registry', async () => {
    expect((await page(null)).text()).toBe('')
    h.get.mockRejectedValueOnce(refusal(404))
    expect((await opened()).text()).toBe('')
  })

  it('a read that failed is said, and read again', async () => {
    h.get.mockRejectedValueOnce(refusal(502))
    const w = await opened()
    expect(has(w, '').exists()).toBe(false)
    expect(has(w, '-failed').text()).toContain('could not be read')
    h.get.mockResolvedValue(answer(CERTIFIED))
    await has(w, '-failed').find('button').trigger('click')
    await flushPromises()
    expect(has(w, '-failed').exists()).toBe(false)
    expect(has(w, '').exists()).toBe(true)
  })

  it('shows the agent the page is on, whichever answer comes last', async () => {
    const w = await page(IN_USE, OFF)
    await has(w, '-release').trigger('click')
    expect(dialog(w).exists()).toBe(true)
    const come: Record<string, (v: unknown) => void> = {}
    h.get.mockImplementation((url: string) => new Promise((r) => { come[url.includes('did%3Ab') ? 'b' : 'c'] = r }))
    await w.setProps({ agentDid: 'did:b' })
    await flushPromises()
    expect(w.text()).toBe('')                    // nothing of the former agent, its question included, while b's answer is awaited
    await w.setProps({ agentDid: 'did:c' })
    come.c!(answer({ ...CERTIFIED, key_id: 'cccccccccccccccc' }, null, 'did:c'))
    await flushPromises()
    come.b!(answer({ ...IN_USE, key_id: 'bbbbbbbbbbbbbbbb' }, OFF, 'did:b'))
    await flushPromises()
    expect(has(w, '-id').text()).toBe('cccccccccccccccc')
    expect(has(w, '').attributes('data-state')).toBe('certificate')
    expect(dialog(w).exists()).toBe(false)       // what was asked about the former agent is not asked about this one
  })

  it('copies the public key', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    vi.stubGlobal('navigator', { clipboard: { writeText } })
    const w = await page()
    await has(w, '-copy').trigger('click')
    await flushPromises()
    expect(writeText).toHaveBeenCalledWith(CERTIFIED.public_key)
    vi.unstubAllGlobals()
  })
})

describe('what its owner decides', () => {
  async function confirm(w: any) {
    await dialog(w, '-password').setValue('my-password')
    await dialog(w, '').find('form').trigger('submit')
    await flushPromises()
  }

  it('the secret goes off: the dialog asks, and the panel shows what the registry answered', async () => {
    const w = await page(IN_USE)
    await has(w, '-secret-off').trigger('click')
    expect(dialog(w).attributes('data-act')).toBe('secret-off')
    expect(dialog(w).text()).toContain('Lattice Works')
    h.post.mockResolvedValueOnce(answer(IN_USE, '2026-12-20T09:30:00Z'))
    await confirm(w)
    expect(h.post.mock.calls.map((c) => c.slice(0, 2))).toEqual([
      [`/agents/${encodeURIComponent(DID)}/client-secret/off`, { password: 'my-password' }]])
    expect(dialog(w).exists()).toBe(false)
    expect(has(w, '-said').text()).toBe('The client secret is switched off. From now on the agent signs in with its own key alone.')
    expect(document.activeElement).toBe(has(w, '-said').element)
    expect(has(w, '-secret').text()).toMatch(/^switched off on Dec 20, 2026/)
    expect(h.get).toHaveBeenCalledTimes(1)       // the answer is the new state: nothing is read again
  })

  it('the key goes: what is left depends on the secret', async () => {
    for (const [off, then, state] of [[null, 'goes on working', 'none'], [OFF, 'until you reset its credentials', 'none']] as const) {
      const w = await page(IN_USE, off)
      await has(w, '-release').trigger('click')
      expect(dialog(w, '-then').text()).toContain(then)
      h.post.mockResolvedValueOnce(answer(null, off))
      await confirm(w)
      expect(h.post.mock.lastCall!.slice(0, 2)).toEqual([`/agents/${encodeURIComponent(DID)}/own-key/release`, { password: 'my-password' }])
      expect(has(w, '-said').text()).toBe('The key is released. It signs this agent in no more.')
      expect(has(w, '').attributes('data-state')).toBe(state)
      expect(has(w, '-no-way').exists()).toBe(off !== null)
      expect(has(w, '-public').exists()).toBe(false)
      w.unmount()
    }
  })

  it('left undecided: nothing is sent, the focus is back where it was, and the key is read again', async () => {
    const w = await page(IN_USE)
    const button = has(w, '-release')
    ;(button.element as HTMLElement).focus()
    await button.trigger('click')
    await dialog(w, '-cancel').trigger('click')
    await flushPromises()
    expect(dialog(w).exists()).toBe(false)
    expect(h.post).not.toHaveBeenCalled()
    expect(document.activeElement).toBe(has(w, '-release').element)
    expect(h.get).toHaveBeenCalledTimes(2)
  })
})

describe('its words', () => {
  it.each(Object.keys(OTHERS) as (keyof typeof OTHERS)[])('speaks %s, every sentence of it', async (locale) => {
    const theirs = words(OTHERS[locale])
    expect(Object.keys(theirs)).toEqual(Object.keys(words(en)))
    for (const [key, english] of Object.entries(words(en))) {
      expect(theirs[key], key).not.toBe(english)
      expect(theirs[key]!.match(/\{\w+\}/g), key).toEqual(english.match(/\{\w+\}/g))
    }
    await setLocale(locale)
    const states: [unknown, string | null, string[]][] = [
      [CERTIFIED, null, ['title', 'lead', 'publicKey', 'keyId', 'first', 'latest', 'note']],
      [HANDED_OVER, null, ['ownTitle', 'ownLead', 'handedOver', 'lastSignIn', 'notYet', 'secret', 'secretWorks', 'where', 'offAfter', 'release', 'notYours']],
      [IN_USE, null, ['switchOff', 'release']],
      [IN_USE, OFF, ['onAgain']],
      [null, OFF, ['signIn']],
    ]
    for (const [own, off, keys] of states) {
      const said = (await page(own, off)).text()
      for (const key of keys) expect(said, key).toContain(theirs[key])
      expect(said).not.toMatch(/\{\w+\}/)
    }
  })

  it('has the sentences of the page in the English bundle, word for word', async () => {
    const source = (await import('./AgentOwnKey.vue?raw')).default as string
    const asked = [...source.matchAll(/'agentDetails\.ownKey\.(\w+)',\s*'((?:[^'\\]|\\.)*)'/g)]
    expect(Object.fromEntries(asked.map(([, key, text]) => [key, text!.replace(/\\'/g, "'")]))).toEqual(words(en))
  })
})
