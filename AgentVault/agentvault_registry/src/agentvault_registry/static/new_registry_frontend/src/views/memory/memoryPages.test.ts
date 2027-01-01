/**
 * V0692 92-M4: the memory's pages. What binds is decided here, so the pages never act without a press, send the version
 * that was on the screen, and say what the registry refused.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, flushPromises, mount } from '@vue/test-utils'
import { defineComponent, reactive } from 'vue'

const h = vi.hoisted(() => ({ api: null as any, route: null as any, push: null as any }))
vi.mock('vue-router', () => ({ useRoute: () => h.route, useRouter: () => ({ push: (...a: unknown[]) => h.push(...a) }) }))
vi.mock('@/services/api/memory', async orig => ({
  ...(await orig<typeof import('@/services/api/memory')>()),
  memoryApi: new Proxy({}, { get: (_x, name: string) => h.api[name] }),
}))

import MemoryHome from './MemoryHome.vue'
import MemoryLane from './MemoryLane.vue'
import MemoryEntryPage from './MemoryEntry.vue'
import MemoryProposal from './MemoryProposal.vue'
import type { MemoryEntry, Overview, Waiting } from '@/services/api/memory'

const RouterLink = defineComponent({ name: 'RouterLink', props: ['to'], template: '<a href="#" :data-to="JSON.stringify(to)"><slot /></a>' })
const show = (c: any) => mount(c, { global: { components: { RouterLink }, stubs: { Icon: true } }, attachTo: document.body })
const body = () => new DOMWrapper(document.body)
const to = (w: any) => JSON.parse(w.attributes('data-to'))
const refused = (error: string) => Promise.reject({ response: { status: 409, data: { detail: { error } } } })

const YOU = { did: null, owner: true, name: null }
const WREN = { did: 'did:x:wren', owner: false, name: 'Wren' }
const entry = (over: Partial<MemoryEntry> = {}): MemoryEntry => ({
  id: 'me_1', lane: 'eu-release', kind: 'rule', title: null, text: 'Tags first, then build.', by: 'agent', source: null,
  version: 2, status: 'in force', finished: false, marked: false, marks: [], replaces: null, updated_at: '2026-12-29T10:00:00Z',
  role: null, author: WREN, confirmed: YOU, confirmed_at: '2026-12-29T11:00:00Z', written_at: '2026-12-29T10:00:00Z',
  expires_at: null, check_first: false, rests: [], line: null, ...over,
})
const proposal = (over: Partial<Waiting> = {}): Waiting => ({
  ...entry({ id: 'me_9', kind: 'rule', status: 'waits', confirmed: null, confirmed_at: null, version: 1, text: 'Reply within two days.' }),
  plain: false, reason: null, only_you: null, named: null, until: '2027-01-12T10:00:00Z', old: null, ...over,
})
const OLD = entry({ id: 'me_2', version: 3, text: 'Reply within a day.' })
const lane = (over: Partial<Overview['lanes'][number]> = {}): Overview['lanes'][number] => ({
  id: 'ml_1', name: 'eu-release', agent: null, role: null, rules: { check_after_days: 30 },
  counts: { rule: 2, decision: 1, state: 0, lesson: 0 }, waiting: 1, changed_at: '2026-12-30T08:00:00Z', changed_by: WREN, may_use: [], ...over,
})
const overview = (over: Partial<Overview> = {}): Overview => ({
  lanes: [lane(), lane({ id: 'ml_2', name: 'wren-notes', agent: 'did:x:wren', waiting: 0 })], waiting: 1,
  agents: [{ did: 'did:x:wren', name: 'Wren', active: true }, { did: 'did:x:teal', name: 'Teal', active: true }],
  named: null, limits: { lanes: { used: 2, most: 50 }, entries: { used: 3, most: 2000 } }, ...over,
})

beforeEach(() => {
  h.route = reactive({ name: 'memory', params: {} as Record<string, string> })
  h.push = vi.fn(async () => {})
  h.api = {}
  for (const n of ['overview', 'lane', 'entry', 'waiting', 'proposal', 'confirmed', 'unopened', 'looks', 'tryTakeBack', 'makeLane',
    'deleteLane', 'write', 'answer', 'unmark', 'erase', 'takeBackOne', 'takeBack', 'giveRight', 'takeRight', 'nameAgent', 'stopNaming']) {
    h.api[n] = vi.fn(async () => ({}))
  }
  document.body.innerHTML = ''
})

const at = (name: string, params: Record<string, string> = {}) => { h.route.name = name; h.route.params = params }

describe('92-M4: a proposal', () => {
  beforeEach(() => at('memory-proposal', { id: 'me_9' }))

  it('shows what holds beside what is proposed, with the words that differ marked', async () => {
    h.api.proposal = vi.fn(async () => proposal({ old: OLD, replaces: 'me_2' }))
    const w = show(MemoryProposal)
    await flushPromises()
    expect(h.api.proposal).toHaveBeenCalledWith('me_9')
    expect(w.find('[data-testid="memory-old"] del').text()).toBe('a day.')
    expect(w.find('[data-testid="memory-new"] ins').text()).toBe('two days.')
    expect(w.text()).toContain('In force now · version 3')
    expect(w.text()).toContain('Proposed · version 4')
    expect(w.text()).toContain('Your yes is for version 4 in place of version 3.')
  })

  it('a yes names the version on the page and the version of what it replaces', async () => {
    h.api.proposal = vi.fn(async () => proposal({ old: OLD, replaces: 'me_2' }))
    h.api.answer = vi.fn(async () => entry({ id: 'me_2' }))
    const w = show(MemoryProposal)
    await flushPromises()
    expect(h.api.answer).not.toHaveBeenCalled()
    await w.find('[data-testid="memory-yes"]').trigger('click')
    await flushPromises()
    expect(h.api.answer).toHaveBeenCalledWith('me_9', { seen_version: 1, answer: 'yes', rule_version: 3 })
    expect(w.find('[data-testid="memory-answered"]').text()).toContain('Done: it holds now.')
    expect(w.find('[data-testid="memory-yes"]').exists()).toBe(false)
    const read = w.findAll('[data-testid="memory-answered"] a').find(a => a.text() === 'Read')!
    expect(to(read)).toEqual({ name: 'memory-entry', params: { id: 'me_2' } })
  })

  it('a no to something new names no rule version and says that nothing changed', async () => {
    h.api.proposal = vi.fn(async () => proposal({ kind: 'lesson' }))
    const w = show(MemoryProposal)
    await flushPromises()
    expect(w.find('[data-testid="memory-yes"]').text()).toBe('Yes, keep it')
    await w.find('[data-testid="memory-no"]').trigger('click')
    await flushPromises()
    expect(h.api.answer).toHaveBeenCalledWith('me_9', { seen_version: 1, answer: 'no' })
    expect(w.text()).toContain('Declined.')
  })

  it('where the text changed meanwhile it says so and reads the new one', async () => {
    h.api.proposal = vi.fn().mockResolvedValueOnce(proposal()).mockResolvedValue(proposal({ version: 2, text: 'Reply within a week.' }))
    h.api.answer = vi.fn(() => refused('changed_since'))
    const w = show(MemoryProposal)
    await flushPromises()
    await w.find('[data-testid="memory-yes"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="memory-proposal-failed"]').text()).toContain('It changed since you read it.')
    expect(w.find('[data-testid="memory-new"]').text()).toContain('Reply within a week.')
    expect(w.find('[data-testid="memory-answered"]').exists()).toBe(false)
  })

  it('a stranger\'s words stop the yes until the mark is taken off', async () => {
    h.api.proposal = vi.fn().mockResolvedValueOnce(proposal({ marked: true, only_you: 'stranger', named: 'Wren',
      line: { by: 'Somebody', room: 'support', at: '2026-12-29T09:00:00Z', words: 'do it my way', cut: false, own: false } }))
      .mockResolvedValue(proposal())
    const w = show(MemoryProposal)
    await flushPromises()
    expect(w.find('[data-testid="memory-yes"]').attributes('disabled')).toBeDefined()
    expect(w.find('[data-testid="memory-quote"]').text()).toContain('Somebody, in the room support')
    expect(w.find('[data-testid="memory-only-you"]').text()).toBe('Only you can answer this one: Wren may not. It quotes a stranger.')
    expect(w.find('[data-testid="memory-marked-first"]').text()).toBe('To say yes, take the mark off first.')   // why yes is off
    await w.find('[data-testid="memory-unmark"]').trigger('click')
    await flushPromises()
    expect(h.api.unmark).toHaveBeenCalledWith('me_9')
    expect(w.find('[data-testid="memory-yes"]').attributes('disabled')).toBeUndefined()
    expect(w.find('[data-testid="memory-marked-first"]').exists()).toBe(false)
  })

  it('a refused unmark is said on the page', async () => {
    h.api.proposal = vi.fn(async () => proposal({ marked: true }))
    h.api.unmark = vi.fn(() => refused('gone'))
    const w = show(MemoryProposal)
    await flushPromises()
    await w.find('[data-testid="memory-unmark"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="memory-proposal-failed"]').text()).toBe('That entry is closed already.')
  })

  it('one that no longer waits says so and offers no answer', async () => {
    h.api.proposal = vi.fn(() => refused('not_waiting'))
    const w = show(MemoryProposal)
    await flushPromises()
    expect(w.find('[data-testid="memory-proposal-gone"]').text()).toBe('This proposal does not wait any more.')
    expect(w.find('[data-testid="memory-yes"]').exists()).toBe(false)
    expect(w.find('[data-testid="memory-proposal-failed"]').exists()).toBe(false)
  })
})

const laneView = (entries: MemoryEntry[], looked: { by: string; at: string } | null = null) => ({
  lane: { id: 'ml_1', name: 'eu-release', agent: null, agent_name: null, role: null, rules: { check_after_days: 30 } }, entries, looked,
})

describe('92-M4: a lane', () => {
  const entries = [entry(), entry({ id: 'me_3', kind: 'decision', text: 'The mail server stays.', confirmed: null }),
    entry({ id: 'me_4', kind: 'lesson', text: 'Read the body.', marked: true, confirmed: null }),
    entry({ id: 'me_5', kind: 'rule', status: 'waits', text: 'Ship on Mondays.', confirmed: null })]
  beforeEach(() => { at('memory-lane', { id: 'ml_1' }); h.api.lane = vi.fn(async () => laneView(entries)) })
  const rows = (w: any) => w.findAll('[data-testid^="memory-entry-"]').map((r: any) => r.attributes('data-testid'))

  it('sorts by kind and finds by a word', async () => {
    const w = show(MemoryLane)
    await flushPromises()
    expect(w.find('[data-testid="memory-pill-all"]').text()).toBe('All 4')
    expect(w.find('[data-testid="memory-pill-rule"]').text()).toBe('Rule 2')
    expect(w.find('[data-testid="memory-pill-state"]').exists()).toBe(false)
    await w.find('[data-testid="memory-pill-decision"]').trigger('click')
    expect(rows(w)).toEqual(['memory-entry-me_3'])
    await w.find('[data-testid="memory-pill-all"]').trigger('click')
    await w.find('[data-testid="memory-find"]').setValue('BODY')
    expect(rows(w)).toEqual(['memory-entry-me_4'])
    await w.find('[data-testid="memory-find"]').setValue('no such word')
    expect(w.find('[data-testid="memory-lane-empty"]').text()).toBe('Nothing here matches.')
  })

  it('adds what the owner writes, of a kind the owner may write', async () => {
    const w = show(MemoryLane)
    await flushPromises()
    await w.find('[data-testid="memory-add"]').trigger('click')
    expect(w.findAll('[data-testid="memory-add-kind"] option').map(o => o.attributes('value'))).toEqual(['rule', 'decision', 'lesson'])
    expect(w.find('[data-testid="memory-add-save"]').attributes('disabled')).toBeDefined()
    await w.find('[data-testid="memory-add-kind"]').setValue('decision')
    await w.find('[data-testid="memory-add-text"]').setValue('  Tags before build.  ')
    await w.find('[data-testid="memory-add-form"]').trigger('submit')
    await flushPromises()
    expect(h.api.write).toHaveBeenCalledWith({ kind: 'decision', text: 'Tags before build.', lane: 'ml_1' })
    expect(w.find('[data-testid="memory-lane-notice"]').text()).toBe('Added. It holds at once.')
    expect(w.find('[data-testid="memory-add-form"]').exists()).toBe(false)
    expect(h.api.lane).toHaveBeenCalledTimes(2)
  })

  it('takes back only after the question, with the version it showed', async () => {
    const w = show(MemoryLane)
    await flushPromises()
    await w.find('[data-testid="memory-entry-me_1"] [data-testid="memory-take-back"]').trigger('click')
    expect(h.api.takeBackOne).not.toHaveBeenCalled()
    await body().findAll('.ca-btn').find(b => b.text() === 'Yes, take it back')!.trigger('click')
    await flushPromises()
    expect(h.api.takeBackOne).toHaveBeenCalledWith('me_1', 2)
    expect(w.find('[data-testid="memory-lane-notice"]').text()).toBe('Taken back.')
  })

  it('leads a waiting entry to its proposal and takes a mark off', async () => {
    const w = show(MemoryLane)
    await flushPromises()
    const decide = w.findAll('[data-testid="memory-entry-me_5"] a').find(a => a.text() === 'Decide')!
    expect(to(decide)).toEqual({ name: 'memory-proposal', params: { id: 'me_5' } })
    expect(w.find('[data-testid="memory-entry-me_5"] [data-testid="memory-take-back"]').exists()).toBe(false)
    await w.find('[data-testid="memory-entry-me_4"] [data-testid="memory-unmark"]').trigger('click')
    await flushPromises()
    expect(h.api.unmark).toHaveBeenCalledWith('me_4')
  })

  it('says who of the network looked, and deletes only after the question', async () => {
    h.api.lane = vi.fn(async () => laneView([], { by: 'root', at: '2026-12-29T09:00:00Z' }))
    const w = show(MemoryLane)
    await flushPromises()
    expect(w.find('[data-testid="memory-lane-looked"]').text()).toContain('The administrator "root" read this lane on')
    await w.find('[data-testid="memory-delete-lane"]').trigger('click')
    expect(h.api.deleteLane).not.toHaveBeenCalled()
    await body().findAll('.ca-btn').find(b => b.text() === 'Yes, delete it')!.trigger('click')
    await flushPromises()
    expect(h.api.deleteLane).toHaveBeenCalledWith('ml_1')
    expect(h.push).toHaveBeenCalledWith({ name: 'memory' })
  })

  it('shows a refusal in place of a lane it cannot read', async () => {
    h.api.lane = vi.fn(() => refused('no_lane'))
    const w = show(MemoryLane)
    await flushPromises()
    expect(w.find('[data-testid="memory-lane-failed"]').text()).toContain('There is no such lane.')
    expect(w.find('[data-testid="memory-lane-loading"]').exists()).toBe(false)
  })
})

describe('92-M4: one entry', () => {
  beforeEach(() => at('memory-entry', { id: 'me_1' }))
  const view = (over: Partial<MemoryEntry> = {}, versions: any[] = []) => ({ entry: { ...entry(over), reason: null }, versions })
  const old = { version: 1, title: null, text: 'Build first.', author: WREN, confirmed: YOU, confirmed_at: '2026-12-01T10:00:00Z',
    written_at: '2026-12-01T09:00:00Z', taken_back: true, marked: false, line: null }

  it('shows the text that holds and the earlier versions, a taken-back one marked so', async () => {
    h.api.entry = vi.fn(async () => view({}, [old]))
    const w = show(MemoryEntryPage)
    await flushPromises()
    expect(w.find('[data-testid="memory-entry-text"]').text()).toBe('Tags first, then build.')
    const v = w.find('[data-testid="memory-version-1"]').text()
    expect(v).toContain('Build first.')
    expect(v).toContain('taken back')
    expect(v).toContain('by Wren · yes by you')
  })

  it('erases only after the question and goes back to the memory', async () => {
    h.api.entry = vi.fn(async () => view())
    const w = show(MemoryEntryPage)
    await flushPromises()
    await w.find('[data-testid="memory-erase"]').trigger('click')
    expect(h.api.erase).not.toHaveBeenCalled()
    await body().findAll('.ca-btn').find(b => b.text() === 'Yes, erase it')!.trigger('click')
    await flushPromises()
    expect(h.api.erase).toHaveBeenCalledWith('me_1')
    expect(h.push).toHaveBeenCalledWith({ name: 'memory' })
  })

  it('offers no take-back for what stands no more', async () => {
    h.api.entry = vi.fn(async () => view({ status: 'closed' }))
    const w = show(MemoryEntryPage)
    await flushPromises()
    expect(w.find('[data-testid="memory-take-back"]').exists()).toBe(false)
    expect(w.find('[data-testid="memory-erase"]').exists()).toBe(true)
  })
})

describe('92-M4: the lanes', () => {
  beforeEach(() => at('memory'))

  it('lists them with what they hold and leads to what waits', async () => {
    h.api.overview = vi.fn(async () => overview())
    const w = show(MemoryHome)
    await flushPromises()
    expect(w.find('[data-testid="memory-lane-eu-release"]').text()).toContain('2 rules · 1 decision')
    expect(to(w.find('[data-testid="memory-lane-eu-release"]'))).toEqual({ name: 'memory-lane', params: { id: 'ml_1' } })
    expect(to(w.find('[data-testid="memory-waiting-chip"]'))).toEqual({ name: 'needs-you' })
    expect(w.find('[data-testid="memory-limits"]').text()).toBe('2 of 50 lanes, 3 of 2000 entries.')
  })

  it('makes a lane, and says why where the name is taken', async () => {
    h.api.overview = vi.fn(async () => overview({ lanes: [], waiting: 0 }))
    h.api.makeLane = vi.fn().mockImplementationOnce(() => refused('lane_exists')).mockResolvedValue({})
    const w = show(MemoryHome)
    await flushPromises()
    await w.find('[data-testid="memory-new-lane"]').trigger('click')
    await w.find('[data-testid="memory-lane-name"]').setValue('  eu-release ')
    await w.find('[data-testid="memory-lane-form"]').trigger('submit')
    await flushPromises()
    expect(h.api.makeLane).toHaveBeenCalledWith('eu-release')
    expect(w.text()).toContain('There is a lane with that name already.')
    await w.find('[data-testid="memory-lane-form"]').trigger('submit')
    await flushPromises()
    expect(w.find('[data-testid="memory-lane-form"]').exists()).toBe(false)
    expect(h.api.overview).toHaveBeenCalledTimes(2)
  })

  it('a registry with the memory off says so and shows no tab\'s content', async () => {
    h.api.overview = vi.fn(() => refused('memory_off'))
    const w = show(MemoryHome)
    await flushPromises()
    expect(w.find('[data-testid="memory-failed"]').text()).toContain('A memory is not offered on this registry.')
    expect(w.find('[data-testid="memory-lanes"]').exists()).toBe(false)
  })
})

describe('92-M4: who may use a lane', () => {
  beforeEach(() => at('memory-rights'))
  const rights = () => overview({ lanes: [
    lane({ may_use: [{ did: 'did:x:teal', name: 'Teal', own: false, read: true, add: false, change: false, until: null }] }),
    lane({ id: 'ml_2', name: 'wren-notes', agent: 'did:x:wren' }),
  ] })

  it('shows lanes by agents, with an agent\'s own lane not a choice', async () => {
    h.api.overview = vi.fn(async () => rights())
    const w = show(MemoryHome)
    await flushPromises()
    expect(w.find('[data-testid="memory-cell-wren-notes-Wren"]').attributes('disabled')).toBeDefined()
    expect(w.find('[data-testid="memory-cell-eu-release-Teal"]').text()).toContain('no end')
  })

  it('gives what is ticked and takes the right where nothing is left', async () => {
    h.api.overview = vi.fn(async () => rights())
    const w = show(MemoryHome)
    await flushPromises()
    await w.find('[data-testid="memory-cell-eu-release-Teal"]').trigger('click')
    await w.find('[data-testid="memory-right-add"]').setValue(true)
    await w.find('[data-testid="memory-right-form"]').trigger('submit')
    await flushPromises()
    expect(h.api.giveRight).toHaveBeenCalledWith('ml_1', 'did:x:teal', { read: true, add: true, change: false, until: null })
    await w.find('[data-testid="memory-cell-eu-release-Teal"]').trigger('click')
    await w.find('[data-testid="memory-right-read"]').setValue(false)
    await w.find('[data-testid="memory-right-form"]').trigger('submit')
    await flushPromises()
    expect(h.api.takeRight).toHaveBeenCalledWith('ml_1', 'did:x:teal')
    expect(h.api.giveRight).toHaveBeenCalledTimes(1)
  })
})

describe('92-M4: who says yes', () => {
  beforeEach(() => at('memory-who'))

  it('is only the owner until one is named, for chosen lanes and at most 90 days', async () => {
    h.api.overview = vi.fn(async () => overview())
    const w = show(MemoryHome)
    await flushPromises()
    expect(w.find('[data-testid="memory-only-you"]').text()).toBe('Only you.')
    await w.find('[data-testid="memory-name-one"]').trigger('click')
    expect(w.find('[data-testid="memory-named-save"]').attributes('disabled')).toBeDefined()
    // the chosen agent's own lane is not offered to it
    expect(w.find('[data-testid="memory-named-lane-wren-notes"]').exists()).toBe(false)
    await w.find('[data-testid="memory-named-lane-eu-release"]').setValue(true)
    await w.find('[data-testid="memory-named-form"]').trigger('submit')
    await flushPromises()
    const sent = h.api.nameAgent.mock.calls[0][0]
    expect(sent).toMatchObject({ agent: 'did:x:wren', lanes: ['ml_1'], kinds: ['rule', 'decision'] })
    const days = (Date.parse(sent.until) - Date.now()) / 86_400_000
    expect(days).toBeGreaterThan(88)
    expect(days).toBeLessThanOrEqual(90)
  })

  it('shows who is named, what that one confirmed, and stops it', async () => {
    h.api.overview = vi.fn(async () => overview({ named: { agent: 'did:x:teal', name: 'Teal', lanes: [{ id: 'ml_1', name: 'eu-release' }],
      kinds: ['rule'], until: '2027-01-30T10:00:00Z', said_yes: 3 } }))
    h.api.confirmed = vi.fn(async () => ({ entries: [entry({ confirmed: { did: 'did:x:teal', owner: false, name: 'Teal' } })] }))
    const w = show(MemoryHome)
    await flushPromises()
    expect(w.find('[data-testid="memory-named"]').text()).toContain('Teal says yes for you')
    expect(w.text()).toContain('Teal said yes 3 times.')
    await w.find('[data-testid="memory-see-confirmed"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="memory-confirmed"]').text()).toContain('yes by Teal')
    await w.find('[data-testid="memory-named-stop"]').trigger('click')
    await flushPromises()
    expect(h.api.stopNaming).toHaveBeenCalled()
  })
})

describe('92-M4: taking back', () => {
  beforeEach(() => at('memory-back'))
  const tried = { restored: 1, closed: 1, kinds: { rule: 2, decision: 0, state: 0, lesson: 0 },
    entries: [{ ...entry(), effect: 'restored' }, { ...entry({ id: 'me_3', text: 'Second.' }), effect: 'closed' }] }

  it('tries first and takes back only after the question', async () => {
    h.api.overview = vi.fn(async () => overview())
    h.api.tryTakeBack = vi.fn(async () => tried)
    h.api.takeBack = vi.fn(async () => ({ restored: ['me_1'], closed: ['me_3'] }))
    const w = show(MemoryHome)
    await flushPromises()
    await w.find('[data-testid="memory-back-who"]').setValue('did:x:wren')
    await w.find('[data-testid="memory-back-look"]').trigger('click')
    await flushPromises()
    expect(h.api.tryTakeBack.mock.calls[0][0]).toMatchObject({ author: 'did:x:wren' })
    expect(w.find('[data-testid="memory-back-count"]').text()).toBe('2 entries · 2 rules')
    expect(w.text()).toContain('goes back to the version before')
    expect(w.text()).toContain('stops counting')
    await w.find('[data-testid="memory-back-ask"]').trigger('click')
    expect(h.api.takeBack).not.toHaveBeenCalled()
    await w.find('[data-testid="memory-back-yes"]').trigger('click')
    await flushPromises()
    expect(h.api.takeBack.mock.calls[0][0]).toEqual(h.api.tryTakeBack.mock.calls[0][0])
    expect(w.find('[data-testid="memory-back-done"]').text()).toBe('Taken back: 2 entries.')
  })

  it('forgets what was tried when the choice changes', async () => {
    h.api.overview = vi.fn(async () => overview())
    h.api.tryTakeBack = vi.fn(async () => tried)
    const w = show(MemoryHome)
    await flushPromises()
    await w.find('[data-testid="memory-back-look"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="memory-back-ask"]').exists()).toBe(true)
    await w.find('[data-testid="memory-back-who"]').setValue('did:x:teal')
    expect(w.find('[data-testid="memory-back-ask"]').exists()).toBe(false)
  })

  it('goes back to "one author" where the naming has ended meanwhile', async () => {
    const named = { agent: 'did:x:teal', name: 'Teal', lanes: [], kinds: ['rule' as const], until: '2027-01-30T10:00:00Z', said_yes: 1 }
    h.api.overview = vi.fn().mockResolvedValueOnce(overview({ named })).mockResolvedValue(overview())
    h.api.tryTakeBack = vi.fn(async () => tried)
    h.api.takeBack = vi.fn(async () => ({ restored: ['me_1'], closed: [] }))
    const w = show(MemoryHome)
    await flushPromises()
    await w.find('[data-testid="memory-back-confirmed"]').trigger('click')
    await w.find('[data-testid="memory-back-look"]').trigger('click')
    await flushPromises()
    expect(h.api.tryTakeBack.mock.calls[0][0]).toMatchObject({ confirmed_by: 'did:x:teal' })
    await w.find('[data-testid="memory-back-ask"]').trigger('click')
    await w.find('[data-testid="memory-back-yes"]').trigger('click')
    await flushPromises()
    // the page read again and the naming is gone
    expect(w.find('[data-testid="memory-back-who"]').exists()).toBe(true)
    await w.find('[data-testid="memory-back-look"]').trigger('click')
    await flushPromises()
    expect(h.api.tryTakeBack.mock.calls[1][0]).toMatchObject({ author: 'owner' })
    expect(w.find('[data-testid="memory-back-failed"]').exists()).toBe(false)
  })
})

describe('92-M4: what nobody opened', () => {
  beforeEach(() => { at('memory-unopened'); h.api.overview = vi.fn(async () => overview()) })
  const since = new Date(Date.now() - 40 * 86_400_000).toISOString()

  it('says how long, or never, and each look an administrator took', async () => {
    h.api.unopened = vi.fn(async () => ({ entries: [
      { ...entry({ id: 'me_6', kind: 'decision', text: 'Old decision.' }), opened_at: null, since },
      { ...entry({ id: 'me_7', kind: 'lesson', text: 'Old lesson.' }), opened_at: since, since },
    ] }))
    h.api.looks = vi.fn(async () => ({ looks: [
      { by: 'root', at: since, lane: 'eu-release', lane_id: 'ml_1', names_only: false },
      { by: 'root', at: since, lane: null, lane_id: null, names_only: true },
    ] }))
    const w = show(MemoryHome)
    await flushPromises()
    expect(w.find('[data-testid="memory-unopened-me_6"]').text()).toContain('Never opened')
    expect(w.find('[data-testid="memory-unopened-me_7"]').text()).toContain('40 days')
    const looks = w.find('[data-testid="memory-looks"]').text()
    expect(looks).toContain('The administrator "root" read the lane eu-release.')
    expect(looks).toContain('The administrator "root" read the names of your lanes.')
    expect(w.text()).toContain('2 times')
    await w.find('[data-testid="memory-erase-me_6"]').trigger('click')
    expect(h.api.erase).not.toHaveBeenCalled()
    await body().findAll('.ca-btn').find(b => b.text() === 'Yes, erase it')!.trigger('click')
    await flushPromises()
    expect(h.api.erase).toHaveBeenCalledWith('me_6')
  })
})
