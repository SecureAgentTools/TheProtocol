import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises, type VueWrapper } from '@vue/test-utils'
// the route's own answers, made by tests/test_enforcement_pending_page_v0682.py through the real router (a queue of
// three, two per page): `page1`, `page2`, `past_end` (page 3, emptied), `empty` (no waiting action), and
// `filed_between_reads` (an empty page whose count, read a moment later, found one action)
import route from '@/services/api/__fixtures__/enforcementPending.route.json'

/**
 * V0682 82-SM: the Enforcement page lists the pending queue the route answers. GET /admin/enforcement/pending answers
 * `items`, `page`, `per_page` and the queue's `total`; the page read `pending` or `actions`, which the route never
 * answered, so it listed no held action and said "the queue is clear" while actions waited. It says clear now only when
 * the route answered no waiting action, shows the total and pages through a longer queue, and an answer it cannot read
 * is a failed read, never an empty queue.
 */
const adm = vi.hoisted(() => ({
  listPending: vi.fn(), getPolicy: vi.fn(), getPolicyDefaults: vi.fn(), getResolvedPolicy: vi.fn(), agentStatus: vi.fn(),
  approvePending: vi.fn(), rejectPending: vi.fn(),
}))
vi.mock('@/services/api/enforcementAdmin', () => ({ enforcementAdmin: adm }))
vi.mock('vue-router', () => ({ useRoute: () => ({ query: {} }) }))

import AdminEnforcement from './AdminEnforcement.vue'

const opts = { global: { stubs: { Icon: true, ConfirmActionModal: true } } }
const CLEAR = 'the queue is clear'

const rows = (w: VueWrapper) => w.findAll('.enf-pending-row').map((r) => r.find('.enf-pending-did').text())
// each control is found inside the queue's own section: the page has other sections with a button of the same label
const refresh = (w: VueWrapper) => w.get('[data-testid="enf-pending-refresh"]')
const pager = (w: VueWrapper, label: string) =>
  w.get('[data-testid="enf-pending-pager"]').findAll('button').find((b) => b.text() === label)!

async function open(...answers: unknown[]) {
  for (const a of answers) adm.listPending.mockResolvedValueOnce(a)
  const w = mount(AdminEnforcement, opts)
  await flushPromises()
  return w
}

describe("the pending queue lists what the route answers", () => {
  beforeEach(() => {
    for (const f of Object.values(adm)) f.mockReset()
    adm.getPolicy.mockResolvedValue({})
    adm.getPolicyDefaults.mockResolvedValue({})
    adm.getResolvedPolicy.mockRejectedValue(new Error('not in this test'))
  })

  it("lists the page's actions, the queue's total and its pages, and never calls the queue clear", async () => {
    const w = await open(route.page1)
    expect(adm.listPending).toHaveBeenCalledWith({ page: 1, per_page: 20 })
    expect(rows(w)).toEqual(route.page1.items.map((a) => a.agent_did))
    expect(w.find('[data-testid="enf-pending-total"]').text()).toContain('3 actions wait for a decision')
    expect(w.find('[data-testid="enf-pending-total"]').text()).toContain('page 1 of 2')
    expect(w.text()).not.toContain(CLEAR)
    w.unmount()
  })

  it('pages through to the rest of the queue', async () => {
    const w = await open(route.page1, route.page2)
    expect(pager(w, 'Newer').attributes('disabled')).toBeDefined()
    await pager(w, 'Older').trigger('click')
    await flushPromises()
    expect(adm.listPending).toHaveBeenLastCalledWith({ page: 2, per_page: 20 })
    expect(rows(w)).toEqual(route.page2.items.map((a) => a.agent_did))
    expect(w.find('[data-testid="enf-pending-total"]').text()).toContain('page 2 of 2')
    expect(pager(w, 'Older').attributes('disabled')).toBeDefined()
    w.unmount()
  })

  it('approves a listed action, by its id', async () => {
    const w = await open(route.page1, route.page1)
    adm.approvePending.mockResolvedValue({ status: 'executed' })
    const second = w.findAll('.enf-pending-row')[1]
    expect(second.find('.enf-pending-did').text()).toBe(route.page1.items[1].agent_did)
    await second.findAll('button').find((b) => b.text() === 'Approve…')!.trigger('click')
    await flushPromises()
    w.findComponent({ name: 'ConfirmActionModal' }).vm.$emit('confirm', '')
    await flushPromises()
    expect(adm.approvePending).toHaveBeenCalledTimes(1)
    expect(adm.approvePending).toHaveBeenCalledWith(route.page1.items[1].id)
    expect(adm.listPending).toHaveBeenCalledTimes(2)
    w.unmount()
  })

  it("a page a decision emptied shows the queue's last page, not an empty queue", async () => {
    const w = await open(route.past_end, route.page2)
    expect(adm.listPending).toHaveBeenLastCalledWith({ page: 2, per_page: 20 })
    expect(rows(w)).toEqual(route.page2.items.map((a) => a.agent_did))
    expect(w.text()).not.toContain(CLEAR)
    w.unmount()
  })

  it('an empty page of a queue that waits says the total, never clear', async () => {
    const w = await open(route.filed_between_reads)
    expect(w.text()).not.toContain(CLEAR)
    expect(w.find('[data-testid="enf-pending-total"]').text()).toContain('1 action waits for a decision')
    w.unmount()
  })

  it('says the queue is clear when the route answered no waiting action', async () => {
    const w = await open(route.empty)
    expect(w.find('[data-testid="enf-pending-clear"]').text()).toContain(CLEAR)
    expect(w.find('[data-testid="enf-pending-pager"]').exists()).toBe(false)
    expect(w.find('[data-testid="enf-pending-failed"]').exists()).toBe(false)
    w.unmount()
  })

  it.each([
    ['the old `pending` key', { pending: [] }],
    ['the old `actions` key', { actions: route.page1.items }],
    ['a bare list', route.page1.items],
    ['items without the total', { items: route.page1.items, page: 1, per_page: 2 }],
    ['items that are not a list', { ...route.empty, items: null }],
    ['an action without an id', { ...route.page2, items: [{ agent_did: 'did:theprotocol:x' }] }],
    ['nothing', null],
  ])('an answer it cannot read (%s) is a failed read, never an empty queue', async (_label, answer) => {
    const w = await open(answer)
    expect(w.text()).not.toContain(CLEAR)
    expect(w.find('[data-testid="enf-pending-failed"]').exists()).toBe(true)
    w.unmount()
  })

  it('a failed refresh after an answered clear queue no longer says clear', async () => {
    const w = await open(route.empty)
    expect(w.text()).toContain(CLEAR)
    adm.listPending.mockRejectedValueOnce(Object.assign(new Error('Request failed with status code 502'), { response: { status: 502 } }))
    await refresh(w).trigger('click')
    expect(adm.listPending).toHaveBeenCalledTimes(2)
    await flushPromises()
    expect(w.text()).not.toContain(CLEAR)
    expect(w.find('[data-testid="enf-pending-failed"]').exists()).toBe(true)
    w.unmount()
  })
})
