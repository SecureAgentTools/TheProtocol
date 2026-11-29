// V0677 77-B3: the Backlog tab's pure rules (sessionlogs2026/DESIGN_2026-11-25_BACKLOG_TAB.md, design 4, part B3).
import { describe, expect, it } from 'vitest'
import { canRaiseHand, decisions, linkGate, pathsFromText, proposalBody, roadmapItems, scopeQuery, tabVisible } from './view'

const item = (over: Record<string, any> = {}) => ({
  id: 'bli_' + '0'.repeat(24), scope: 'protocol', organization: null, line: null, title: 'T', problem: 'P', proof: 'Q', proof_test: null,
  paths: [], kind: 'code', size: 'S', suggested_bounty: null, security_sensitive: false, state: 'proposed', drop_reason: null, proposer: 'Member #1',
  links: { order_id: null, code_change_id: null, released_in: null, shipped_at: null }, hands: 0, my_hand: false, you_decide: false, ...over,
}) as any

describe('the tab appears for a linked, active account on a registry whose backlog answers', () => {
  it('needs all three', () => {
    const linked = { enabled: true, linked: true, state: 'active' } as any
    expect(tabVisible(linked, true)).toBe(true)
    expect(tabVisible(linked, false)).toBe(false)                                   // switched off here
    expect(tabVisible(linked, null)).toBe(false)                                    // not read yet: no tab that may lead nowhere
    expect(tabVisible({ ...linked, state: 'paused' }, true)).toBe(false)
    expect(tabVisible({ ...linked, linked: false, state: null }, true)).toBe(false)
    expect(tabVisible(null, true)).toBe(false)
  })
})

describe('a hand is raised once, on an item still to be taken, by someone who can act', () => {
  it('follows the state, the person and can_act', () => {
    expect(canRaiseHand(item(), true)).toBe(true)
    expect(canRaiseHand(item({ state: 'scheduled' }), true)).toBe(true)
    expect(canRaiseHand(item({ state: 'done' }), true)).toBe(false)
    expect(canRaiseHand(item({ state: 'dropped' }), true)).toBe(false)
    expect(canRaiseHand(item({ my_hand: true }), true)).toBe(false)
    expect(canRaiseHand(item(), false)).toBe(false)                                 // a paused account reads and does not act
  })
})

describe("a decider's acts follow the item's state; nobody else gets one", () => {
  it('accept a proposed item, drop before scheduled, record the release until done', () => {
    expect(decisions(item())).toEqual({ accept: false, drop: false, ship: false, mark: false })
    expect(decisions(item({ you_decide: true }))).toEqual({ accept: true, drop: true, ship: true, mark: true })
    expect(decisions(item({ you_decide: true, state: 'accepted' }))).toEqual({ accept: false, drop: true, ship: true, mark: true })
    expect(decisions(item({ you_decide: true, state: 'scheduled' }))).toEqual({ accept: false, drop: false, ship: true, mark: true })
    expect(decisions(item({ you_decide: true, state: 'done' }))).toEqual({ accept: false, drop: false, ship: false, mark: false })
    expect(decisions(item({ you_decide: true, security_sensitive: true })).mark).toBe(false)
  })
})

describe('the scope switch asks the rail for one backlog', () => {
  it('all, the protocol, or one organization', () => {
    expect(scopeQuery('all')).toEqual({})
    expect(scopeQuery('protocol')).toEqual({ scope: 'protocol' })
    expect(scopeQuery('org_1')).toEqual({ scope: 'organization', organization_id: 'org_1' })
  })
})

describe('the roadmap lists the public backlog only', () => {
  it('never a security-sensitive item, never a dropped one', () => {
    const shown = roadmapItems([item({ id: 'a' }), item({ id: 'b', security_sensitive: true }), item({ id: 'c', state: 'dropped' }), item({ id: 'd', state: 'done' })])
    expect(shown.map((i: any) => i.id)).toEqual(['a', 'd'])
  })
})

describe('the propose form becomes the rail body', () => {
  it('paths one per line, the bounty a plain number or none, the organization only for its scope', () => {
    expect(pathsFromText(' views/A.vue\n\nviews/B.vue , views/A.vue ')).toEqual(['views/A.vue', 'views/B.vue'])
    const base = { scope: 'protocol', organization_id: 'org_1', code_distribution: '', title: ' T ', problem: 'P', proof: 'Q', paths: 'a.vue', kind: 'docs', size: 'M',
      suggested_bounty: '', security_sensitive: false, template_version_id: '' }
    expect(proposalBody(base as any)).toEqual({ ok: true, body: { scope: 'protocol', title: 'T', problem: 'P', proof: 'Q', paths: ['a.vue'], kind: 'docs', size: 'M' } })
    const o = proposalBody({ ...base, scope: 'organization', code_distribution: 'main', suggested_bounty: '40', security_sensitive: true, template_version_id: 'ctpv_abcd1234' } as any)
    expect(o).toEqual({ ok: true, body: { scope: 'organization', organization_id: 'org_1', code_distribution: 'main', title: 'T', problem: 'P', proof: 'Q', paths: ['a.vue'],
      kind: 'docs', size: 'M', suggested_bounty: 40, security_sensitive: true, proof_test: { template_version_id: 'ctpv_abcd1234' } } })
    expect(proposalBody({ ...base, title: '  ' } as any)).toMatchObject({ ok: false, field: 'title' })
    expect(proposalBody({ ...base, suggested_bounty: '-1' } as any)).toMatchObject({ ok: false, field: 'suggested_bounty' })
    expect(proposalBody({ ...base, template_version_id: 'nope' } as any)).toMatchObject({ ok: false, field: 'template_version_id' })
  })
})

describe('linkGate (V0678 Group B): what the page is before it asks the backlog', () => {
  it('no link, or a closed account, is the page\'s state; an active or a paused one reads; an unread link lets the registry decide', () => {
    expect(linkGate({ enabled: true, linked: false, state: null })).toEqual({ code: 'repo_account_required', notOpen: false })
    expect(linkGate({ enabled: false, linked: false, state: null })).toEqual({ code: 'repo_account_required', notOpen: true })
    expect(linkGate({ enabled: true, linked: true, state: 'closed' })).toEqual({ code: 'repo_account_closed', notOpen: false })
    expect(linkGate({ enabled: true, linked: true, state: 'active' })).toBeNull()
    expect(linkGate({ enabled: true, linked: true, state: 'paused' })).toBeNull()
    expect(linkGate(null)).toBeNull()
  })
})
