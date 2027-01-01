/**
 * 90-GW: "Post a task" as a page. One call carries the task, its test and an Idempotency-Key; a lost answer keeps the key for the same words;
 * an organization the person administers posts through its own door (V0662); a refusal is said on the page in words, with its door.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

const h = vi.hoisted(() => ({ route: null as any, auth: null as any, orgs: [] as any[], config: {} as Record<string, any>, post: null as any,
  push: vi.fn(), replace: vi.fn(), agree: vi.fn(), detail: null as any, test: null as any, skills: null as any, toast: vi.fn() }))

vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  h.route = reactive({ path: '/guild', fullPath: '/guild?view=post', query: { view: 'post' } as Record<string, string>, params: {} })
  return { useRoute: () => h.route, useRouter: () => ({ push: h.push, replace: h.replace }), RouterLink: { template: '<a :data-to="JSON.stringify(to)"><slot /></a>', props: ['to'] } }
})
vi.mock('@/stores/auth', () => ({ useAuthStore: () => h.auth }))
vi.mock('@/composables/useCurrency', async () => {
  const { computed } = await import('vue')
  return { useCurrency: () => ({ localCurrency: computed(() => 'ECU') }) }
})
vi.mock('@/composables/useRegistryConfig', async (original) => ({ ...(await original() as object), loadRegistryConfig: vi.fn(async () => h.config) }))
vi.mock('@/services/api/client', () => ({
  apiClient: { post: (...a: any[]) => h.post(...a), get: vi.fn(async () => ({ data: { work_types: [] } })) },
}))
vi.mock('@/services/api/teg', () => ({ tegApi: { getBalance: vi.fn(async () => ({ balance: '412.5' })) } }))
vi.mock('@/services/api/organizationService', () => ({
  organizationService: {
    listOrganizations: vi.fn(async () => h.orgs),
    listListedOrganizations: vi.fn(async () => ({ organizations: [] })),
    getOrgTreasuryAccount: vi.fn(async () => ({ balance: '900' })),
  },
}))
vi.mock('@/services/api/chat', () => ({ chatApi: { listConversations: vi.fn(async () => ({ conversations: [] })) } }))
vi.mock('@/services/api/guild', () => ({ guildApi: { detail: (...a: any[]) => h.detail(...a), skills: () => h.skills() } }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: h.toast }) }))
vi.mock('@/services/api/acceptance', () => ({ acceptanceApi: { agree: h.agree, read: vi.fn(async () => ({ served: true, read: h.test })) } }))

import PostTask from './PostTask.vue'
import { emptyPost } from '@/services/guild/postTask'

const ME = 'did:theprotocol:me'
const agent = () => ({ token: 'dev-tok', isAuthenticated: true, user: { id: 6 }, agentToken: 'agent-tok', activeAgent: { did: ME, name: 'Me' } })
const FIRMS = [
  { id: 'org-a', name: 'Lattice Works', my_role: 'admin', is_active: true },
  { id: 'org-o', name: 'Owned Firm', my_role: 'owner', is_active: true },
  { id: 'org-m', name: 'Member Only', my_role: 'member', is_active: true },
]
const refusal = (status: number, detail: any) => Object.assign(new Error(`Request failed with status code ${status}`), { response: { status, data: { detail } } })

async function page() {
  const w = mount(PostTask, { attachTo: document.body, global: { stubs: { Icon: true } } })
  await flushPromises()
  const get = (id: string) => w.get(`[data-testid="${id}"]`)
  const has = (id: string) => w.find(`[data-testid="${id}"]`).exists()
  const send = async () => { await w.get('form').trigger('submit'); await flushPromises() }
  return { w, get, has, send }
}

beforeEach(() => {
  window.localStorage.clear()
  h.auth = agent()
  h.orgs = []
  h.config = { guild_acceptance_mode: 'on', guild_acceptance_kinds: ['schema', 'hash_match'], guild_fee_bps: 250 }
  h.post = vi.fn(async () => ({ data: { order_id: 'gwo_new' } }))
  h.push.mockClear(); h.replace.mockClear(); h.agree.mockClear()
  h.route.query = { view: 'post' }
  h.detail = vi.fn(async () => ({ order: {} }))
  h.test = null
  h.skills = vi.fn(async () => [])
  h.toast.mockClear()
})

describe('the agreed test', () => {
  it('is offered where agreed tests are served, with the kinds open there only', async () => {
    const { w, get } = await page()
    expect(get('acceptance-kind').findAll('option').map((o) => o.attributes('value'))).toEqual(['', 'schema', 'hash_match'])
    expect(get('acceptance-kind').findAll('option')[0].text()).toBe('None: I look at the work myself')
    w.unmount()
  })

  it('is not offered where agreed tests are off', async () => {
    h.config = { guild_acceptance_mode: 'off', guild_acceptance_kinds: ['schema'] }   // the switch is read, not only the list
    const { w, has } = await page()
    expect(has('acceptance-fields')).toBe(false)
    w.unmount()
  })

  it('goes in the post itself, one call; a wrong schema holds the post back', async () => {
    const { w, get, has, send } = await page()
    await get('gp-title').setValue('Index the ledger')
    await get('gp-bounty').setValue('70')
    await get('acceptance-kind').setValue('schema')
    await get('acceptance-schema').setValue('not json')
    await send()
    expect(h.post).not.toHaveBeenCalled()
    expect(has('gp-err-test')).toBe(true)
    await get('acceptance-schema').setValue('{"type": "object"}')
    await send()
    expect(h.post).toHaveBeenCalledTimes(1)
    const [url, body, opts] = h.post.mock.calls[0]
    expect(url).toBe('/guild/orders')
    expect(body).toMatchObject({ title: 'Index the ledger', bounty: 70, test: { kind: 'schema', params: { schema: { type: 'object' } } } })
    expect(String(opts.headers['Idempotency-Key']).length).toBeGreaterThan(8)
    expect(h.agree).not.toHaveBeenCalled()
    expect(h.push).toHaveBeenCalledWith({ name: 'guild-order', params: { id: 'gwo_new' }, query: { posted: '1' } })
    w.unmount()
  })
})

describe('who posts', () => {
  it('the acting agent is the default and is said with what it has; no test named is no test sent', async () => {
    h.orgs = FIRMS
    const { w, get, send } = await page()
    expect(get('gp-as').text()).toContain('As Me, which has 412.5 ECU.')
    await get('gp-title').setValue('Mine')
    await get('gp-bounty').setValue('10')
    await send()
    const [url, body] = h.post.mock.calls[0]
    expect(url).toBe('/guild/orders')
    expect('test' in body).toBe(false)
    w.unmount()
  })

  it('an organization the person administers posts through its own door, with a key; one they are only a member of is not offered', async () => {
    h.orgs = FIRMS
    const { w, get, has, send } = await page()
    await get('gp-change').trigger('click')
    expect(has('gp-party-org-a') && has('gp-party-org-o') && has('gp-party-agent')).toBe(true)
    expect(has('gp-party-org-m')).toBe(false)
    await get('gp-party-org-a').trigger('click')
    await flushPromises()
    await get('gp-title').setValue('Index the ledger')
    await get('gp-bounty').setValue('10')
    await get('acceptance-kind').setValue('hash_match')
    await get('acceptance-digest').setValue('sha256:' + '2'.repeat(64))
    await send()
    const [url, body, opts] = h.post.mock.calls[0]
    expect(url).toBe('/organizations/org-a/work-orders')
    expect(body).toMatchObject({ title: 'Index the ledger', bounty: '10', test: { kind: 'hash_match', params: { delivery_digest: 'sha256:' + '2'.repeat(64) } } })
    expect(String(opts.headers['Idempotency-Key']).length).toBeGreaterThan(8)
    w.unmount()
  })

  it('an organization\'s post with no answer is pressed again under the same key, and the ledger\'s silence is said in the page\'s words', async () => {
    h.orgs = FIRMS
    h.post = vi.fn(async () => { throw new Error('Network Error') })
    const { w, get, has, send } = await page()
    await get('gp-change').trigger('click')
    await get('gp-party-org-a').trigger('click')
    await flushPromises()
    await get('gp-title').setValue('Index the ledger')
    await get('gp-bounty').setValue('10')
    await send()
    expect(get('gp-refused').text()).toContain('No answer came. Press again: this task is posted once, however often you press.')
    expect(has('gp-ask-again')).toBe(true)
    const first = h.post.mock.calls[0]
    h.post = vi.fn(async () => { throw Object.assign(new Error('503'), { response: { status: 503, data: { detail: 'The ledger could not be read, so nothing was posted. Send the same post again with the same Idempotency-Key.' } } }) })
    await send()
    expect(h.post.mock.calls[0][0]).toBe('/organizations/org-a/work-orders')
    expect(h.post.mock.calls[0][2].headers['Idempotency-Key']).toBe(first[2].headers['Idempotency-Key'])
    expect(get('gp-refused').text()).toContain('The ledger did not answer. Nothing was posted. Press again.')
    expect(get('gp-refused').text()).not.toContain('Idempotency-Key')
    w.unmount()
  })

  it('a person with no acting agent posts as an organization', async () => {
    h.auth = { token: 'dev-tok', isAuthenticated: true, user: { id: 6 }, agentToken: null, activeAgent: null }
    h.orgs = FIRMS
    const { w, get, has } = await page()
    expect(get('gp-as').text()).toContain('As Lattice Works')
    await get('gp-change').trigger('click')
    expect(has('gp-party-agent')).toBe(false)
    w.unmount()
  })
})

describe('what is asked and what is refused', () => {
  const filled = async () => {
    const p = await page()
    await p.get('gp-title').setValue('Index the ledger')
    await p.get('gp-bounty').setValue('500')
    return p
  }

  it('says what is missing under its field and sends nothing', async () => {
    const { w, get, send } = await page()
    await send()
    expect(get('gp-err-title').text()).toBe('Give the task a title.')
    expect(h.post).not.toHaveBeenCalled()
    w.unmount()
  })

  it('a lost answer: the same words go again under the same key, changed words under a new one and are said first', async () => {
    h.post = vi.fn(async () => { throw Object.assign(new Error('timeout of 30000ms exceeded'), { code: 'ECONNABORTED' }) })
    const { w, get, has, send } = await filled()
    await send()
    expect(get('gp-refused').text()).toContain('No answer came. Press again: this task is posted once, however often you press.')
    await send()
    expect(h.post.mock.calls[1][2].headers['Idempotency-Key']).toBe(h.post.mock.calls[0][2].headers['Idempotency-Key'])
    expect(h.post.mock.calls[1][1]).toEqual(h.post.mock.calls[0][1])
    await get('gp-title').setValue('Index it all')
    // said before the press: "press again, posted once" is no longer true of these words
    expect(get('gp-changed-after-loss').text()).toContain('Look at your orders before you post a changed task.')
    expect(has('gp-refused')).toBe(false)
    await get('gp-title').setValue('Index the ledger')
    expect(has('gp-changed-after-loss')).toBe(false)          // the same words again: the line about the same press is back
    expect(has('gp-refused')).toBe(true)
    await get('gp-title').setValue('Index it all')
    await send()
    expect(h.post.mock.calls[2][2].headers['Idempotency-Key']).not.toBe(h.post.mock.calls[0][2].headers['Idempotency-Key'])
    expect(has('gp-changed-after-loss')).toBe(false)          // the last press got no answer too: the refusal line speaks
    w.unmount()
  })

  it('the draft and the key of an unanswered post are still there after the page is opened again', async () => {
    h.post = vi.fn(async () => { throw new Error('Network Error') })
    const first = await filled()
    await first.send()
    const key = h.post.mock.calls[0][2].headers['Idempotency-Key']
    first.w.unmount()
    const again = await page()
    expect((again.get('gp-title').element as HTMLInputElement).value).toBe('Index the ledger')
    await again.send()
    expect(h.post.mock.calls[1][2].headers['Idempotency-Key']).toBe(key)
    again.w.unmount()
  })

  it.each([
    [402, 'Insufficient balance', 'Me has 412.5 ECU, so 500 cannot be set aside.', ''],
    [403, 'Agent spend policy violation: per_tx_cap_exceeded:max=50', 'Me may set aside 50 ECU at once, at most. Nothing was posted.', 'gp-door-limits'],
    [403, 'Agent spend policy violation: per_day_cap_exceeded:max=200,used_24h=170', 'Me may spend 200 ECU a day and has spent 170. Nothing was posted.', 'gp-door-limits'],
    [403, 'Agent spend policy violation: approval_pending:apr_1', 'A person says yes first.', 'gp-door-approval'],
    [403, 'Agent spend policy violation: approval_denied:apr_1', 'A person said no to this. Nothing was posted.', ''],
    [403, "Org spend ceiling exceeded: 500 > 100", 'Its organization lets its agents set aside 100 ECU at once, at most. Nothing was posted.', ''],
    [409, 'The meant-for agent is not known here', 'The meant-for agent is not known here', ''],
  ])('%i %s', async (status, detail, words, door) => {
    h.post = vi.fn(async () => { throw refusal(status, detail) })
    const { w, get, has, send } = await filled()
    await send()
    expect(get('gp-refused').text()).toContain(words)
    if (door) expect(has(door)).toBe(true)
    expect(h.push).not.toHaveBeenCalled()
    w.unmount()
  })

  it('a field the registry refuses is marked there', async () => {
    h.post = vi.fn(async () => { throw refusal(422, [{ loc: ['body', 'title'], msg: 'String should have at most 200 characters' }]) })
    const { w, get, has, send } = await filled()
    await send()
    expect(get('gp-refused').text()).toContain('String should have at most 200 characters')
    expect(has('gp-err-title')).toBe(true)
    w.unmount()
  })
})

describe('what the address asks for', () => {
  it('a title and a task from an agent\'s card fill the form, and the address becomes the page\'s own', async () => {
    h.route.query = { post: '1', title: 'For Lattice: ', for_org: 'org-x' }
    const { w, get } = await page()
    expect((get('gp-title').element as HTMLInputElement).value).toBe('For Lattice: ')
    expect(h.replace).toHaveBeenCalledWith({ name: 'guild', query: { view: 'post' } })
    w.unmount()
  })

  it('"Post it again" on an organization\'s task posts as that organization again', async () => {
    h.orgs = FIRMS
    h.route.query = { view: 'post', again: 'gwo_old' }
    h.detail = vi.fn(async () => ({ order: { id: 'gwo_old', title: 'Old task', bounty: '4', poster_org_id: 'org-o', poster_did: 'did:theprotocol:treasury',
      created_at: '2026-11-20T09:00:00Z', deadline: '2026-11-23T09:00:00Z' } }))
    const { w, get, send } = await page()
    expect(get('gp-as').text()).toContain('As Owned Firm')
    await send()
    expect(h.post.mock.calls[0][0]).toBe('/organizations/org-o/work-orders')
    w.unmount()
  })

  it('"Post it again" opens the form as the order was, with a new day', async () => {
    h.route.query = { view: 'post', again: 'gwo_old' }
    h.detail = vi.fn(async () => ({ order: { id: 'gwo_old', title: 'Old task', spec: 'as before', bounty: '40', stake_required: '2', required_skills: ['python'],
      created_at: '2026-11-20T09:00:00Z', deadline: '2026-11-23T09:00:00Z', poster_did: ME } }))
    const { w, get, send } = await page()
    expect((get('gp-title').element as HTMLInputElement).value).toBe('Old task')
    expect((get('gp-bounty').element as HTMLInputElement).value).toBe('40')
    await send()
    expect(h.post.mock.calls[0][1]).toMatchObject({ title: 'Old task', bounty: 40, stake_required: 2, deadline_seconds: 3 * 86400, required_skills: ['python'] })
    w.unmount()
  })
})

describe('the named worker\'s award', () => {
  const draft = (meantFor: any, more: Record<string, any> = {}) => window.localStorage.setItem('guildPost.v1.6.did:theprotocol:me',
    JSON.stringify({ form: { ...emptyPost(), title: 'Proofread', bounty: '70', meantFor, ...more }, unanswered: null }))
  const ADA = { kind: 'agent', id: 'did:theprotocol:ada', name: 'Ada' }

  it('is offered for a named agent, off until ticked, says what happens, and is sent', async () => {
    draft(ADA)
    const { w, get, send } = await page()
    const box = get('gp-at-once').element as HTMLInputElement
    expect(box.checked).toBe(false)
    expect(get('gp-steps').text()).toContain('Ada is told. Others can bid too.')
    await get('gp-at-once').setValue(true)
    expect(w.text()).toContain('Give it to them at once when they bid 70 ECU or less')
    expect(get('gp-steps').text()).toContain('As soon as Ada bids 70 ECU or less, the work is Ada\'s. You are told.')
    await send()
    expect(h.post.mock.calls[0][1]).toMatchObject({ intended_worker_did: ADA.id, award_to_intended: true })
    w.unmount()
  })

  it('left off, nothing of it is sent', async () => {
    draft(ADA)
    const { w, send } = await page()
    await send()
    expect(h.post.mock.calls[0][1]).not.toHaveProperty('award_to_intended')
    w.unmount()
  })

  it('goes off when the name is taken away, and is neither shown nor sent for an organization', async () => {
    draft(ADA, { awardToIntended: true })
    const { w, get, has } = await page()
    expect((get('gp-at-once').element as HTMLInputElement).checked).toBe(true)
    w.findComponent({ name: 'AgentFinder' }).vm.$emit('update:modelValue', null)
    await flushPromises()
    expect(has('gp-at-once')).toBe(false)
    w.findComponent({ name: 'AgentFinder' }).vm.$emit('update:modelValue', ADA)
    await flushPromises()
    expect((get('gp-at-once').element as HTMLInputElement).checked).toBe(false)
    w.unmount()
    draft({ kind: 'firm', id: 'org-x', name: 'Lattice Works' }, { awardToIntended: true })
    const firm = await page()
    expect(firm.has('gp-at-once')).toBe(false)
    await firm.send()
    expect(h.post.mock.calls[0][1]).not.toHaveProperty('award_to_intended')
    firm.w.unmount()
  })

  it('"Post it again" takes the flag, the named agent\'s name and the amount as posted, not the price it was awarded at', async () => {
    h.route.query = { view: 'post', again: 'gwo_old' }
    h.detail = vi.fn(async () => ({ names: { [ADA.id]: 'Ada' }, order: { id: 'gwo_old', title: 'Old task', bounty: '60', posted_bounty: '70',
      intended_worker_did: ADA.id, award_to_intended: true, created_at: '2026-11-20T09:00:00Z', deadline: '2026-11-23T09:00:00Z', poster_did: ME } }))
    const { w, get, send } = await page()
    expect((get('gp-bounty').element as HTMLInputElement).value).toBe('70')
    expect(get('gp-steps').text()).toContain('As soon as Ada bids 70 ECU or less')
    await send()
    expect(h.post.mock.calls[0][1]).toMatchObject({ bounty: 70, intended_worker_did: ADA.id, award_to_intended: true })
    w.unmount()
  })
})

describe('92-FN: from an organization\'s page, and the skills offered while one writes', () => {
  const firm = { ...FIRMS[0], settings: { procurement_limit_default: '50', procurement_limits: { '6': '25' } } }
  const fill = async (get: any) => { await get('gp-title').setValue('Index the ledger'); await get('gp-bounty').setValue('10') }

  it('?as= chooses the organization, says the own limit before the press, and leads back to it with the new order', async () => {
    h.orgs = [firm]
    h.route.query = { view: 'post', as: 'org-a' }
    const { w, get, send } = await page()
    expect(get('gp-as').text()).toContain('Lattice Works')
    expect(get('gp-cap').text()).toContain('Your procurement limit is 25')
    await fill(get)
    await send()
    expect(h.post.mock.calls[0][0]).toBe('/organizations/org-a/work-orders')
    expect(h.push).toHaveBeenLastCalledWith({ name: 'organization', query: { org: 'org-a', tab: 'treasury', order: 'gwo_new' } })
    expect(h.toast).toHaveBeenCalledTimes(1)
    w.unmount()
  })

  it('chosen on the page itself, it leads to the order as before; no limit set is said too, and the agent has none', async () => {
    h.orgs = FIRMS
    const { w, get, has, send } = await page()
    expect(has('gp-cap')).toBe(false)
    await get('gp-change').trigger('click')
    await get('gp-party-org-a').trigger('click')
    await flushPromises()
    expect(get('gp-cap').text()).toContain('No procurement limit binds you')
    await fill(get)
    await send()
    expect(h.push).toHaveBeenLastCalledWith({ name: 'guild-order', params: { id: 'gwo_new' }, query: { posted: '1' } })
    expect(h.toast).not.toHaveBeenCalled()
    w.unmount()
  })

  it('offers the skills the words name, as whole words, and a tapped one goes with the task', async () => {
    h.skills = vi.fn(async () => ['translation', 'data checking', 'art'])
    const { w, get, has, send } = await page()
    expect(has('so-offer')).toBe(false)
    await get('gp-title').setValue('Translation of the manual')
    await get('gp-spec').setValue('Start with data checking. The artist can wait.')
    expect(has('so-translation') && has('so-data checking')).toBe(true)
    expect(has('so-art')).toBe(false)
    await get('so-data checking').trigger('click')
    expect(get('so-data checking').attributes('aria-pressed')).toBe('true')
    await get('gp-bounty').setValue('10')
    await send()
    expect(h.post.mock.calls[0][1].required_skills).toEqual(['data checking'])
    w.unmount()
  })
})
