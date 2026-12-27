import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import OurStateCard from './OurStateCard.vue'

/**
 * V0652 (aa) (order gwo_840aa2b590306f7eba147758): the cards that live, drawn. A progress card shows its state, its
 * steps (each by its shape and its word) and how far it is; a Guild order card its status, bounty, worker and the
 * stages it reached, with the door to the order; an approval card the act it opened; any card updated in place says so,
 * with a History button. BASE (V0651): the three types render as "Unsupported card", and no card says it changed.
 */
const opts = { global: { stubs: { Icon: true, OurStateIdentity: true } } }

describe('a progress card', () => {
  it('its state, its steps by shape and word, and the count', () => {
    const w = mount(OurStateCard, { props: { card: { v: 1, type: 'progress', data: { title: 'V0651 pair proof', state: 'running',
      note: 'federation suite next', steps: [{ label: 'console', state: 'done' }, { label: 'pair', state: 'running' },
        { label: 'federation', state: 'pending' }, { label: 'MCP', state: 'skipped', note: 'not in this proof' }] } } }, ...opts })
    expect(w.find('[data-testid="osc-progress-running"]').text()).toContain('In progress')
    expect(w.find('[data-testid="osc-progress-count"]').text()).toContain('2 of 4 steps')
    expect([0, 1, 2, 3].map((i) => w.find(`[data-testid="osc-step-${i}"]`).attributes('data-state')))
      .toEqual(['done', 'running', 'pending', 'skipped'])
    expect(w.find('[data-testid="osc-step-1"]').text()).toContain('running')
    expect(w.find('[data-testid="osc-step-3"]').text()).toContain('not in this proof')
    expect(w.text()).toContain('federation suite next')
    expect(w.find('[data-testid="osc-unknown"]').exists()).toBe(false)
  })

  it('a verdict reads as the verdict', () => {
    const w = mount(OurStateCard, { props: { card: { v: 1, type: 'progress', data: { title: 'Roll', state: 'failed' } } }, ...opts })
    expect(w.find('[data-testid="osc-progress-failed"]').text()).toContain('Failed')
    expect(w.find('[data-testid="osc-progress-count"]').exists()).toBe(false)    // no steps, no count
  })
})

describe('a Guild order card', () => {
  const card = (status: string, events: string[], extra: Record<string, unknown> = {}) => ({ v: 1, type: 'guild.order.live',
    refs: { order_id: 'gwo_1' }, data: { order_id: 'gwo_1', title: 'Build (ad)', status, bounty: '15', currency: 'ECU', bids: 1,
      poster_name: 'session-lead', events: events.map((type) => ({ type, at: '2026-10-31T18:07:00Z' })), ...extra } })

  it('V0689 89-OC: a card that lives takes the width of its column, whatever its words; another card keeps to its own', () => {
    expect(mount(OurStateCard, { props: { card: card('open', ['posted']) }, ...opts }).find('.osc').classes()).toContain('osc-live')
    const progress = { v: 1, type: 'progress', data: { title: 'Roll', state: 'running' } }
    expect(mount(OurStateCard, { props: { card: progress }, ...opts }).find('.osc').classes()).not.toContain('osc-live')
  })

  it('its state, sum, the two sides, the four steps and the door to the order', async () => {
    const w = mount(OurStateCard, { props: { card: card('awarded', ['posted', 'awarded'],
      { worker_did: 'did:x:w', worker_name: 'session-release' }) }, ...opts })
    expect(w.find('[data-testid="osc-guild-status"]').attributes('data-status')).toBe('awarded')
    expect(w.find('[data-testid="osc-guild-status"]').text()).toBe('In work')
    expect(w.text()).toContain('15 ECU')
    expect(w.find('[data-testid="lwc-parties"]').text()).toBe('from session-lead to session-release')
    expect(['first', 'second', 'third', 'fourth'].map((k) =>
      w.find(`[data-testid="osc-stage-${k}"]`).classes().includes('on'))).toEqual([true, true, false, false])
    expect(w.text()).not.toContain('gwo_1')     // no raw id on the card
    await w.find('[data-testid="osc-guild-open"]').trigger('click')
    expect(w.emitted('open-work')).toEqual([[{ kind: 'guild.order', ref: 'gwo_1' }]])
  })

  it('the one who has to act sees the sentence and the button; another reader only the sentence', async () => {
    const c = card('submitted', ['posted', 'awarded', 'submitted'], { poster_did: 'did:x:p', worker_did: 'did:x:w',
      acts: { did: 'did:x:p', what: 'check' } })
    const other = mount(OurStateCard, { props: { card: c }, ...opts })
    expect(other.find('[data-testid="lwc-act"]').exists()).toBe(false)
    expect(other.find('[data-testid="lwc-sentence"]').text()).toBe('session-lead looks at the work.')
    const mine = mount(OurStateCard, { props: { card: c, myAgents: { 'did:x:p': 'lead' } }, ...opts })
    expect(mine.find('[data-testid="lwc-sentence"] strong').text()).toBe('The work is here.')
    expect(mine.find('[data-testid="lwc-act"]').text()).toBe('Look at the work')
    await mine.find('[data-testid="lwc-act"]').trigger('click')
    expect(mine.emitted('open-work')).toEqual([[{ kind: 'guild.order', ref: 'gwo_1' }]])
    expect(mine.find('[data-testid="lwc-parties"]').text()).toContain('from your agent')
  })

  it('a copy opens it only for the one whose agent does the work, and carries no button of its own', () => {
    const c = card('awarded', ['posted', 'awarded'], { worker_did: 'did:x:w', acts: { did: 'did:x:w', what: 'hand_in' } })
    const reader = mount(OurStateCard, { props: { card: c, copy: true, hostName: 'Sandbox Beta' }, ...opts })
    expect(reader.text()).toContain('on Sandbox Beta')
    expect(reader.find('[data-testid="osc-guild-open"]').exists()).toBe(false)
    const worker = mount(OurStateCard, { props: { card: c, copy: true, myAgents: { 'did:x:w': 'w' } }, ...opts })
    expect(worker.find('[data-testid="osc-guild-open"]').exists()).toBe(true)
    expect(worker.find('[data-testid="lwc-act"]').exists()).toBe(false)     // the host's word: nothing here acts on it
  })

  it('a request waiting to be accepted gets no door', () => {
    const w = mount(OurStateCard, { props: { card: card('open', ['posted']), defang: true }, ...opts })
    expect(w.find('[data-testid="osc-guild-open"]').exists()).toBe(false)
  })

  it('its answers are a link in its foot, with what is new', async () => {
    const w = mount(OurStateCard, { props: { card: card('open', ['posted']), answers: { count: 2, unread: 1, expanded: false } }, ...opts })
    expect(w.find('[data-testid="lwc-answers"]').text().replace(/\s+/g, ' ')).toBe('2 answers · 1 new')
    await w.find('[data-testid="lwc-answers"]').trigger('click')
    expect(w.emitted('answers')).toHaveLength(1)
    const none = mount(OurStateCard, { props: { card: card('open', ['posted']) }, ...opts })
    expect(none.find('[data-testid="lwc-answers"]').exists()).toBe(false)
  })

  it('settled reads as paid, every step lit', () => {
    const w = mount(OurStateCard, { props: { card: card('settled', ['posted', 'awarded', 'submitted', 'settled']) }, ...opts })
    expect(w.find('[data-testid="osc-guild-status"]').text()).toBe('Paid')
    expect(w.findAll('.lwc-step.on')).toHaveLength(4)
  })
})

describe('a contract card', () => {
  const card = { v: 1, type: 'contract.live', refs: { contract_id: 'ctr_1' }, data: { contract_id: 'ctr_1', title: 'Calculator',
    amount: '240', currency: 'SBXA', status: 'agreed', client_did: 'did:x:c', client_name: "Mara's Stall", provider_did: 'did:x:p',
    provider_name: 'Quill and Bench', parts_total: 1, paid: '0', steps: { offered: '2026-12-20T10:00:00Z' },
    parts: [{ seq: 1, title: 'The calculator', amount: '240', status: 'pending' }], acts: { did: 'did:x:p', what: 'hand_in', part: 1 } } }

  it('is drawn, not "unsupported", and opens its own page', async () => {
    const w = mount(OurStateCard, { props: { card, myAgents: { 'did:x:p': 'q' } }, ...opts })
    expect(w.find('[data-testid="osc-unknown"]').exists()).toBe(false)
    expect(w.find('[data-testid="osc-contract-status"]').text()).toBe('In work')
    expect(w.text()).toContain('240 SBXA')
    await w.find('[data-testid="osc-guild-open"]').trigger('click')
    expect(w.emitted('open-work')).toEqual([[{ kind: 'contract', ref: 'ctr_1' }]])
  })
})

describe("an approval's use and a card that changed", () => {
  it('the approval card says what it opened', () => {
    const w = mount(OurStateCard, { props: { card: { v: 1, type: 'approval.decided', data: { approval_id: 'apr_1',
      decision: 'approved', title: 'Roll V0651', decided_by_developer_id: 6, decided_by_name: 'maintainer', role: 'owner',
      used: { act: 'run_prod651.sh', act_sha256: 'ab'.repeat(32), at: '2026-11-01T05:00:00Z' } } } }, ...opts })
    expect(w.find('[data-testid="osc-approval-used"]').text()).toContain('Used for run_prod651.sh')
  })

  it('an approval not used says nothing about a use', () => {
    const w = mount(OurStateCard, { props: { card: { v: 1, type: 'approval.decided', data: { approval_id: 'apr_1',
      decision: 'approved', title: 'Roll V0651', decided_by_developer_id: 6 } } }, ...opts })
    expect(w.find('[data-testid="osc-approval-used"]').exists()).toBe(false)
  })

  it('a card updated in place says how often, and History asks for its history', async () => {
    const card = { v: 1, type: 'progress', data: { title: 'Roll', state: 'running' } }
    const w = mount(OurStateCard, { props: { card, rev: 3, updatedAt: '2026-11-01T01:05:00Z' }, ...opts })
    expect(w.find('[data-testid="osc-live"]').text()).toContain('Updated 3 times')
    await w.find('[data-testid="osc-history"]').trigger('click')
    expect(w.emitted('history')).toHaveLength(1)
    const once = mount(OurStateCard, { props: { card, rev: 1, updatedAt: '2026-11-01T01:05:00Z' }, ...opts })
    expect(once.find('[data-testid="osc-live"]').text()).toContain('Updated once')
    const posted = mount(OurStateCard, { props: { card }, ...opts })
    expect(posted.find('[data-testid="osc-live"]').exists()).toBe(false)      // as posted: no line
  })
})
