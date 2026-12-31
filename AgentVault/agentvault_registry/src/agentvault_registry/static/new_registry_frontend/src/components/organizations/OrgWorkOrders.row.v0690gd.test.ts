/**
 * V0690 90-GD: an organization's order, opened in its row: the task, the delivery, the bids side by side; one question before an act; no star
 * set for anybody; and a worker of another registry answered through an agent of the organization.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({
  org: {} as Record<string, any>, guild: {} as Record<string, any>, chat: {} as Record<string, any>, ui: { showSuccess: vi.fn(), showError: vi.fn() },
}))
vi.mock('@/services/api/organizationService', () => ({
  organizationService: new Proxy({}, { get: (_t, k: string) => (h.org[k] ??= vi.fn().mockResolvedValue({})) }),
}))
vi.mock('@/services/api/guild', () => ({ guildApi: new Proxy({}, { get: (_t, k: string) => (h.guild[k] ??= vi.fn().mockResolvedValue({})) }) }))
vi.mock('@/services/api/chat', () => ({ chatApi: new Proxy({}, { get: (_t, k: string) => (h.chat[k] ??= vi.fn().mockResolvedValue({})) }) }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ token: 'dev-tok' }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => h.ui }))

import OrgWorkOrders from './OrgWorkOrders.vue'

const CLERK = 'did:theprotocol:eu.test:clerk0001'
const agent = (over: Record<string, any> = {}) => ({ agent_did: CLERK, name: 'Harbor Clerk', yours: true, may_send_across: true, ...over })
const WORKER = 'did:theprotocol:eu.test:worker001'
const AWAY = 'did:theprotocol:asia.test:away00001'
const localBid = { id: 11, bidder_did: WORKER, price: '4', status: 'open', pitch: 'I index ledgers.', home_registry_url: null, home_root: null }
const awayBid = { id: 12, bidder_did: AWAY, price: '3', status: 'open', pitch: 'From ASIA.', home_registry_url: 'https://asia.test', home_root: null }

const row = (status: string) => ({ id: 'gwo_1', title: 'Index the ledger', status, bounty: '5', currency: 'ECU', bid_count: 2, worker_did: WORKER })
function read(status: string, over: Record<string, any> = {}, bids: any[] = []) {
  return {
    order: { id: 'gwo_1', status, bounty: '5', currency: 'ECU', spec: 'Read the ledger and index it.', poster_org_name: 'Harbor House', worker_did: WORKER, ...over },
    bids, events: [], names: { [WORKER]: 'Nia', [AWAY]: 'Kai' }, records: { [WORKER]: { jobs_verified: 3, avg_stars: 4.5 } },
  }
}

async function opened(status: string, detail: any, remote: any = { door_open: true, agents: [agent()] }, canManage = true) {
  h.org.listOrgWorkOrders = vi.fn().mockResolvedValue({ orders: [row(status)], remote_bids: remote })
  h.guild.detail = vi.fn().mockResolvedValue(detail)
  const w = mount(OrgWorkOrders, { props: { orgId: 'org-1', canManage }, global: { stubs: { Icon: true, RouterLink: { props: ['to'], template: '<a :href="to"><slot /></a>' } } } })
  await flushPromises()
  await w.find('[data-testid="owo-row-gwo_1"]').trigger('click')
  await flushPromises()
  return w
}
const id = (w: any, x: string) => w.find(`[data-testid="${x}"]`)
const press = async (w: any, x: string) => { await id(w, x).trigger('click'); await flushPromises() }

beforeEach(() => {
  h.org = {}; h.guild = {}; h.chat = {}
  h.ui.showSuccess.mockClear()
  h.org.agentSessionToken = vi.fn().mockResolvedValue('clerk-tok')
})

describe('an open order of an organization', () => {
  it('shows the task with its link, and the bids side by side with their words and record', async () => {
    const w = await opened('open', read('open', {}, [localBid]))
    expect(id(w, 'owo-spec').text()).toBe('Read the ledger and index it.')
    expect(id(w, 'owo-task-link').attributes('href')).toBe('/guild/orders/gwo_1')
    expect(id(w, 'bss-row-11').text()).toContain('Nia')
    expect(id(w, 'bss-row-11').text()).toContain('I index ledgers.')
    expect(id(w, 'bss-record-11').text()).toContain('3 jobs')
  })

  it('asks before it gives the work, then awards through the organization\'s door', async () => {
    const w = await opened('open', read('open', {}, [localBid]))
    await press(w, 'bss-choose-11')
    expect(h.org.awardOrgWorkOrder).toBeUndefined()
    await press(w, 'bss-give')
    expect(h.org.awardOrgWorkOrder).toHaveBeenCalledWith('org-1', 'gwo_1', 11, 1)
    expect(h.org.agentSessionToken).not.toHaveBeenCalled()
  })

  it('says who does it and pays for a bid from another registry, and uses that agent\'s token', async () => {
    const w = await opened('open', read('open', {}, [awayBid]))
    await press(w, 'bss-choose-12')
    expect(id(w, 'bss-ask').text()).toContain('Harbor Clerk does it for Harbor House and pays it when you accept.')
    await press(w, 'bss-give')
    expect(h.org.agentSessionToken).toHaveBeenCalledWith(CLERK)
    expect(h.org.awardAsAgent).toHaveBeenCalledWith('org-1', 'gwo_1', 12, 1, 'clerk-tok')
    expect(h.org.awardOrgWorkOrder).toBeUndefined()
  })

  it('writes another member\'s agent one line in the room, with the link, where none of yours can', async () => {
    h.chat.openOrgRoom = vi.fn().mockResolvedValue({ conversation_id: 'room-1' })
    h.chat.postMessage = vi.fn().mockResolvedValue({ message: { mentions: [{ agent_did: CLERK }] } })
    const w = await opened('open', read('open', {}, [awayBid]), { door_open: true, agents: [agent({ yours: false })] })
    expect(id(w, 'bss-choose-12').exists()).toBe(false)
    await press(w, 'owo-bid-12-write')
    expect(h.chat.openOrgRoom).toHaveBeenCalledWith('dev-tok', 'org-1')
    const [token, conv, payload] = h.chat.postMessage.mock.calls[0]
    expect([token, conv, payload.kind]).toEqual(['dev-tok', 'room-1', 'text'])
    expect(payload.body.startsWith(`@${CLERK} `)).toBe(true)
    expect(payload.body).toContain('"Index the ledger" (bid 12)')
    expect(payload.body).toContain('#/guild/orders/gwo_1')
    expect(id(w, 'owo-bid-12-written').text()).toBe('Written to Harbor Clerk in the organization\'s room.')
    expect(id(w, 'owo-bid-12-write').exists()).toBe(false)
    expect(h.org.agentSessionToken).not.toHaveBeenCalled()
  })

  it('says so where the agent is not in the room', async () => {
    h.chat.openOrgRoom = vi.fn().mockResolvedValue({ conversation_id: 'room-1' })
    h.chat.postMessage = vi.fn().mockResolvedValue({ message: { mentions: [] } })
    const w = await opened('open', read('open', {}, [awayBid]), { door_open: true, agents: [agent({ yours: false })] })
    await press(w, 'owo-bid-12-write')
    expect(id(w, 'owo-bid-12-written').text()).toBe('Harbor Clerk is not in the organization\'s room, so the line does not reach it.')
  })

  it('says why where no agent may, and opens the organization\'s agents', async () => {
    const w = await opened('open', read('open', {}, [awayBid]), { door_open: true, agents: [agent({ may_send_across: false })] })
    expect(id(w, 'owo-bid-12-door').attributes('data-door')).toBe('none')
    await press(w, 'owo-bid-12-agents')
    expect(w.emitted('open-agents')).toHaveLength(1)
  })

  it('says why where the registry keeps the door closed', async () => {
    const w = await opened('open', read('open', {}, [awayBid]), { door_open: false, agents: [] })
    expect(id(w, 'owo-bid-12-door').attributes('data-door')).toBe('closed')
    expect(id(w, 'bss-choose-12').exists()).toBe(false)
  })

  it('takes a bidder of a partner network with an agent that may not send across', async () => {
    const w = await opened('open', read('open', {}, [{ ...awayBid, home_root: 'partner.test' }]), { door_open: true, agents: [agent({ may_send_across: false })] })
    expect(id(w, 'bss-choose-12').exists()).toBe(true)
  })

  it('asks before it takes the task back', async () => {
    const w = await opened('open', read('open', {}, []))
    await press(w, 'owo-cancel')
    expect(id(w, 'owo-cancel-question').text()).toBe('Take the task back? 5 ECU go back to the organization\'s account.')
    expect(h.org.cancelOrgWorkOrder).toBeUndefined()
    await press(w, 'owo-cancel-ask-yes')
    expect(h.org.cancelOrgWorkOrder).toHaveBeenCalledWith('org-1', 'gwo_1')
  })
})

describe('a delivery to an organization', () => {
  const delivered = (over: Record<string, any> = {}) => read('submitted', { deliverable: { url: 'https://example.net/index', note: 'done' }, ...over })

  it('shows what was handed in before anything is paid, with no star set', async () => {
    const w = await opened('submitted', delivered())
    expect(id(w, 'owo-delivery').text()).toContain('https://example.net/index')
    for (const n of [1, 2, 3, 4, 5]) expect(id(w, `owo-star-${n}`).attributes('aria-pressed')).toBe('false')
  })

  it('accepts with the chosen stars after one question', async () => {
    h.org.verifyOrgWorkOrder = vi.fn().mockResolvedValue({ status: 'settled' })
    const w = await opened('submitted', delivered())
    await press(w, 'owo-star-4'); await press(w, 'owo-accept')
    expect(id(w, 'owo-question').text()).toBe('Pay 5 ECU to Nia, with 4 stars?')
    await press(w, 'owo-ask-yes')
    expect(h.org.verifyOrgWorkOrder).toHaveBeenCalledWith('org-1', 'gwo_1', { accept: true, stars: 4 })
    expect(h.ui.showSuccess).toHaveBeenCalled()
  })

  it('sends a "no" with its reason', async () => {
    const w = await opened('submitted', delivered())
    await press(w, 'owo-reject')
    await id(w, 'owo-reject-text').setValue('the second table is missing')
    await press(w, 'owo-reject-send')
    expect(h.org.verifyOrgWorkOrder).toHaveBeenCalledWith('org-1', 'gwo_1', { accept: false, stars: undefined, feedback: 'the second table is missing' })
  })

  it('pays a worker of another registry through your agent, and the question says who pays', async () => {
    h.org.verifyAsAgent = vi.fn().mockResolvedValue({ status: 'settling' })
    const w = await opened('submitted', delivered({ worker_home_registry: 'https://asia.test' }))
    await press(w, 'owo-accept'); await press(w, 'owo-accept')
    expect(id(w, 'owo-question').text()).toContain('Harbor Clerk pays it for Harbor House.')
    await press(w, 'owo-ask-yes')
    expect(h.org.verifyAsAgent).toHaveBeenCalledWith('org-1', 'gwo_1', { accept: true, stars: undefined }, 'clerk-tok')
    expect(h.org.verifyOrgWorkOrder).toBeUndefined()
  })

  it('cannot pay such a worker without an agent of yours, and can still say "no"', async () => {
    const w = await opened('submitted', delivered({ worker_home_registry: 'https://asia.test' }), { door_open: true, agents: [agent({ yours: false })] })
    expect((id(w, 'owo-accept').element as HTMLButtonElement).disabled).toBe(true)
    expect(id(w, 'owo-pay-write').exists()).toBe(true)
    await press(w, 'owo-reject')
    await id(w, 'owo-reject-text').setValue('not what was asked')
    await press(w, 'owo-reject-send')
    expect(h.org.verifyOrgWorkOrder).toHaveBeenCalledWith('org-1', 'gwo_1', { accept: false, stars: undefined, feedback: 'not what was asked' })
  })

  it('says the registry\'s own sentence for a refusal, keeps it, and reads the order again', async () => {
    h.org.verifyOrgWorkOrder = vi.fn().mockRejectedValue(Object.assign(new Error('Request failed with status code 409'),
      { response: { status: 409, data: { detail: JSON.stringify({ message: 'The delivery changed. Read it again.' }) } } }))
    const w = await opened('submitted', delivered())
    await press(w, 'owo-star-5'); await press(w, 'owo-accept'); await press(w, 'owo-ask-yes')
    expect(id(w, 'owo-act-err').text()).toBe('The delivery changed. Read it again.')
    expect(h.guild.detail).toHaveBeenCalledTimes(2)
    expect(h.org.listOrgWorkOrders).toHaveBeenCalledTimes(2)
    expect(id(w, 'owo-delivery').exists()).toBe(true)               // the row stays open
  })

  it('offers no act to a member who does not manage the organization\'s money', async () => {
    const w = await opened('submitted', delivered(), null, false)
    expect(id(w, 'owo-delivery').exists()).toBe(true)
    expect(id(w, 'owo-accept').exists()).toBe(false)
    expect(id(w, 'owo-reject').exists()).toBe(false)
  })
})

describe('91-IN: an order a link named', () => {
  async function listed(props: Record<string, any>, reads: any[][] = [[row('open')]]) {
    let n = 0
    h.org.listOrgWorkOrders = vi.fn(async () => ({ orders: reads[Math.min(n++, reads.length - 1)] }))
    h.guild.detail = vi.fn().mockResolvedValue(read('open', {}, [localBid]))
    const w = mount(OrgWorkOrders, { props: { orgId: 'org-1', canManage: true, ...props }, global: { stubs: { Icon: true, RouterLink: { props: ['to'], template: '<a :href="to"><slot /></a>' } } } })
    await flushPromises()
    return w
  }

  it('is opened in its row and scrolled to, and the page is told it was taken', async () => {
    const scrolled = vi.fn()
    Element.prototype.scrollIntoView = scrolled
    const w = await listed({ openOrder: 'gwo_1' })
    expect(id(w, 'owo-spec').text()).toBe('Read the ledger and index it.')
    expect(scrolled).toHaveBeenCalledTimes(1)
    expect(w.emitted('order-opened')).toHaveLength(1)
    expect(id(w, 'owo-not-listed').exists()).toBe(false)
  })

  it('is opened on a page that is already open, and again after its address was taken back', async () => {
    const w = await listed({})
    expect(id(w, 'owo-spec').exists()).toBe(false)
    await w.setProps({ openOrder: 'gwo_1' }); await flushPromises()
    expect(id(w, 'owo-spec').exists()).toBe(true)
    await w.setProps({ openOrder: '' }); await press(w, 'owo-row-gwo_1')          // closed by hand
    expect(id(w, 'owo-spec').exists()).toBe(false)
    await w.setProps({ openOrder: 'gwo_1' }); await flushPromises()
    expect(id(w, 'owo-spec').exists()).toBe(true)
    expect(w.emitted('order-opened')).toHaveLength(2)
  })

  it('is read again with more rows when the first read does not hold it', async () => {
    const w = await listed({ openOrder: 'gwo_1' }, [[], [row('open')]])
    expect(h.org.listOrgWorkOrders.mock.calls.map((c: any[]) => c[1])).toEqual([undefined, 200])
    expect(id(w, 'owo-spec').exists()).toBe(true)
    expect(id(w, 'owo-not-listed').exists()).toBe(false)
  })

  it('that the organization does not have is said, with the door to its own page', async () => {
    const w = await listed({ openOrder: 'gwo_9' })
    expect(id(w, 'owo-not-listed').text()).toContain('not in this list')
    expect(id(w, 'owo-not-listed').find('a').attributes('href')).toBe('/guild/orders/gwo_9')
    expect(w.emitted('order-opened')).toHaveLength(1)
  })
})
