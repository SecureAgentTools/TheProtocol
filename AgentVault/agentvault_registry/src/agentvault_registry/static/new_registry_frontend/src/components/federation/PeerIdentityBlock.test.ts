import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/** V0691 91-PA: connect two networks again from the partner's drawer. */
const h = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), user: null as any }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: h.get, post: h.post } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ user: h.user }) }))

import PeerIdentityBlock from './PeerIdentityBlock.vue'
import PeerDetailDrawer from './PeerDetailDrawer.vue'

const OURS = '7C1A 09F4 B23D 5E81 0A6C 44D9 F1B0 72E5 3C98 AD17 6B02 E9F3 51AA 0CD8 84E6 2F79'
const HELD = '4B80 DA69 87BF 3D43 C12E 90A7 5F14 06BB E83C 27D1 9A50 4E62 B709 15CF 3A8D 6241'
const NEW = '9278 26E0 6E03 DC59 1F7A B384 0D2C 55E9 AA61 7C40 28D5 F319 63BE 9057 E1C2 4B0A'
const DAY = 86400
const BROKEN = { trust_domain: 'asia.example', expires_in_seconds: -6 * DAY, age_seconds: 14 * DAY, refresh_critical: true, refresh_overdue: false, error: null }
const YOUNG = { trust_domain: 'asia.example', expires_in_seconds: 6 * DAY, age_seconds: 3 * 3600, refresh_critical: false, refresh_overdue: false, error: null }
const row = (more: any = {}) => ({ id: 9, name: 'ASIA', peer_type: 'frame', status: 'ACTIVE', trust_domain: 'asia.example', base_url: 'https://asia.example', bundle_freshness: BROKEN, ...more })
const looked = (more: any = {}) => ({ data: { peer_id: 9, trust_domain: 'asia.example', held: { code: HELD, ends_at: '2027-01-04T00:00:00+00:00' }, partner: { code: NEW, ends_at: '2027-01-12T00:00:00+00:00', read_at: '2027-01-10T15:04:00+00:00' }, ours: { code: OURS }, same: false, never_seen: false, note: null, ...more } })
const refused = (status: number, reason: string, detail: string, ours = OURS) => Object.assign(new Error(detail), { response: { status, data: { detail, reason, our_code: ours } } })

const block = (peer: any = row(), peersById?: Map<number, any>) => mount(PeerIdentityBlock, { props: { peer, peersById }, global: { stubs: { Icon: true } } })
const at = (w: any, id: string) => w.find(`[data-testid="${id}"]`)
const codeIn = (w: any, id: string) => at(w, id).findAll('span').map((s: any) => s.text()).join(' ')

beforeEach(() => { h.get.mockReset(); h.post.mockReset(); h.user = { id: 1, admin_federation: true } })

describe('before anything is checked', () => {
  it('a broken copy says so and offers to connect again', () => {
    const w = block()
    expect(at(w, 'peer-identity-state').text()).toContain('Broken since')
    expect(at(w, 'peer-identity-state').classes()).toContain('pib-state--bad')
    expect(at(w, 'peer-identity-check').text()).toBe('Connect again')
    expect(h.post).not.toHaveBeenCalled()
  })
  it('a young copy is grey, states its end and offers a check', () => {
    const w = block(row({ bundle_freshness: YOUNG }))
    expect(at(w, 'peer-identity-state').text()).toContain('Our copy of their identity ends on')
    expect(at(w, 'peer-identity-state').text()).not.toContain('Healthy')
    expect(at(w, 'peer-identity-state').classes()).toContain('pib-state--plain')
    expect(at(w, 'peer-identity-check').text()).toBe('Check the connection')
  })
  it('a member sees how it stands and no button', () => {
    h.user = { id: 7, is_admin: false }
    const w = block()
    expect(at(w, 'peer-identity-state').exists()).toBe(true)
    expect(at(w, 'peer-identity-check').exists()).toBe(false)
  })
  it('only the network\'s own row has the block', () => {
    expect(block(row({ peer_type: 'cloud_operator' })).find('[data-testid="peer-identity"]').exists()).toBe(false)
    expect(block(row({ peer_type: 'partner' })).find('[data-testid="peer-identity"]').exists()).toBe(true)
    const own = row({ id: 4 })
    expect(block(row({ peer_type: 'direct_peer' }), new Map([[4, own]])).find('[data-testid="peer-identity"]').exists()).toBe(false)
    expect(block(row({ peer_type: 'direct_peer' }), new Map()).find('[data-testid="peer-identity"]').exists()).toBe(true)
  })
})

describe('after the check', () => {
  async function checked(answer = looked(), peer = row()) {
    h.post.mockResolvedValueOnce(answer)
    const w = block(peer)
    await at(w, 'peer-identity-check').trigger('click')
    await flushPromises()
    return w
  }

  it('gives our code, says when theirs ends, and never shows the code their address answers', async () => {
    const w = await checked()
    expect(h.post.mock.calls[0][0]).toBe('/federation/peers/9/identity/look')
    expect(codeIn(w, 'peer-identity-ours')).toBe(OURS)
    expect(at(w, 'peer-identity-answers').text()).toContain('January 12')
    expect(at(w, 'peer-identity-never-seen').exists()).toBe(false)
    expect(at(w, 'peer-identity-held-code').exists()).toBe(false)
    await at(w, 'peer-identity-held').trigger('click')
    expect(codeIn(w, 'peer-identity-held-code')).toBe(HELD)
    for (const group of NEW.split(' ')) expect(w.text()).not.toContain(group)
  })
  it('warns of an identity never seen', async () => {
    const w = await checked(looked({ never_seen: true }))
    expect(at(w, 'peer-identity-never-seen').text()).toContain('never seen')
  })
  it('wakes the button for a whole code only, and names the first group of a wrong one', async () => {
    const w = await checked()
    const button = () => at(w, 'peer-identity-use').element as HTMLButtonElement
    expect(button().disabled).toBe(true)
    await at(w, 'peer-identity-field').setValue(NEW.slice(0, -1))
    expect(button().disabled).toBe(true)
    await at(w, 'peer-identity-field').setValue(NEW.replace('1F7A', '1F7B').toLowerCase())
    expect(button().disabled).toBe(false)
    h.post.mockRejectedValueOnce(refused(409, 'mismatch', 'not the code'))
    await at(w, 'peer-identity-enter').trigger('submit')
    await flushPromises()
    expect(at(w, 'peer-identity-mismatch').text()).toContain('Group 5 is the first that differs.')
    for (const group of NEW.split(' ').filter((g) => g !== '1F7A')) expect(at(w, 'peer-identity-mismatch').text()).not.toContain(group)
    expect(w.emitted('changed')).toBeUndefined()
  })
  it('keeps the typed code when nothing was decided', async () => {
    const w = await checked()
    await at(w, 'peer-identity-field').setValue(NEW)
    h.post.mockRejectedValueOnce(Object.assign(new Error('429'), { response: { status: 429, data: {} } }))
    await at(w, 'peer-identity-enter').trigger('submit')
    await flushPromises()
    expect(at(w, 'peer-identity-unsent').text()).toContain('Too many checks')
    expect((at(w, 'peer-identity-field').element as HTMLTextAreaElement).value).toBe(NEW)
    expect((at(w, 'peer-identity-use').element as HTMLButtonElement).disabled).toBe(false)
  })
  it('puts the identity in place and shows what is held now and our code again', async () => {
    const w = await checked()
    await at(w, 'peer-identity-field').setValue(NEW)
    h.post.mockResolvedValueOnce({ data: { peer_id: 9, trust_domain: 'asia.example', held: { code: NEW, ends_at: '2027-01-12T00:00:00+00:00' }, as_compared: true, renewal_set_up: true, ours: { code: OURS } } })
    await at(w, 'peer-identity-enter').trigger('submit')
    await flushPromises()
    expect(h.post.mock.calls[1]).toEqual(['/federation/peers/9/identity/use', { check_code: NEW.replace(/ /g, '') }, expect.anything()])
    expect(at(w, 'peer-identity-state').text()).toContain('The identity of ASIA is in place.')
    expect(codeIn(w, 'peer-identity-now')).toBe(NEW)
    expect(codeIn(w, 'peer-identity-ours')).toBe(OURS)
    expect(w.emitted('changed')).toHaveLength(1)
  })
  it('says healthy only when the check measured it, and still gives our code', async () => {
    h.post.mockRejectedValueOnce(refused(409, 'healthy', 'This connection renews itself.'))
    const w = block(row({ bundle_freshness: YOUNG }))
    await at(w, 'peer-identity-check').trigger('click')
    await flushPromises()
    expect(at(w, 'peer-identity-state').text()).toContain('Healthy. Renews itself.')
    expect(at(w, 'peer-identity-state').classes()).toContain('pib-state--ok')
    expect(at(w, 'peer-identity-check').exists()).toBe(false)
    await at(w, 'peer-identity-our-fold').trigger('click')
    expect(codeIn(w, 'peer-identity-ours')).toBe(OURS)
  })
  it('shows the registry\'s own sentence, whatever the status', async () => {
    h.post.mockRejectedValueOnce(refused(503, '', 'This registry cannot read its own identity right now.', ''))
    const w = block()
    await at(w, 'peer-identity-check').trigger('click')
    await flushPromises()
    expect(at(w, 'peer-identity-state').text()).toContain('This registry cannot read its own identity right now.')
  })
  it('says an answer in its own words and offers the check again', async () => {
    h.post.mockRejectedValueOnce(refused(502, 'no_answer', 'no answer'))
    const w = block()
    await at(w, 'peer-identity-check').trigger('click')
    await flushPromises()
    expect(at(w, 'peer-identity-state').text()).toContain('did not answer with an identity')
    expect(at(w, 'peer-identity-check').exists()).toBe(true)
    expect(at(w, 'peer-identity-enter').exists()).toBe(false)
  })
})

describe('in the drawer', () => {
  const opts = (peer: any) => ({ props: { open: true, peer, localName: 'eu' }, global: { stubs: { Icon: true, PeerOrb: true, teleport: true, Teleport: true } } })

  it('the block stands on the Trust tab, and the Lifecycle pill says the same words as the card', async () => {
    const w = mount(PeerDetailDrawer, opts(row({ has_drift: true, drift_flags: ['frame_bundle_refresh_critical'] })))
    ;(w.vm as any).activeTab = 'trust'
    await flushPromises()
    expect(at(w, 'peer-identity').exists()).toBe(true)
    ;(w.vm as any).activeTab = 'lifecycle'
    await flushPromises()
    expect(at(w, 'pdd-lc-identity').text()).toContain('Identity broken since')
    expect(at(w, 'pdd-lc-identity').text()).not.toContain('fresh')
    // the block says it, so the drift list does not say it a second time
    expect(w.text()).not.toContain('drift flag')
    await w.setProps({ peer: row({ has_drift: true, drift_flags: ['frame_bundle_refresh_critical', 'peer_url_misconfigured'] }) })
    expect(w.text()).toContain('1 drift flag(s) detected')
  })
})
