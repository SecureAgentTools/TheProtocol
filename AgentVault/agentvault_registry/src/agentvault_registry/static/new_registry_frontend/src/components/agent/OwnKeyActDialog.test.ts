/**
 * V0688 87-KS: what an agent's owner confirms before the client secret goes off or the agent's own key is released. The dialog says
 * what will happen and takes the account's password; an account with a second factor is asked for it in the step-up dialog, and the act
 * is sent again with the proof. Every refusal is said in the dialog, and the password is kept no longer than the act is under way.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ post: vi.fn() }))
vi.mock('@/services/api/client', () => ({ apiClient: { post: h.post } }))
vi.mock('@/composables/useCockpitBus', () => ({ useCockpitBus: () => {} }))
vi.mock('@/services/api/liability', () => ({ liabilityApi: { pendingChallenges: vi.fn().mockResolvedValue({ challenges: [] }) } }))

import OwnKeyActDialog from './OwnKeyActDialog.vue'
import StepUpConfirm from '@/components/membership/StepUpConfirm.vue'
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
const NOW = { agent_did: DID, own_key: null, client_secret_off_at: null }
const OTHERS = { de, es, fr, ja, ko, pt, ru, zh }
const words = (bundle: any): Record<string, string> => bundle.agentDetails.ownKeyAct
/** a refusal in the form the registry's error handler gives it (errors.py), and one of the owner's own routes (services/owner_freeze) */
const refused = (status: number, detail: string, type = 'http_error') => Object.assign(new Error(String(status)), {
  response: { status, data: { error: { detail, type }, type: `https://docs.theprotocol.cloud/errors/${type}`, title: 'x', status, detail, instance: '/' } } })
const stepUp = (challenge_id: string, reason = 'second factor required') => Object.assign(new Error('401'), {
  response: { status: 401, data: { error: 'step_up_required', message: 'Confirm this on your phone, or send a current authenticator code.', step_up: {
    reason, challenge_id, challenge_hash: 'h', facts: { action: 'Release the agent\'s own key', agent_did: DID, consequence: 'It signs the agent in no more.' },
    expires_at: new Date(Date.now() + 120_000).toISOString(), ttl_seconds: 120, methods: ['device', 'totp'], how: null } } } })

const has = (w: any, id = '') => w.find(`[data-testid="own-key-act${id}"]`)
async function open(props: Record<string, unknown> = {}) {
  const w = mount(OwnKeyActDialog, { props: { act: 'secret-off', did: DID, name: 'Lattice Works', ...props } as any, attachTo: document.body,
    global: { stubs: { teleport: true } } })
  await flushPromises()
  return w
}
async function confirm(w: any, password = 'my-password') {
  await has(w, '-password').setValue(password)
  await has(w).find('form').trigger('submit')
  await flushPromises()
}
const sent = () => h.post.mock.calls.map(([url, body]: any[]) => [url.split('/').slice(-2).join('/'), body])

enableAutoUnmount(afterEach)
beforeEach(() => { h.post.mockReset() })
afterEach(async () => { await setLocale('en') })

describe('the dialog before an act on how an agent signs in', () => {
  it('is not there while nothing is being decided', async () => {
    expect(has(await open({ act: null })).exists()).toBe(false)
  })

  it('says whose sign-in it is and what will happen, and holds the focus at the password', async () => {
    const said: [Record<string, unknown>, string[]][] = [
      [{ act: 'secret-off' }, ['Switch the client secret off', 'signs in with its own key alone', 'the sessions it has open end', 'If the key is lost']],
      [{ act: 'release' }, ['Release the key', 'gets no more certificates', 'an hour at most', 'The agent\'s client secret goes on working.']],
      [{ act: 'release', secretOff: true }, ['Its client secret is switched off, so the agent cannot sign in until you reset its credentials.']],
    ]
    for (const [props, sentences] of said) {
      const w = await open(props)
      for (const s of ['Lattice Works', ...sentences]) expect(has(w).text()).toContain(s)
      expect(document.activeElement).toBe(has(w, '-password').element)
      w.unmount()
    }
    expect(has(await open({ name: undefined })).text()).toContain(DID)
  })

  it.each([['secret-off', 'client-secret/off'], ['release', 'own-key/release']])('%s goes to its own address, and what the registry answers goes up', async (act, address) => {
    h.post.mockResolvedValueOnce({ data: NOW })
    const w = await open({ act })
    await confirm(w)
    expect(h.post.mock.calls).toEqual([[`/agents/${encodeURIComponent(DID)}/${address}`, { password: 'my-password' },
      { _skipLogoutOn401: true, expectedStatuses: [400, 401, 403, 404, 409, 422, 429] }]])
    expect(w.emitted('done')).toEqual([[NOW]])
    expect((has(w, '-password').element as HTMLInputElement).value).toBe('')
  })

  it('asks for the password before it sends anything', async () => {
    const w = await open()
    await confirm(w, '')
    expect(has(w, '-error').text()).toBe('Enter your account password.')
    expect(h.post).not.toHaveBeenCalled()
  })

  it.each<[string, unknown, string | RegExp]>([
    ['a wrong password', refused(403, 'Invalid password. This takes your account\'s current password.'), 'That password is not right.'],
    ['a session that ended', refused(401, 'Could not validate credentials'), 'Your sign-in could not be confirmed. Sign in again, then retry; nothing changed.'],
    ['an agent of somebody else', { response: { status: 404, data: { code: 'not_found', detail: 'No such agent' } } }, 'This registry has no such agent of yours.'],
    ['too many attempts', refused(429, 'Rate limit exceeded'), 'Too many attempts for now. Try again later; nothing changed.'],
    ['a key that was not used yet', refused(409, 'The agent has not signed in with its key 7d1a yet. The client secret stays on until it has done so once.', 'own_key_not_used_yet'),
      'The agent has not signed in with its key 7d1a yet. The client secret stays on until it has done so once.'],
    ['a refusal without a word', { response: { status: 409, data: '' } }, 'The registry refused this. Nothing changed.'],
    ['no answer at all', new Error('Network Error'), /^The registry did not answer, so it is not known whether this went through\./],
    ['a fault of the registry', refused(502, 'Bad Gateway'), /^The registry did not answer, so it is not known whether this went through\./],
  ])('%s is said here; the password is gone and the field has the focus', async (_, failure, says) => {
    h.post.mockRejectedValueOnce(failure)
    const w = await open()
    await confirm(w)
    expect(has(w, '-error').text()).toMatch(says instanceof RegExp ? says : new RegExp(`^${says.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}$`))
    expect((has(w, '-password').element as HTMLInputElement).value).toBe('')
    expect(document.activeElement).toBe(has(w, '-password').element)
    expect(w.emitted('done')).toBeUndefined()
  })

  it('asks for the second factor: a code that is not taken is said there, the next one goes through', async () => {
    h.post.mockRejectedValueOnce(stepUp('lch_1')).mockRejectedValueOnce(stepUp('lch_2', 'invalid code')).mockResolvedValueOnce({ data: NOW })
    const w = await open({ act: 'release' })
    await confirm(w)
    const step = () => w.findComponent(StepUpConfirm)
    expect(has(w).exists()).toBe(false)                        // one dialog at a time
    expect(step().find('[data-testid="stepup-confirm"]').attributes('aria-label')).toBe('Confirm this')
    expect(step().text()).toContain('Release the agent\'s own key')
    expect(step().text()).not.toMatch(/vote/i)
    expect(step().find('[data-testid="stepup-error"]').exists()).toBe(false)
    for (const code of ['111111', '222222']) {
      await step().find('[data-testid="stepup-code"]').setValue(code)
      await step().find('form').trigger('submit')
      await flushPromises()
      if (code === '111111') expect(step().find('[data-testid="stepup-error"]').text()).toContain('That code was not accepted.')
    }
    expect(sent()).toEqual([
      ['own-key/release', { password: 'my-password' }],
      ['own-key/release', { password: 'my-password', totp_code: '111111', challenge_id: 'lch_1' }],
      ['own-key/release', { password: 'my-password', totp_code: '222222', challenge_id: 'lch_2' }]])
    expect(step().exists()).toBe(false)
    expect(w.emitted('done')).toEqual([[NOW]])
  })

  it('or takes the approval from the phone; one that was not accepted is said', async () => {
    h.post.mockRejectedValueOnce(stepUp('lch_1')).mockRejectedValueOnce(stepUp('lch_2', 'challenge is denied')).mockResolvedValueOnce({ data: NOW })
    const w = await open()
    await confirm(w)
    for (const id of ['lch_1', 'lch_2']) {
      w.findComponent(StepUpConfirm).vm.$emit('approved', id)
      await flushPromises()
      if (id === 'lch_1') expect(w.findComponent(StepUpConfirm).find('[data-testid="stepup-error"]').text()).toContain('The approval was not accepted')
    }
    expect(sent().map(([, body]: any[]) => body)).toEqual([{ password: 'my-password' }, { password: 'my-password', challenge_id: 'lch_1' },
      { password: 'my-password', challenge_id: 'lch_2' }])
    expect(w.emitted('done')).toEqual([[NOW]])
  })

  it('a second factor that was not given ends the act, and says so', async () => {
    h.post.mockRejectedValueOnce(stepUp('lch_1'))
    const w = await open()
    await confirm(w)
    await w.findComponent(StepUpConfirm).find('[data-testid="stepup-cancel"]').trigger('click')
    await flushPromises()
    expect(w.findComponent(StepUpConfirm).exists()).toBe(false)
    expect(has(w, '-error').text()).toBe('Not confirmed, so nothing changed.')
    expect((has(w, '-password').element as HTMLInputElement).value).toBe('')
    expect(sent()).toHaveLength(1)
    expect(w.emitted('close')).toBeUndefined()
  })

  it('closes by its buttons, by Escape and beside it, but not while the act is under way', async () => {
    const ways: ((w: any) => Promise<unknown>)[] = [
      (w) => has(w, '-cancel').trigger('click'), (w) => has(w, '-close').trigger('click'), (w) => w.find('.tp-overlay').trigger('click'),
      async () => { document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true })) }]
    for (const leave of ways) {
      const w = await open()
      await has(w, '-password').setValue('my-password')
      await leave(w)
      expect(w.emitted('close')).toHaveLength(1)
      expect((has(w, '-password').element as HTMLInputElement).value).toBe('')
      let end!: (v: unknown) => void
      h.post.mockReturnValueOnce(new Promise((r) => { end = r }))
      await confirm(w)
      expect(has(w, '-submit').text()).toBe('One moment…')
      await has(w).find('form').trigger('submit')              // pressed twice
      await leave(w)
      expect(w.emitted('close')).toHaveLength(1)
      end({ data: NOW })
      await flushPromises()
      expect(w.emitted('done')).toEqual([[NOW]])
      w.unmount()
    }
    expect(h.post).toHaveBeenCalledTimes(ways.length)
  })

  it('an answer for another agent than the page is on by now goes nowhere', async () => {
    let end!: (v: unknown) => void
    h.post.mockReturnValueOnce(new Promise((r) => { end = r }))
    const w = await open()
    await confirm(w)
    await w.setProps({ did: 'did:b', act: 'release' })
    end({ data: NOW })
    await flushPromises()
    expect(w.emitted('done')).toBeUndefined()
    expect(has(w, '-submit').attributes('disabled')).toBeUndefined()
    expect((has(w, '-password').element as HTMLInputElement).value).toBe('')
  })
})

describe('its words', () => {
  it.each(Object.keys(OTHERS) as (keyof typeof OTHERS)[])('speaks %s, every sentence of it', async (locale) => {
    const theirs = words(OTHERS[locale])
    expect(Object.keys(theirs)).toEqual(Object.keys(words(en)))
    for (const [key, english] of Object.entries(words(en))) {
      expect(theirs[key], key).not.toBe(english)
      expect(theirs[key]).not.toMatch(/\{\w+\}/)
    }
    await setLocale(locale)
    for (const [props, keys] of [[{}, ['offDoes', 'offThen']], [{ act: 'release' }, ['releaseDoes', 'releaseThen']],
                                 [{ act: 'release', secretOff: true }, ['releaseStuck']]] as const) {
      const w = await open(props)
      for (const key of keys) expect(has(w).text(), key).toContain(theirs[key])
      w.unmount()
    }
  })

  it('has its sentences in the English bundle, word for word', async () => {
    const source = (await import('./OwnKeyActDialog.vue?raw')).default as string
    const asked = [...source.matchAll(/'agentDetails\.ownKeyAct\.(\w+)',\s*'((?:[^'\\]|\\.)*)'/g)]
    expect(Object.fromEntries(asked.map(([, key, text]) => [key, text!.replace(/\\'/g, "'")]))).toEqual(words(en))
    const borrowed = [...source.matchAll(/'(agentDetails\.ownKey|quickOnboarding\.reset(?:\.err)?|common)\.(\w+)',\s*'((?:[^'\\]|\\.)*)'/g)]
    expect(borrowed.length).toBeGreaterThan(8)
    for (const [, at, key, text] of borrowed) {
      expect(at!.split('.').reduce((o: any, k) => o[k], en as any)[key!], `${at}.${key}`).toBe(text!.replace(/\\'/g, "'"))
    }
  })
})
