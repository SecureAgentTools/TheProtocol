import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import fs from 'node:fs'
import path from 'node:path'

/**
 * V0687 87-PP: the Pocket page's "Pair this phone" showed the pairing once, as a code, and nothing afterwards: a phone
 * paired, the person came back, found the form again and took the pairing for lost. The page now lists the account's
 * pairings (the keys that carry the scope 'pocket:device', read through the route the Developer page uses), lets one be
 * taken away after a question that says what ends, says what pairing is for, and asks what to do with an older pairing
 * of the same name.
 */
const h = vi.hoisted(() => ({ createApiKey: vi.fn(), listApiKeys: vi.fn(), deleteApiKey: vi.fn(), toCanvas: vi.fn(), listMine: vi.fn() }))
vi.mock('@/services/api/developer', () => ({ developerApi: { createApiKey: h.createApiKey, listApiKeys: h.listApiKeys, deleteApiKey: h.deleteApiKey } }))
vi.mock('@/services/api/devicePush', () => ({
  devicePushApi: { getConfig: vi.fn().mockResolvedValue({}), listMine: h.listMine },
  randomNtfyTopic: () => 'pf-topic',
}))
vi.mock('qrcode', () => ({ default: { toCanvas: h.toCanvas } }))
vi.mock('@/composables/useFrames', async () => {
  const { ref } = await import('vue')
  return { useFrames: () => ({ localCurrency: ref('ECU') }) }
})

import PocketFrame from './PocketFrame.vue'

const stubs = { Icon: true, ReadFailedNotice: true, ConfirmActionModal: true, teleport: true }

/** what GET /auth/api-keys answers: the pairing's name is the key's description */
function key(id: number, description: string, scopes: string[] | null, over: Record<string, unknown> = {}) {
  return { id, key_prefix: 'avreg_', description, is_active: true, created_at: '2026-12-01T10:00:00Z', last_used_at: null,
    scopes, expires_at: '2099-03-01T10:00:00Z', ...over }
}
const PHONE = ['mcp:tools', 'pocket:device']
const pixel = key(11, 'POCKET FRAME: Pixel 9', PHONE, { last_used_at: '2026-12-10T08:00:00Z' })
const tablet = key(12, 'POCKET FRAME: Old tablet', PHONE, { created_at: '2026-11-01T10:00:00Z' })

async function mountPage(keys: unknown[] | Error = []) {
  if (keys instanceof Error) h.listApiKeys.mockRejectedValue(keys); else h.listApiKeys.mockResolvedValue(keys)
  const w = mount(PocketFrame, { global: { stubs } })
  await flushPromises()
  return w
}
const rows = (w: VueWrapper) => w.findAll('[data-testid^="pf-paired-name-"]').map((n) => n.text().replace(/\s+/g, ' ').trim())
const revokeModal = (w: VueWrapper) => w.findAllComponents({ name: 'ConfirmActionModal' }).find((c) => c.props('title') === 'Take this pairing away?')!
async function typeName(w: VueWrapper, name: string) {
  await w.find('input[aria-label="Device label"]').setValue(name)
}
async function pressPair(w: VueWrapper) {
  await w.find('button.pf-btn-primary.pf-btn-wide').trigger('click')
  await flushPromises()
}

beforeEach(() => {
  setActivePinia(createPinia())
  h.createApiKey.mockReset().mockResolvedValue({ plain_api_key: 'avreg_new_key', api_key_info: { id: 99, expires_at: '2099-03-01T10:00:00Z' } })
  h.listApiKeys.mockReset().mockResolvedValue([]); h.deleteApiKey.mockReset().mockResolvedValue(undefined)
  h.toCanvas.mockReset().mockResolvedValue(undefined); h.listMine.mockReset().mockResolvedValue({ devices: [] })
})

describe('the list of paired phones', () => {
  it('lists the pairings with name, paired on, expires on and last used, the newest first', async () => {
    const w = await mountPage([tablet, pixel])
    expect(rows(w)).toEqual(['Pixel 9', 'Old tablet'])   // the key's prefix is the page's, not the phone's name
    const facts = w.find('[data-testid="pf-paired-facts-11"]').text()
    expect(facts).toContain('Paired')
    expect(facts).toContain('2026')
    expect(facts).toContain('expires')
    expect(facts).toContain('2099')
    expect(facts).toContain('last used')
    w.unmount()
  })

  it('says "not used yet" for a pairing its phone never used, and "does not expire" for one with no expiry', async () => {
    const w = await mountPage([key(13, 'POCKET FRAME: Spare', PHONE, { expires_at: null })])
    const facts = w.find('[data-testid="pf-paired-facts-13"]').text()
    expect(facts).toContain('not used yet')
    expect(facts).not.toContain('last used')
    expect(facts).toContain('does not expire')
    w.unmount()
  })

  it('names an expired pairing as expired (its key still sits in the account until it is taken away)', async () => {
    const w = await mountPage([key(14, 'POCKET FRAME: Old phone', PHONE, { expires_at: '2020-01-05T10:00:00Z' }), pixel])
    expect(w.find('[data-testid="pf-paired-expired-14"]').exists()).toBe(true)
    expect(w.find('[data-testid="pf-paired-facts-14"]').text()).toContain('expired')
    expect(w.find('[data-testid="pf-paired-facts-14"]').text()).not.toContain('expires')
    expect(w.find('[data-testid="pf-paired-expired-11"]').exists()).toBe(false)
    w.unmount()
  })

  it('shows no key of another kind: only a key with the scope pocket:device is a pairing', async () => {
    const w = await mountPage([
      key(21, 'MCP connector', ['mcp:tools']),
      key(22, 'CI key', ['*']),
      key(23, 'Old key with no scopes', null),
      key(24, 'POCKET FRAME: lookalike', ['mcp:tools']),   // named like a pairing, scoped like a connector
      key(25, 'A key made by hand', ['mcp:tools', 'pocket:device'], { created_at: '2026-11-15T10:00:00Z' }),
      pixel,
      key(26, 'POCKET FRAME: revoked one', PHONE, { is_active: false }),
    ])
    expect(rows(w)).toEqual(['Pixel 9', 'A key made by hand'])
    const text = w.text()
    for (const other of ['MCP connector', 'CI key', 'Old key with no scopes', 'lookalike', 'revoked one']) expect(text, other).not.toContain(other)
    w.unmount()
  })

  it('says there is no pairing, in words, for an empty list, and not that it could not be read', async () => {
    const w = await mountPage([])
    expect(w.find('[data-testid="pf-paired-empty"]').text()).toContain('No phone is paired')
    expect(w.find('[data-testid="pf-paired-failed"]').exists()).toBe(false)
    w.unmount()
  })

  it('says a list that could not be read could not be read, offers to try again, and lists the pairings when it works', async () => {
    const w = await mountPage(new Error('network'))
    expect(w.find('[data-testid="pf-paired-empty"]').exists()).toBe(false)
    const notice = w.findAllComponents({ name: 'ReadFailedNotice' }).find((c) => String(c.props('text')).includes('paired phones'))!
    expect(notice, 'the notice for the paired phones').toBeTruthy()
    expect(typeof notice.props('retry')).toBe('function')
    h.listApiKeys.mockResolvedValue([pixel])
    await (notice.props('retry') as () => Promise<void>)()
    await flushPromises()
    expect(rows(w)).toEqual(['Pixel 9'])
    expect(w.find('[data-testid="pf-paired-failed"]').exists()).toBe(false)
    w.unmount()
  })

  it('does not keep a pairing in view when the list could not be read after it was taken away', async () => {
    const w = await mountPage([pixel])
    expect(rows(w)).toEqual(['Pixel 9'])
    await w.find('[data-testid="pf-paired-remove-11"]').trigger('click')
    h.listApiKeys.mockRejectedValue(new Error('network'))
    revokeModal(w).vm.$emit('confirm')
    await flushPromises()
    expect(rows(w)).toEqual([])
    expect(w.find('[data-testid="pf-paired-failed"]').exists()).toBe(true)
    w.unmount()
  })

  it('keeps the push devices list out of the pairings: no pairing row carries the push list\'s row classes', async () => {
    // the console suite finds a push device by `.pf-devlist .pf-dev` and its title; a second row with that name there
    // would make its locator ambiguous (lifecycle 136)
    h.listMine.mockResolvedValue({ devices: [{ id: 5, platform: 'android', rail: 'ntfy', target: 'pf-a', label: 'Pixel 9', enabled: true }] })
    const w = await mountPage([pixel])
    const inPush = w.findAll('.pf-devlist .pf-dev .pf-dev-title').map((n) => n.text())
    expect(inPush.some((t) => t.includes('Pixel 9'))).toBe(true)
    expect(inPush.length).toBe(1)
    expect(w.find('[data-testid="pf-paired-11"]').classes()).not.toContain('pf-dev')
    w.unmount()
  })
})

describe('what the section says pairing is for', () => {
  it('names the POCKET FRAME app, says it is not in the app stores, and what messages and confirmations need instead', async () => {
    const w = await mountPage([])
    const t = w.find('[data-testid="pf-pair-what"]').text().replace(/\s+/g, ' ')
    expect(t).toContain('POCKET FRAME app')
    expect(t).toContain('not in the app stores yet')
    expect(t).toContain('Messages and confirmations on this phone do not need it')
    expect(t).toContain('Notifications on this device')
    expect(t).toContain('fingerprint')
    expect(t).toContain('Menu, Settings, biometric lock')
    w.unmount()
  })

  it('says the code is shown once and the pairing stays in the list', async () => {
    const w = await mountPage([])
    const t = w.text().replace(/\s+/g, ' ')
    expect(t).toContain('only once')
    expect(t).toContain('stays in the list below')
    w.unmount()
  })

  it('shows a pairing just made in the list at once (the list is read again after the pairing)', async () => {
    const w = await mountPage([])
    expect(rows(w)).toEqual([])
    h.listApiKeys.mockResolvedValue([key(99, 'POCKET FRAME: Fresh phone', PHONE)])
    await typeName(w, 'Fresh phone')
    await pressPair(w)
    expect(h.createApiKey).toHaveBeenCalledTimes(1)
    expect(rows(w)).toEqual(['Fresh phone'])
    w.unmount()
  })
})

describe('taking a pairing away', () => {
  it('asks first, and says what ends with it', async () => {
    const w = await mountPage([pixel])
    await w.find('[data-testid="pf-paired-remove-11"]').trigger('click')
    const m = revokeModal(w)
    expect(m.props('show')).toBe(true)
    expect(h.deleteApiKey).not.toHaveBeenCalled()
    const msg = String(m.props('message'))
    expect(msg).toContain('<strong>Pixel 9</strong>')
    expect(msg).toContain('POCKET FRAME app on that phone stops working')
    expect(msg).toContain('push devices it registered stop sending alerts')
    expect(msg).toContain('Pair the phone again')
    expect(msg).toContain('Messages and confirmations on that phone are not affected')
    w.unmount()
  })

  it('writes a name that holds markup as text in that question', async () => {
    const w = await mountPage([key(31, 'POCKET FRAME: <img src=x onerror=alert(1)>', PHONE)])
    await w.find('[data-testid="pf-paired-remove-31"]').trigger('click')
    const msg = String(revokeModal(w).props('message'))
    expect(msg).not.toContain('<img')
    expect(msg).toContain('&lt;img')
    w.unmount()
  })

  it('takes the pairing away on the answer, reads the list again, and says it is gone', async () => {
    const w = await mountPage([pixel, tablet])
    await w.find('[data-testid="pf-paired-remove-11"]').trigger('click')
    h.listApiKeys.mockResolvedValue([tablet])
    revokeModal(w).vm.$emit('confirm')
    await flushPromises()
    expect(h.deleteApiKey).toHaveBeenCalledWith('11')
    expect(h.deleteApiKey).toHaveBeenCalledTimes(1)
    expect(rows(w)).toEqual(['Old tablet'])
    expect(w.find('[data-testid="pf-paired-note"]').text()).toContain('The pairing of Pixel 9 was taken away')
    expect(revokeModal(w).props('show')).toBe(false)
    w.unmount()
  })

  it('takes nothing away when the question is closed', async () => {
    const w = await mountPage([pixel])
    await w.find('[data-testid="pf-paired-remove-11"]').trigger('click')
    revokeModal(w).vm.$emit('close')
    await flushPromises()
    expect(h.deleteApiKey).not.toHaveBeenCalled()
    expect(rows(w)).toEqual(['Pixel 9'])
    expect(revokeModal(w).props('show')).toBe(false)
    w.unmount()
  })

  it('says so when the registry refuses, and keeps the pairing in the list', async () => {
    const w = await mountPage([pixel])
    await w.find('[data-testid="pf-paired-remove-11"]').trigger('click')
    h.deleteApiKey.mockRejectedValue({ response: { status: 404, data: { detail: 'API key not found or not owned by you' } } })
    revokeModal(w).vm.$emit('confirm')
    await flushPromises()
    expect(w.find('.pf-err').text()).toContain('API key not found')
    expect(rows(w)).toEqual(['Pixel 9'])
    expect(w.find('[data-testid="pf-paired-note"]').exists()).toBe(false)
    w.unmount()
  })
})

describe('pairing under a name that is already paired', () => {
  it('asks whether the older pairing should go, before anything is made', async () => {
    const w = await mountPage([pixel])
    await typeName(w, ' pixel  9 ')   // the same phone's name: case, edge spaces and doubled spaces do not make it another
    await pressPair(w)
    const ask = w.find('[data-testid="pf-same-name"]')
    expect(ask.exists()).toBe(true)
    expect(ask.text()).toContain('is already paired')
    expect(ask.text()).toContain('Should the older pairing go?')
    expect(h.createApiKey).not.toHaveBeenCalled()
    expect(h.deleteApiKey).not.toHaveBeenCalled()
    w.unmount()
  })

  it('asks nothing for a name that is not in the list, and pairs at once', async () => {
    const w = await mountPage([pixel])
    await typeName(w, 'Another phone')
    await pressPair(w)
    expect(w.find('[data-testid="pf-same-name"]').exists()).toBe(false)
    expect(h.createApiKey).toHaveBeenCalledTimes(1)
    expect(h.deleteApiKey).not.toHaveBeenCalled()
    w.unmount()
  })

  it('does not take another kind of key for the same name: a connector called Pixel 9 asks nothing', async () => {
    const w = await mountPage([key(41, 'POCKET FRAME: Pixel 9', ['mcp:tools'])])
    await typeName(w, 'Pixel 9')
    await pressPair(w)
    expect(w.find('[data-testid="pf-same-name"]').exists()).toBe(false)
    expect(h.createApiKey).toHaveBeenCalledTimes(1)
    w.unmount()
  })

  it('"Pair again and remove the older one" pairs first, then takes the older pairing away', async () => {
    const w = await mountPage([pixel])
    await typeName(w, 'Pixel 9')
    await pressPair(w)
    h.listApiKeys.mockResolvedValue([key(99, 'POCKET FRAME: Pixel 9', PHONE)])
    await w.find('[data-testid="pf-same-replace"]').trigger('click')
    await flushPromises()
    expect(h.createApiKey).toHaveBeenCalledTimes(1)
    expect(h.deleteApiKey).toHaveBeenCalledTimes(1)
    expect(h.deleteApiKey).toHaveBeenCalledWith('11')
    expect(h.createApiKey.mock.invocationCallOrder[0]).toBeLessThan(h.deleteApiKey.mock.invocationCallOrder[0])
    expect(w.find('[data-testid="pf-paired-note"]').text()).toContain('The older pairing of Pixel 9 was taken away')
    expect(w.find('[data-testid="pf-same-name"]').exists()).toBe(false)
    w.unmount()
  })

  it('takes no older pairing away when the new pairing could not be made', async () => {
    const w = await mountPage([pixel])
    await typeName(w, 'Pixel 9')
    await pressPair(w)
    h.createApiKey.mockRejectedValue({ response: { data: { detail: 'Too many keys' } } })
    await w.find('[data-testid="pf-same-replace"]').trigger('click')
    await flushPromises()
    expect(h.deleteApiKey).not.toHaveBeenCalled()
    expect(w.find('.pf-err').text()).toContain('Too many keys')
    w.unmount()
  })

  it('says so when the older pairing could not be taken away after the new one was made', async () => {
    const w = await mountPage([pixel])
    await typeName(w, 'Pixel 9')
    await pressPair(w)
    h.deleteApiKey.mockRejectedValue({ response: { status: 500, data: { detail: 'try later' } } })
    await w.find('[data-testid="pf-same-replace"]').trigger('click')
    await flushPromises()
    expect(w.find('.pf-err').text()).toContain('The new pairing is made')
    expect(w.find('.pf-err').text()).toContain('still in the list')
    expect(w.find('[data-testid="pf-paired-note"]').exists()).toBe(false)
    w.unmount()
  })

  it('"Pair again and keep both" pairs and takes nothing away', async () => {
    const w = await mountPage([pixel])
    await typeName(w, 'Pixel 9')
    await pressPair(w)
    await w.find('[data-testid="pf-same-keep"]').trigger('click')
    await flushPromises()
    expect(h.createApiKey).toHaveBeenCalledTimes(1)
    expect(h.deleteApiKey).not.toHaveBeenCalled()
    w.unmount()
  })

  it('"Cancel" makes nothing and takes nothing away, and typing another name drops the question', async () => {
    const w = await mountPage([pixel])
    await typeName(w, 'Pixel 9')
    await pressPair(w)
    await w.find('[data-testid="pf-same-cancel"]').trigger('click')
    expect(w.find('[data-testid="pf-same-name"]').exists()).toBe(false)
    expect(h.createApiKey).not.toHaveBeenCalled()
    expect(h.deleteApiKey).not.toHaveBeenCalled()
    await pressPair(w)
    expect(w.find('[data-testid="pf-same-name"]').exists()).toBe(true)
    await typeName(w, 'Pixel 10')
    expect(w.find('[data-testid="pf-same-name"]').exists()).toBe(false)
    w.unmount()
  })

  it('says how many older pairings there are when the name was used more than once', async () => {
    const w = await mountPage([pixel, key(15, 'POCKET FRAME: Pixel 9', PHONE, { created_at: '2026-10-01T10:00:00Z' })])
    await typeName(w, 'Pixel 9')
    await pressPair(w)
    expect(w.find('[data-testid="pf-same-name"]').text()).toContain('2 times')
    expect(w.find('[data-testid="pf-same-replace"]').text()).toContain('older ones')
    await w.find('[data-testid="pf-same-replace"]').trigger('click')
    await flushPromises()
    expect(h.deleteApiKey.mock.calls.map((c) => c[0]).sort()).toEqual(['11', '15'])
    w.unmount()
  })
})

describe('on a phone 390 px wide', () => {
  // jsdom lays nothing out, so the rules are read from the view's own style; the console suite's lifecycle 136 reads the
  // page in a browser. A row may shrink to the screen, a long name wraps and the three answers go under one another.
  const sfc = fs.readFileSync(path.resolve(__dirname, 'PocketFrame.vue'), 'utf8')
  const style = sfc.slice(sfc.indexOf('<style scoped>'))
  const rule = (selector: string) => {
    const at = style.indexOf(`\n${selector} {`)
    expect(at, `${selector} has a rule`).toBeGreaterThan(-1)
    return style.slice(at, style.indexOf('}', at))
  }

  it('lets the row shrink to the screen and wraps a long name and the facts', () => {
    expect(rule('.pf-prow-body')).toContain('min-width: 0')
    expect(rule('.pf-prow-name')).toContain('overflow-wrap: anywhere')
    expect(rule('.pf-prow-name')).toContain('flex-wrap: wrap')
    expect(rule('.pf-prow-facts')).toContain('overflow-wrap: anywhere')
    expect(rule('.pf-prow')).not.toMatch(/(?:^|[\s;])(?:min-)?width:\s*\d+px/)
  })

  it('lets the same-name question wrap its text and put its three answers on lines of their own when they do not fit', () => {
    expect(rule('.pf-same p')).toContain('overflow-wrap: anywhere')
    expect(rule('.pf-same-btns')).toContain('flex-wrap: wrap')
    expect(rule('.pf-same-btns .pf-btn')).toMatch(/flex:\s*1 1 \d+(?:\.\d+)?rem/)
    expect(rule('.pf-same-btns .pf-btn')).not.toMatch(/(?:^|[\s;])width:\s*\d+px/)
  })

  it('keeps the remove control a full-size button, so a thumb can press it', () => {
    expect(rule('.pf-btn-icon')).toContain('padding: 0.6rem')
    expect(rule('.pf-btn-icon')).toContain('flex: 0 0 auto')
  })
})
