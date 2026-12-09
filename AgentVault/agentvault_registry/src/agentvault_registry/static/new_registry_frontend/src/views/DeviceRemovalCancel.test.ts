import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

/**
 * V0683 83-DW: the page a waiting device removal's notice mail links to (#/device-removal/cancel?token=...). It cancels
 * that removal with no session: the remover may have changed the password and set two-factor sign-in up again, so the
 * account's own device may be unable to sign in. Opening the page sends nothing (a mail service that opens links ahead
 * of the person cancels nothing); the person presses the button, and the token rides the request's body. The page says
 * what happened: cancelled (naming the devices), a link that cancels nothing now, or another refusal in its words.
 * The route is public, and the call's token never rides an address. Another mail's link opened in the same tab (the
 * router keeps the page, only the query changes) starts afresh, and an answer for the link the tab left is dropped.
 * BASE (4b8942a6a): no such page, route or call (this file cannot import the page).
 * BASE (369d84b2b): the page kept the first link's answer for the second link, and a late answer landed on it.
 * V0683 83-DX: the page takes the token out of the address bar as it reads it (the history, a shared screen or a
 * screenshot keeps no working link); the press still sends it, and the address's other parameters stay.
 * BASE (a089184e7): the token stayed in the address.
 * V0683 83-DY: a link a newer mail about the same removal replaced says the removal still waits and where its newest link
 * is (nothing to press); too many tries from one network say one plain sentence of their own and keep the button.
 * BASE (39efdda7c): the replaced link was "another refusal" with a button that could only fail again; too many tries
 * said the server's raw words.
 */
const h = vi.hoisted(() => ({ token: 'tok_abcdefghijklmnopqrstuvwxyz' as string | undefined, cancel: vi.fn(), post: vi.fn(),
  route: null as unknown as { path: string; query: Record<string, string> }, replace: null as unknown as ReturnType<typeof vi.fn> }))
vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  h.route = reactive({ path: '/device-removal/cancel', query: {} as Record<string, string> })
  // what the router does on replace: the address (and the route's query) becomes the one asked
  h.replace = vi.fn(async (to: { query?: Record<string, string> }) => { h.route.query = { ...(to.query || {}) } })
  return { useRoute: () => h.route, useRouter: () => ({ replace: h.replace }) }
})
vi.mock('@/services/api/liability', () => ({ liabilityApi: { cancelDeviceRemovalWithLink: h.cancel } }))

import DeviceRemovalCancel from './DeviceRemovalCancel.vue'

// one page at a time, as in the console: a page left mounted would take the next test's token out of the address first
enableAutoUnmount(afterEach)

const stubs = {
  AuthShell: { template: '<div><slot /></div>' },
  NeuralCard: { template: '<div><slot /></div>' },
  NeuralIcon: true,
  RouterLink: { props: ['to'], template: '<a :href="String(to)"><slot /></a>' },
}
function open() {
  h.route.query = h.token === undefined ? {} : { token: h.token }
  return mount(DeviceRemovalCancel, { global: { stubs } })
}
const refused = (status: number, detail: Record<string, unknown>) => Object.assign(
  new Error(`Request failed with status code ${status}`),
  { response: { status, data: { detail: JSON.stringify(detail), error: { detail: JSON.stringify(detail) } } } })
async function press(w: ReturnType<typeof open>) {
  await w.find('[data-testid="drc-confirm"]').trigger('click')
  await flushPromises()
}

describe("the notice mail's cancel link", () => {
  beforeEach(() => {
    h.token = 'tok_abcdefghijklmnopqrstuvwxyz'
    h.cancel.mockReset().mockResolvedValue({ ok: true, cancelled: true, devices: ['Phone A'] })
    h.replace.mockClear()
  })

  it('the token leaves the address as the page reads it, and the press still sends it', async () => {
    const w = open()
    await flushPromises()
    expect(h.replace).toHaveBeenCalledWith({ path: '/device-removal/cancel', query: {} })
    expect(h.route.query.token, 'no token left in the address').toBeUndefined()
    expect(w.find('[data-testid="drc-missing"]').exists(), 'the page kept the token it read').toBe(false)
    await press(w)
    expect(h.cancel).toHaveBeenCalledWith('tok_abcdefghijklmnopqrstuvwxyz')
  })

  it("the address's other parameters stay", async () => {
    h.token = undefined
    h.route.query = { token: 'tok_abcdefghijklmnopqrstuvwxyz', lang: 'de' }
    mount(DeviceRemovalCancel, { global: { stubs } })
    await flushPromises()
    expect(h.replace).toHaveBeenCalledWith({ path: '/device-removal/cancel', query: { lang: 'de' } })
  })

  it('control: an address without a token is left as it is', async () => {
    h.token = undefined
    open()
    await flushPromises()
    expect(h.replace).not.toHaveBeenCalled()
  })

  it('opening the page sends nothing; the press sends the token, and the page names what stays', async () => {
    const w = open()
    await flushPromises()
    expect(h.cancel, 'nothing is sent at open').not.toHaveBeenCalled()
    await press(w)
    expect(h.cancel).toHaveBeenCalledWith('tok_abcdefghijklmnopqrstuvwxyz')
    const done = w.find('[data-testid="drc-done"]').text()
    expect(done).toContain('The removal was cancelled')
    expect(done).toContain('Phone A')
    expect(w.find('[data-testid="drc-next"]').text()).toContain('set a new password')
    expect(w.find('[data-testid="drc-confirm"]').exists(), 'nothing left to press').toBe(false)
  })

  it('a link that cancels nothing now says so, and offers nothing to press', async () => {
    h.cancel.mockRejectedValue(refused(404, { error: 'removal_link_spent', message: 'x' }))
    const w = open()
    await press(w)
    expect(w.find('[data-testid="drc-spent"]').text()).toContain('This link cancels nothing now')
    expect(w.find('[data-testid="drc-confirm"]').exists()).toBe(false)
  })

  it('another refusal is said in its words, and the button stays for another try', async () => {
    h.cancel.mockRejectedValue(refused(503, { error: 'busy', message: 'The registry is busy. Try again in a minute.' }))
    const w = open()
    await press(w)
    const said = w.find('[data-testid="drc-failed"]').text()
    expect(said).toContain('The registry is busy. Try again in a minute.')
    expect(said).not.toContain('{')
    expect(w.find('[data-testid="drc-confirm"]').exists()).toBe(true)
  })

  it("another mail's link opened in the same tab starts afresh (the router keeps the page)", async () => {
    h.cancel.mockRejectedValueOnce(refused(404, { error: 'removal_link_spent', message: 'x' }))
    const w = open()
    await press(w)
    expect(w.find('[data-testid="drc-spent"]').exists()).toBe(true)
    h.route.query = { token: 'tok_zyxwvutsrqponmlkjihgfedcba' }
    await flushPromises()
    expect(w.find('[data-testid="drc-spent"]').exists(), "the first link's answer is not the second's").toBe(false)
    await press(w)
    expect(h.cancel).toHaveBeenLastCalledWith('tok_zyxwvutsrqponmlkjihgfedcba')
    expect(w.find('[data-testid="drc-done"]').text()).toContain('Phone A')
  })

  it('an answer for a link the tab has left is dropped', async () => {
    let answer!: (v: unknown) => void
    h.cancel.mockImplementationOnce(() => new Promise((r) => { answer = r }))
    const w = open()
    await w.find('[data-testid="drc-confirm"]').trigger('click')
    h.route.query = { token: 'tok_zyxwvutsrqponmlkjihgfedcba' }
    await flushPromises()
    answer({ ok: true, cancelled: true, devices: ['Phone A'] })
    await flushPromises()
    expect(w.find('[data-testid="drc-done"]').exists(), "the first link's answer does not land on the second").toBe(false)
    expect(w.find('[data-testid="drc-confirm"]').exists()).toBe(true)
  })

  it('a link without its token asks for the mail button again, and offers nothing to press', async () => {
    h.token = undefined
    const w = open()
    await flushPromises()
    expect(w.find('[data-testid="drc-missing"]').exists()).toBe(true)
    expect(w.find('[data-testid="drc-confirm"]').exists()).toBe(false)
  })

  it('a link a newer mail replaced says its removal still waits, and offers nothing to press', async () => {
    h.cancel.mockRejectedValue(refused(404, { error: 'removal_link_replaced', message: 'x' }))
    const w = open()
    await press(w)
    const said = w.find('[data-testid="drc-replaced"]').text()
    expect(said).toContain('A newer mail replaced this link')
    expect(said).toContain('the removal still waits')
    expect(w.find('[data-testid="drc-spent"]').exists()).toBe(false)
    expect(w.find('[data-testid="drc-confirm"]').exists(), 'this link can cancel nothing').toBe(false)
  })

  it('too many tries say one plain sentence of their own, and the button stays for a later try', async () => {
    h.cancel.mockRejectedValue(Object.assign(new Error('Request failed with status code 429'),
      { response: { status: 429, headers: { 'retry-after': '60' }, data: { error: 'Rate limit exceeded: 5 per 1 minute' } } }))
    const w = open()
    await press(w)
    const said = w.find('[data-testid="drc-limited"]').text()
    expect(said).toContain('Too many tries from this network')
    expect(said).not.toContain('Rate limit exceeded')
    expect(w.find('[data-testid="drc-failed"]').exists(), 'not a failure in the server\'s words').toBe(false)
    expect(w.find('[data-testid="drc-confirm"]').exists()).toBe(true)
  })

  it('the route is public and opens this page', () => {
    const router = readFileSync(resolve(__dirname, '../router/index.ts'), 'utf8')
    const block = router.match(/\{\s*path: '\/device-removal\/cancel',[\s\S]*?\n\s*\},/)
    expect(block, 'the route').not.toBeNull()
    expect(block![0]).toContain("import('@/views/DeviceRemovalCancel.vue')")
    expect(block![0]).toMatch(/requiresAuth:\s*false/)
  })
})
