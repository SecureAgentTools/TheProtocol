/**
 * 91-CA: what an act will do (`act_facts`): shown whole on the card, the pinned request, a plan's steps (a change with both sets) and
 * both phone confirmations; facts a page cannot show whole keep its approving button off.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { computed, ref } from 'vue'

const h = vi.hoisted(() => ({ chat: {} as Record<string, ReturnType<typeof vi.fn>>, pending: vi.fn(), ack: vi.fn(async (..._a: any[]) => ({})) }))
vi.mock('@/services/api/chat', () => ({ chatApi: new Proxy({}, { get: (_t, k: string) => (h.chat[k] ??= vi.fn().mockResolvedValue({})) }) }))
vi.mock('@/services/api/liability', () => ({
  liabilityApi: {
    pendingChallenges: h.pending, pendingIntents: vi.fn(async () => ({ items: [], available: true })),
    receipts: vi.fn(async () => ({ receipts: [], count: 0 })), ackChallenge: h.ack,
    approveChallenge: vi.fn(async () => ({})), denyChallenge: vi.fn(async () => ({})),
  },
}))
vi.mock('@/composables/useCockpitBus', () => ({ useCockpitBus: () => {} }))
vi.mock('@/composables/useConsentPosture', () => ({
  useConsentPosture: () => ({ posture: ref(null), readFloorMs: computed(() => 0), deskAuthenticatorAllowed: computed(() => true),
    methodFloor: computed(() => 'webauthn_uv'), streakBadgeAt: computed(() => 3), load: vi.fn(async () => {}) }),
}))
vi.mock('@/composables/useDeviceSigner', () => ({
  useDeviceSigner: () => ({ supported: true, platformAvailable: vi.fn(async () => true), register: vi.fn(), sign: vi.fn() }),
}))

import ActFacts from './ActFacts.vue'
import OurChatApprovals from '@/views/pocket/OurChatApprovals.vue'
import OurStateCard from '@/components/ourstate/OurStateCard.vue'
import ApprovalPlanSteps from '@/components/ourstate/ApprovalPlanSteps.vue'
import StepUpConfirm from '@/components/membership/StepUpConfirm.vue'
import DecisionQueue from '@/components/cockpit/DecisionQueue.vue'
import { actFactsDiff, actFactsShowable, challengeActsShowable, readActFacts } from '@/services/chat/actFacts'
import { parseStepUp } from '@/services/membership/membership'
import { buildPresentation, presentationHash } from '@/components/cockpit/presentation'
import { useI18n } from '@/composables/useI18n'

const OLD_PAGE = 'This page is older than the act’s facts. Reload it, then try again.'
const NONE = 'This act states no facts.'
const ONLY = 'The act can only start with exactly these facts.'
const SHA = 'c'.repeat(64)
const facts = (over: Record<string, any> = {}) => ({ does: ['Rolls V0691 to the five networks', 'Runs one migration'],
  where: ['eu', 'asia'], version: { from: 'V0690', to: 'V0691' }, way_back: 'Yes: the old images stay', starts: null, ...over })
const NEWER = facts({ rollback: 'a key this page does not know' })
const stubs = { global: { stubs: { Icon: true } } }
const q = (w: any, id: string) => w.find(`[data-testid="${id}"]`)

beforeEach(() => { h.chat = {}; h.pending.mockReset(); h.ack.mockClear(); sessionStorage.clear(); setActivePinia(createPinia()) })

describe('reading the facts', () => {
  it('takes whole facts and nothing else', () => {
    expect(readActFacts(facts())).toEqual(facts())
    expect(readActFacts({ does: ['one'], way_back: 'None' })).toEqual({ does: ['one'], where: [], version: null, way_back: 'None', starts: null })
  })

  it.each([
    ['a key it does not know', NEWER], ['no lines', facts({ does: [] })], ['a line that is no text', facts({ does: [1] })],
    ['places that are no list', facts({ where: 'eu' })], ['one side of a version', facts({ version: { from: 'V1' } })],
    ['no way back', facts({ way_back: undefined })], ['a start that is no text', facts({ starts: 5 })], ['no object', 'facts'],
  ])('refuses facts with %s', (_n, raw) => {
    expect(readActFacts(raw)).toBeNull()
    expect(actFactsShowable(raw)).toBe(false)
  })

  it('counts no facts as showable', () => {
    expect(actFactsShowable(null)).toBe(true)
    expect(actFactsShowable(undefined)).toBe(true)
  })

  it.each([
    ['a single act', { acts: [{ approval_id: 'a', act_facts: NEWER }] }],
    ["a plan's step", { plan_steps: [{ step: 1, act_facts: NEWER }] }],
    ['the act a change opens now', { amendment: { old: { act_facts: NEWER }, new: { act_facts: facts() } } }],
    ['the act a change asks for', { amendment: { old: { act_facts: facts() }, new: { act_facts: NEWER } } }],
  ])("sees what it cannot show in a challenge's %s", (_n, c) => {
    expect(challengeActsShowable(c)).toBe(false)
  })

  it('names what differs between two sets', () => {
    const d = actFactsDiff(readActFacts(facts()), readActFacts(facts({ does: ['Rolls V0691 to the five networks', 'Runs two migrations'],
      starts: '2026-12-29T05:00:00+00:00' })))
    expect([...d.parts].sort()).toEqual(['does', 'starts'])
    expect([...d.lines]).toEqual([1])
  })
})

describe('the block', () => {
  it('shows the lines, the places, the version, the way back, the start and the sentence below', () => {
    const w = mount(ActFacts, { props: { facts: readActFacts(facts({ starts: '2026-12-29T05:00:00+00:00' }))!, head: 'What it will do', only: ONLY } })
    expect(w.findAll('li').map((l) => l.text())).toEqual(facts().does)
    expect(q(w, 'act-where').text()).toBe('eu, asia')
    expect(q(w, 'act-version').text()).toBe('V0690 → V0691')
    expect(q(w, 'act-way-back').text()).toBe('Yes: the old images stay')
    expect(q(w, 'act-starts').text()).toMatch(/29/)
    expect(q(w, 'act-only').text()).toBe(ONLY)
  })

  it('leaves out what is not stated, and names it where the other set of a change has it', () => {
    const bare = readActFacts({ does: ['one'], way_back: 'None' })!
    const w = mount(ActFacts, { props: { facts: bare } })
    expect([q(w, 'act-where'), q(w, 'act-version'), q(w, 'act-starts')].some((x) => x.exists())).toBe(false)
    const c = mount(ActFacts, { props: { facts: bare, marks: actFactsDiff(bare, readActFacts(facts())) } })
    expect(q(c, 'act-where').text()).toBe('not stated')
    expect(q(c, 'act-version').text()).toBe('not stated')
    expect(q(c, 'act-way-back').find('.actf-mark').exists()).toBe(true)
  })
})

const later = () => new Date(Date.now() + 3600e3).toISOString()
const item = (id: string, over: Record<string, any> = {}) => ({ id, conversation_id: 'room1', status: 'pending', title: id,
  requester: { agent_did: 'did:x', name: 'Runner' }, expires_at: later(), ...over })
async function panel(items: any[]) {
  h.chat.listApprovals = vi.fn().mockResolvedValue({ items, can_decide: true, presence: 'off' })
  const w = mount(OurChatApprovals, { props: { conversationId: 'room1', token: 'dev-tok' }, global: { stubs: { Icon: true, StepUpConfirm: true } } })
  await flushPromises()
  return w
}

describe('the pinned request', () => {
  it("shows the facts above the asker's words, and the hash under Why", async () => {
    const w = await panel([item('apr_f', { act_facts: facts(), unlocks: 'the roll', artifact_sha256: SHA, production_impact: true })])
    const html = w.html()
    expect(html.indexOf('data-testid="act-facts"')).toBeGreaterThan(-1)
    expect(html.indexOf('data-testid="act-facts"')).toBeLessThan(html.indexOf('the roll'))
    expect(q(w, 'act-only').text()).toBe(ONLY)
    expect(q(w, 'oca-why-apr_f').find('[data-testid="oca-sha"]').exists()).toBe(true)
    expect(w.findAll('[data-testid="oca-sha"]')).toHaveLength(1)
    expect(q(w, 'oca-approve-apr_f').attributes('disabled')).toBeUndefined()
  })

  it('says a production act states none, and says nothing of it for another act', async () => {
    const w = await panel([item('apr_p', { production_impact: true }), item('apr_o', { production_impact: false })])
    expect(q(w, 'oca-act-none-apr_p').text()).toBe(NONE)
    expect(q(w, 'oca-act-none-apr_o').exists()).toBe(false)
  })

  it('keeps Approve off on facts it cannot show, and leaves that request out of "Approve all"', async () => {
    h.chat.decideApprovals = vi.fn().mockResolvedValue({ decided: [], skipped: [] })
    const w = await panel([item('apr_new', { act_facts: NEWER }), item('apr_a', { act_facts: facts() }), item('apr_b')])
    expect(q(w, 'oca-act-old-apr_new').text()).toBe(OLD_PAGE)
    expect(q(w, 'oca-approve-apr_new').attributes('disabled')).toBeDefined()
    await q(w, 'oca-approve-all').trigger('click'); await flushPromises()
    expect([...h.chat.decideApprovals.mock.calls[0][2].approval_ids].sort()).toEqual(['apr_a', 'apr_b'])
  })
})

describe('the card', () => {
  const card = (data: Record<string, any>) => mount(OurStateCard, { props: { card: { v: 1, type: 'approval.request',
    refs: { approval_id: 'apr_1' }, data: { approval_id: 'apr_1', title: 'Roll', expires_at: null, production_impact: true,
      requester_did: 'did:x', ...data } }, liveApproval: 'pending' }, ...stubs })

  it("shows the facts above what the asker says it unlocks, and the reason and hash under Why", () => {
    const w = card({ act_facts: facts(), unlocks: 'the roll', reason: 'because', artifact_sha256: SHA })
    const html = w.html()
    expect(html.indexOf('data-testid="act-facts"')).toBeGreaterThan(-1)
    expect(html.indexOf('data-testid="act-facts"')).toBeLessThan(html.indexOf('the roll'))
    expect(q(w, 'act-only').text()).toBe(ONLY)
    expect(q(w, 'osc-why').text()).toContain('because')
    expect(q(w, 'osc-why').text()).toContain('sha256')
  })

  it('says a production card states none, and that a page is too old for facts it cannot show', () => {
    expect(q(card({}), 'osc-act-none').text()).toBe(NONE)
    expect(q(card({ production_impact: false }), 'osc-act-none').exists()).toBe(false)
    expect(q(card({ act_facts: NEWER }), 'osc-act-old').text()).toBe(OLD_PAGE)
    const plan = card({ steps: [{ step: 1, label: 'one' }] })
    expect(q(plan, 'osc-act-none').exists()).toBe(false)          // a plan states them per step
  })
})

describe("naming what was drawn (`shown`)", () => {
  const stated = (id: string, over: Record<string, any> = {}) => item(id, { act_facts: facts(), request_digest: `dg-${id}`, ...over })
  const sent = (n = 0) => h.chat.decideApprovals.mock.calls[n][2]

  it('Approve names the digest of a request whose facts are drawn, and nothing for a request without facts', async () => {
    h.chat.decideApprovals = vi.fn().mockResolvedValue({ decided: [], skipped: [] })
    const w = await panel([stated('apr_f'), item('apr_n', { request_digest: 'dg-n' })])
    await q(w, 'oca-approve-apr_f').trigger('click'); await flushPromises()
    expect(sent().shown).toEqual(['dg-apr_f'])
    await q(w, 'oca-approve-apr_n').trigger('click'); await flushPromises()
    expect('shown' in sent(1)).toBe(false)
  })

  it('"Approve all" names each of them, a plan approved alone names its own, and a denial names none', async () => {
    h.chat.decideApprovals = vi.fn().mockResolvedValue({ decided: [], skipped: [] })
    const plan = item('apr_p', { request_digest: 'dg-p', plan: { ordered: true, halted: null, ended_by_asker_at: null, resumes: 0,
      restore_until: null, steps_read: false, steps: [step(1), step(2, { act_facts: facts() })] } })
    const w = await panel([stated('apr_a'), stated('apr_b'), item('apr_c'), plan])
    await q(w, 'oca-approve-all').trigger('click'); await flushPromises()
    expect([...sent().shown].sort()).toEqual(['dg-apr_a', 'dg-apr_b'])
    await q(w, 'oca-approve-apr_p').trigger('click'); await flushPromises()
    expect(sent(1).shown).toEqual(['dg-p'])
    const d = await panel([stated('apr_d')])
    await d.find('[data-testid="oca-deny-apr_d"]').trigger('click'); await flushPromises()
    const denied = h.chat.decideApprovals.mock.calls[h.chat.decideApprovals.mock.calls.length - 1][2]
    expect(denied).toMatchObject({ decision: 'deny' })
    expect('shown' in denied).toBe(false)
  })

  it('a confirmation on the phone sends the decision again with the same digests', async () => {
    const step_up = { reason: 'chat_approval', challenge_id: 'ch_7', challenge_hash: 'ab', ttl_seconds: 120, expires_at: later(),
      methods: ['device'], facts: {} }
    h.chat.decideApprovals = vi.fn().mockRejectedValueOnce({ status: 428, body: { error: 'step_up_required', step_up } })
      .mockResolvedValue({ decided: [], skipped: [] })
    const w = await panel([stated('apr_f')])
    await q(w, 'oca-approve-apr_f').trigger('click'); await flushPromises()
    w.findComponent(StepUpConfirm).vm.$emit('approved', 'ch_7'); await flushPromises()
    expect(sent(1)).toMatchObject({ challenge_id: 'ch_7', shown: ['dg-apr_f'] })
  })

  it("accepting a change names the change's digest, from the card and in the panel; refusing names none", async () => {
    const am = { ...change(facts(), facts({ where: ['EU'] })), facts_digest: 'dg-am' }
    const w = steps([step(1, { act_facts: facts(), amendments: [am] })])
    await q(w, 'aps-accept-1').trigger('click')
    await q(w, 'aps-refuse-1').trigger('click')
    expect(w.emitted('change')).toEqual([['am_1', 'approve', ['dg-am']], ['am_1', 'deny']])
    h.chat.decideAmendment = vi.fn().mockResolvedValue({})
    const p = await panel([])
    ;(p.vm as any).decideChange('apr_1', 'am_1', 'approve', ['dg-am']); await flushPromises()
    expect(h.chat.decideAmendment.mock.calls[0].slice(1)).toEqual(['apr_1', 'am_1', { surface: 'console', decision: 'approve', shown: ['dg-am'] }])
    ;(p.vm as any).decideChange('apr_1', 'am_1', 'deny'); await flushPromises()
    expect(h.chat.decideAmendment.mock.calls[1][3]).toEqual({ surface: 'console', decision: 'deny' })
  })

  it('a change with no facts is accepted as before', async () => {
    const w = steps([step(1, { amendments: [{ ...change(undefined, undefined), facts_digest: 'dg-am' }] })])
    await q(w, 'aps-accept-1').trigger('click')
    expect(w.emitted('change')).toEqual([['am_1', 'approve']])
  })
})

const step = (n: number, over: Record<string, any> = {}) => ({ step: n, label: `act ${n}`, kind: 'step', production: true,
  artifact_sha256: SHA, state: 'waiting', ...over })
const change = (oldFacts: any, newFacts: any) => ({ id: 'am_1', step: 1, status: 'pending', reason: null, expires_at: null,
  old: { label: 'act 1', artifact_sha256: SHA, act_facts: oldFacts }, new: { label: 'act 1b', artifact_sha256: 'd'.repeat(64), act_facts: newFacts } })
const steps = (list: any[]) => mount(ApprovalPlanSteps, { props: { waits: true, canDecide: true,
  plan: { ordered: true, halted: null, ended_by_asker_at: null, resumes: 0, restore_until: null, steps_read: true, steps: list } } })

describe("a plan's steps", () => {
  it("shows each step's facts, and says a production step states none", () => {
    const w = steps([step(1, { act_facts: facts() }), step(2), step(3, { production: false })])
    expect(q(w, 'aps-facts-1').find('[data-testid="act-facts"]').exists()).toBe(true)
    expect(q(w, 'aps-facts-2').text()).toBe(NONE)
    expect(q(w, 'aps-facts-3').exists()).toBe(false)
    expect(q(w, 'aps-only-steps').exists()).toBe(true)
  })

  it('shows a change with all facts on both sides, the one asked now first', () => {
    const w = steps([step(1, { act_facts: facts(), amendments: [change(facts(), facts({ does: ['Rolls V0691 to EU only'], where: ['eu'] }))] })])
    const sets = q(w, 'aps-sets-1')
    const both = sets.findAll('[data-testid="act-facts"]')
    expect(both).toHaveLength(2)
    expect(sets.text().indexOf('Asked now')).toBeLessThan(sets.text().indexOf('Approved before'))
    expect(q(sets, 'aps-set-now').text()).toContain('act 1b')
    expect(q(sets, 'aps-set-before').text()).toContain('act 1')
    expect(q(w, 'aps-change-1').text()).not.toMatch(/Now: |Instead: /)
    expect(both[0].find('[data-testid="act-where"]').text()).toBe('eu')
    expect(both[1].find('[data-testid="act-where"]').text()).toBe('eu, asia')
    for (const side of both) expect(side.find('[data-testid="act-version"]').text()).toBe('V0690 → V0691')     // unchanged, shown too
    expect(both[0].find('[data-testid="act-version"] .actf-mark').exists()).toBe(false)
    expect(both[0].find('[data-testid="act-where"] .actf-mark').exists()).toBe(true)
    expect(q(w, 'aps-facts-1').exists()).toBe(false)
    expect(q(w, 'aps-accept-1').attributes('disabled')).toBeUndefined()
  })

  it('says so where the act approved before stated none, and keeps the older lines where neither does', () => {
    const w = steps([step(1, { amendments: [change(undefined, facts())] })])
    expect(q(w, 'aps-set-before').text()).toContain(NONE)
    const plain = steps([step(1, { amendments: [change(undefined, undefined)] })])
    expect(q(plain, 'aps-sets-1').exists()).toBe(false)
    expect(plain.text()).toMatch(/Now: act 1/)
    expect(plain.text()).toMatch(/Instead: act 1b/)
  })

  it('cannot accept a change whose facts this page cannot show, and can still refuse it', () => {
    const w = steps([step(1, { amendments: [change(facts(), NEWER)] })])
    expect(w.text()).toContain(OLD_PAGE)
    expect(q(w, 'aps-accept-1').attributes('disabled')).toBeDefined()
    expect(q(w, 'aps-refuse-1').attributes('disabled')).toBeUndefined()
  })
})

const stepUp = (challengeFacts: Record<string, any>) => parseStepUp({ error: 'step_up_required', step_up: { reason: 'chat_approval',
  challenge_id: 'ch_7', challenge_hash: 'ab', ttl_seconds: 120, expires_at: later(), methods: ['device', 'totp'], facts: challengeFacts } })!
const APPROVE = { action: 'chat.approval', decision: 'approve', count: 1, titles: ['Roll'], production_impact: true }

describe("the confirmation dialog", () => {
  const dialog = async (challengeFacts: Record<string, any>) => {
    h.pending.mockResolvedValue({ challenges: [{ id: 'ch_7' }], count: 1 })
    const w = mount(StepUpConfirm, { props: { show: true, canSignHere: true, challenge: stepUp(challengeFacts) },
      global: { stubs: { teleport: true, Icon: true } } })
    await flushPromises()
    return w
  }

  it('shows the facts the challenge carries', async () => {
    const w = await dialog({ ...APPROVE, acts: [{ approval_id: 'a', title: 'Roll', production: true, act_facts: facts() }] })
    expect(q(w, 'challenge-acts').find('[data-testid="act-facts"]').exists()).toBe(true)
  })

  it('says a production act states none', async () => {
    expect(q(await dialog(APPROVE), 'challenge-acts-none').text()).toBe(NONE)
  })

  it('takes no confirmation of facts this page cannot show', async () => {
    const w = await dialog({ ...APPROVE, acts: [{ approval_id: 'a', title: 'Roll', act_facts: NEWER }] })
    expect(q(w, 'challenge-acts-old').text()).toBe(OLD_PAGE)
    expect(q(w, 'act-facts').exists()).toBe(false)
    expect(q(w, 'stepup-sign-here').attributes('disabled')).toBeDefined()
    const input = w.find('input')
    if (input.exists()) await input.setValue('123456')
    if (q(w, 'stepup-code-submit').exists()) expect(q(w, 'stepup-code-submit').attributes('disabled')).toBeDefined()
  })
})

describe("the phone's decision queue", () => {
  const ask = (challengeFacts: any) => ({ id: 'ch-9', mandate_id: null, action_type: 'chat_approval.decide', action_ref: 'apr_1',
    facts: challengeFacts, challenge_hash: 'ab', created_at: new Date(Date.now() - 10_000).toISOString(), expires_at: later(),
    facts_digest: 'd9', posture: 'standard' })
  const phone = async (challengeFacts: any) => {
    h.pending.mockResolvedValue({ challenges: [ask(challengeFacts)] })
    const w = mount(DecisionQueue, { props: { variant: 'phone', signWith: vi.fn() }, ...stubs })
    await flushPromises()
    await new Promise((r) => setTimeout(r, 1100))               // the read floor (0) passes on the queue's next tick
    await flushPromises()
    return w
  }

  it('shows a single act and each step of a plan', async () => {
    const one = await phone({ ...APPROVE, acts: [{ approval_id: 'apr_1', title: 'Roll', act_facts: facts() }] })
    expect(q(one, 'challenge-acts').find('[data-testid="act-facts"]').exists()).toBe(true)
    expect(q(one, 'dq-approve').attributes('disabled')).toBeUndefined()
    const plan = await phone({ ...APPROVE, plan_steps: [
      { approval_id: 'apr_1', step: 1, label: 'one', sha256_tail: '456789abcdef', production: true, act_facts: facts() },
      { approval_id: 'apr_1', step: 2, label: 'two', sha256_tail: '0123456789ab', production: true }] })
    expect(q(plan, 'dq-plan-step-1').find('[data-testid="act-facts"]').exists()).toBe(true)
    expect(q(plan, 'dq-plan-step-2').text()).toContain(NONE)
    expect(plan.findAll('[data-testid="act-facts"]')).toHaveLength(1)                 // the steps state them once, in the list
  })

  it.each([
    ['a single act', { acts: [{ approval_id: 'apr_1', title: 'Roll', act_facts: NEWER }] }],
    ["a plan's step", { plan_steps: [{ approval_id: 'apr_1', step: 1, label: 'one', sha256_tail: '456789abcdef', act_facts: NEWER }] }],
  ])('keeps the button shut on facts it cannot show, of %s', async (_n, more) => {
    const w = await phone({ ...APPROVE, ...more })
    expect(q(w, 'challenge-acts-old').text()).toBe(OLD_PAGE)
    expect(q(w, 'dq-approve').attributes('disabled')).toBeDefined()
  })
})

describe('the record of what was on the phone’s screen', () => {
  const ask = (challengeFacts: any) => ({ id: 'ch-9', mandate_id: null, action_type: 'chat_approval.decide', action_ref: 'apr_1',
    facts: challengeFacts, challenge_hash: 'ab', created_at: new Date(Date.now() - 10_000).toISOString(), expires_at: later(),
    facts_digest: 'd9', posture: 'standard' })
  const phone = async (challengeFacts: any) => {
    h.pending.mockResolvedValue({ challenges: [ask(challengeFacts)] })
    const w = mount(DecisionQueue, { props: { variant: 'phone', signWith: vi.fn() }, ...stubs })
    await flushPromises()
    return w
  }
  /** every text of the acts' component and of the plan's list, one by one */
  const painted = (w: any): string[] => {
    const out: string[] = []
    const walk = (n: Node) => {
      if (n.nodeType === 3 && (n.textContent || '').trim()) out.push((n.textContent || '').trim())
      n.childNodes.forEach(walk)
    }
    for (const sel of ['[data-testid="challenge-acts"]', '.dq-plan-steps', '[data-testid="dq-plan-only"]']) {
      w.findAll(sel).forEach((x: any) => walk(x.element))
    }
    return [...new Set(out)].sort()
  }
  const recorded = (challengeFacts: any) => {
    const lines = buildPresentation(challengeFacts, useI18n().t as any).filter((l) => l.acts)
    return [...new Set(lines.flatMap((l) => [l.label, l.value]).filter(Boolean))].sort()
  }
  const STEP = (step: number, over: Record<string, any> = {}) => ({ approval_id: 'apr_1', step, label: `part ${step}`, kind: 'step',
    production: true, sha256_tail: `0123456789a${step}`, ...over })
  const change = (before: any, now: any) => ({ amendment_id: 'ama_1', step: 2,
    old: { label: 'act 2', sha256_tail: 'aaaaaaaaaaaa', ...(before ? { act_facts: before } : {}) },
    new: { label: 'act 2b', sha256_tail: 'bbbbbbbbbbbb', ...(now ? { act_facts: now } : {}) } })

  it.each([
    ['two single acts, one without facts', { acts: [
      { approval_id: 'apr_1', title: 'Roll one', production: true, act_facts: facts({ starts: '2027-01-04T05:05:00+00:00' }) },
      { approval_id: 'apr_2', title: 'Roll two', production: true, act_facts: null }] }],
    ['a plan with a restore step and a step without facts', { plan_steps: [STEP(1, { act_facts: facts() }), STEP(2, { kind: 'restore' })] }],
    ['a change with parts only one side states', { amendment: change(facts(), facts({ where: [], version: null, does: ['Other'] })) }],
    ['a change that states no facts any more', { amendment: change(facts(), null) }],
    ['a change that states facts for the first time', { amendment: change(null, facts()) }],
    ['a production act that states none', {}],
    ['facts this page cannot show', { plan_steps: [STEP(1, { act_facts: NEWER }), STEP(2, { act_facts: facts() })] }],
  ])('holds every text that is painted, and nothing else: %s', async (_n, more) => {
    const all = { ...APPROVE, ...more }
    const w = await phone(all)
    expect(painted(w).length).toBeGreaterThan(0)
    expect(recorded(all)).toEqual(painted(w))
  })

  it('is what the queue hashes, while its list of lines leaves those lines to their components', async () => {
    const all = { ...APPROVE, acts: [{ approval_id: 'apr_1', title: 'Roll', production: true, act_facts: facts() }] }
    const w = await phone(all)
    const lines = buildPresentation(all, useI18n().t as any)
    // the record goes out after a digest that answers in its own time, so an earlier test's card can still send its own here:
    // wait for this card's record, not for the first call
    const expected = await presentationHash(lines, 'en')
    await vi.waitFor(() => expect(h.ack.mock.calls.map((c) => (c as any[])[1].presentation_hash)).toContain(expected))
    expect(await presentationHash(lines, 'en')).not.toBe(await presentationHash(lines.filter((l) => !l.acts), 'en'))
    expect(q(w, 'dq-lines').text()).not.toContain('Rolls V0691')
    expect(q(w, 'dq-lines').text()).toContain('Roll')
  })

  it('a step whose facts this page cannot show is not said to state none', async () => {
    const w = await phone({ ...APPROVE, plan_steps: [STEP(1, { act_facts: NEWER })] })
    expect(q(w, 'dq-plan-step-1').text()).not.toContain(NONE)
  })
})

