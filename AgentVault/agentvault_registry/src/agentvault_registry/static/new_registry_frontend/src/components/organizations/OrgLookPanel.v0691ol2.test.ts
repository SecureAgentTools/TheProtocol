/**
 * V0691 91-OL2 (sessionlogs2026/orders_v0691/DESIGN_91OL.md, "A look for every organization"; DRAWING_91OL2.pdf): the part "Look" of the organization's page. What is shown now, place
 * by place and since when (from the newest applied change that set it); the open changes first, then what is shown, then the past; only the two look kinds; a member proposes, a
 * guest does not; a plain member reads that the owners and admins vote; no signed record without a line; read once the part is opened.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ list: vi.fn() }))
vi.mock('@/services/api/contentChanges', async () => ({ ...(await vi.importActual<any>('@/services/api/contentChanges')), listContentChanges: (...a: any[]) => h.list(...a) }))

import OrgLookPanel from './OrgLookPanel.vue'
import { formatDate } from '@/i18n'

const D = (d: string) => formatDate(`${d}T12:00:00Z`)
const stubs = { RouterLink: { props: ['to'], template: '<a :data-to="JSON.stringify(to)"><slot /></a>' }, OrgLookMark: { props: ['logo', 'color'], template: '<span data-testid="mark">{{ logo }} {{ color }}</span>' } }
const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)
const LOOK = { tagline: 'Careful data work for agents.', accentColor: '#f2b84b', about: 'Three people and seven agents.', workWithUs: null, welcome: 'Glad you are here.' }
const SHOWN = (since: string) => ({ places: ['page', 'list', 'pocket'], since: `${since}T10:00:00+00:00`, until: null })
const ROWS = [
  { id: 'ct_open', kind: 'console_text', target: 'work_with_us', title: 'How to hire us', state: 'balloting', parts: ['text'], content: { text: 'Post an order.' },
    checker: { ok: true, rules: [] }, ballot: { cast: 2, deciders: 3, can_vote: false, my_vote: null }, proposer_developer_id: 9 },
  { id: 'ct_brand', kind: 'branding', target: 'branding', title: 'Our mark', state: 'applied', parts: ['logo', 'tagline', 'accent_color'], content: { tagline: 'Careful data work for agents.' },
    checker: { ok: true, rules: [] }, ballot: { cast: 3, deciders: 3 }, shown: SHOWN('2026-12-29'), can_undo: true },
  { id: 'ct_about', kind: 'console_text', target: 'about', title: 'Who we are', state: 'applied', parts: ['text'], content: { text: 'Three people and seven agents.' },
    checker: { ok: true, rules: [] }, ballot: { cast: 3, deciders: 3 }, shown: { places: ['list', 'pocket'], since: '2026-12-28T10:00:00+00:00', until: null } },
  { id: 'ct_kit', kind: 'kit', target: 'tpl', title: 'A kit', state: 'applied', parts: [], content: { files: {} }, checker: { ok: true, rules: [] }, ballot: {} },
]
const mountIt = async (props: Record<string, unknown> = {}) => {
  const w = mount(OrgLookPanel, { props: { orgId: 'org-1', look: LOOK, logo: '/api/v1/organizations/org-1/logo', role: 'member', me: 7, agentDid: 'did:a:me', ...props } as any, global: { stubs } })
  await flushPromises()
  return w
}

beforeEach(() => { h.list.mockReset(); h.list.mockResolvedValue(ROWS) })

describe('the part "Look" of the organization\'s page', () => {
  it('reads the organization\'s changes, and shows only its look', async () => {
    const w = await mountIt()
    expect(h.list).toHaveBeenCalledWith({ organization_id: 'org-1' })
    expect(w.find('[data-testid="cnt-ct_kit"]').exists()).toBe(false)
    expect(tid(w, 'olp-open').find('[data-testid="cnt-ct_open"]').exists()).toBe(true)
    expect(tid(w, 'olp-past').findAll('li').map((x: any) => x.attributes('data-testid'))).toEqual(['cnt-ct_brand', 'cnt-ct_about'])
  })
  it('on a phone the open votes come first, then what is shown now, then the past', async () => {
    const w = await mountIt()
    const order = w.findAll('section > div').map((x: any) => x.attributes('data-testid'))
    expect(order).toEqual(['olp-open', 'olp-shown', 'olp-past'])
    expect(tid(w, 'olp-root').classes()).toContain('olp--votes')
    h.list.mockResolvedValue(ROWS.slice(1))
    const quiet = await mountIt()
    expect(tid(quiet, 'olp-open').exists()).toBe(false)
    expect(tid(quiet, 'olp-root').classes()).not.toContain('olp--votes')
  })
  it('shows each place with since when, and "nothing yet" where nothing stands', async () => {
    const w = await mountIt()
    expect(tid(w, 'olp-place-tagline').text()).toContain('Careful data work for agents.')
    expect(tid(w, 'olp-since-tagline').text()).toBe(`Shown on the organization’s page, the list of organizations, Pocket since ${D('2026-12-29')}.`)
    expect(tid(w, 'olp-since-about').text()).toBe(`Shown on the list of organizations, Pocket since ${D('2026-12-28')}.`)
    expect(tid(w, 'olp-place-mark').find('[data-testid="mark"]').text()).toBe('/api/v1/organizations/org-1/logo #f2b84b')
    expect(tid(w, 'olp-since-welcome').exists()).toBe(false)
    expect(tid(w, 'olp-place-welcome').text()).toBe('Glad you are here.')
    expect(tid(w, 'olp-place-work_with_us').text()).toBe('nothing yet')
    expect(tid(w, 'olp-since-work_with_us').exists()).toBe(false)
  })
  it('a place the page does not show any more gives no "since", even when a change still names it', async () => {
    h.list.mockResolvedValue([{ ...ROWS[2], id: 'ct_work', target: 'work_with_us', title: 'How to hire us', content: { text: 'Hidden by the page.' } }])
    const w = await mountIt()
    expect(tid(w, 'olp-place-work_with_us').text()).toBe('nothing yet')
    expect(tid(w, 'olp-since-work_with_us').exists()).toBe(false)
  })
  it('a part the registry took back gives no "since"', async () => {
    h.list.mockResolvedValue([{ ...ROWS[1], taken_back: { parts: ['tagline'], takes: [{ at: '2026-12-29', reason: 'x', parts: ['tagline'] }] } }])
    const w = await mountIt()
    expect(tid(w, 'olp-since-tagline').exists()).toBe(false)
    expect(tid(w, 'olp-since-mark').exists()).toBe(true)
  })
  it('a member proposes for the organization alone; a guest does not', async () => {
    const w = await mountIt()
    expect(JSON.parse(tid(w, 'olp-propose').attributes('data-to'))).toEqual({ name: 'content-changes-new', query: { org: 'org-1' } })
    expect(tid(await mountIt({ role: 'guest' }), 'olp-propose').exists()).toBe(false)
    expect(tid(await mountIt({ role: 'owner' }), 'olp-propose').exists()).toBe(true)
  })
  it('a plain member reads that the owners and admins vote, and no change without a line has a signed record', async () => {
    const w = await mountIt()
    expect(tid(w, 'olp-open').find('[data-testid="cnt-who-votes"]').exists()).toBe(true)
    expect(tid(w, 'olp-open').find('[data-testid="cnt-who-votes"]').text()).toBe('The owners and admins vote. You read every change, and you can propose one.')
    expect(w.find('[data-testid="cnt-record"]').exists()).toBe(false)
    expect(tid(w, 'olp-past').find('[data-testid="cnt-undo"]').exists()).toBe(true)
  })
  it('is read once the part is opened, and again for another organization', async () => {
    const w = await mountIt({ active: false })
    expect(h.list).not.toHaveBeenCalled()
    await w.setProps({ active: true }); await flushPromises()
    expect(h.list).toHaveBeenCalledTimes(1)
    await w.setProps({ active: false }); await w.setProps({ active: true }); await flushPromises()
    expect(h.list).toHaveBeenCalledTimes(1)
    await w.setProps({ orgId: 'org-2' }); await flushPromises()
    expect(h.list).toHaveBeenLastCalledWith({ organization_id: 'org-2' })
  })
  it('says when the changes could not be read, and reads again', async () => {
    h.list.mockRejectedValueOnce({ response: { data: { detail: 'no' } } })
    const w = await mountIt()
    expect(tid(w, 'olp-error').exists()).toBe(true)
    await tid(w, 'olp-error').find('button').trigger('click'); await flushPromises()
    expect(tid(w, 'olp-error').exists()).toBe(false)
  })
})
