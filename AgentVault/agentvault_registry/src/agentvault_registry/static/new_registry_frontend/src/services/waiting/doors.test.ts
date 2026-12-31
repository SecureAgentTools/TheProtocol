/**
 * 91-IN: every row leads to a page that exists and has the button for it, on the phone and on the desk. The addresses are
 * resolved against the console's own router, so a renamed or removed route turns this red.
 */
import { describe, expect, it } from 'vitest'
import router from '@/router'
import thread from '@/views/pocket/PocketOurStateThread.vue?raw'
import dashboard from '@/views/OrganizationDashboard.vue?raw'
import earn from '@/views/pocket/PocketEarn.vue?raw'
import disputes from '@/views/Disputes.vue?raw'
import shell from '@/views/pocket/PocketShell.vue?raw'
import phoneNeeds from '@/views/pocket/PocketNeedsYou.vue?raw'
import deskNeeds from '@/views/NeedsYou.vue?raw'
import home from '@/views/pocket/PocketHome.vue?raw'
import { doorOf, needsSomeAgent } from './doors'
import type { WaitingKind, WaitingPage, WaitingRow } from '@/services/api/waiting'

const row = (page: WaitingPage, over: Partial<WaitingRow> & { id_?: string; org?: string | null; ref?: string | null } = {},
             kind: WaitingKind = 'card'): WaitingRow => ({
  id: 'r1', kind, group: 'rest', title: 'x',
  for: { agent_did: 'did:a', agent_name: 'A', org_id: over.org ?? null, org_name: null },
  from: null, amount: null, currency: null, until: null, since: null, says: null, link: null, count: null, to: null,
  opens: { page, id: over.id_ ?? 'i1', act_as: null, org_id: over.org ?? null, ref: over.ref ?? null },
})

const PAGES: WaitingPage[] = ['room', 'order', 'contract', 'spend', 'confirm', 'dispute', 'organization', 'workflow', 'vote',
  'funding', 'attestation', 'staking', 'look']

describe('91-IN: where a row leads', () => {
  it.each(PAGES.flatMap(p => [[p, true] as const, [p, false] as const]))('%s resolves to a real page (phone: %s)', (page, phone) => {
    for (const org of [null, 'o1']) {
      const door = doorOf(row(page, { org }), phone)
      const to = router.resolve(door.to)
      expect(to.matched.length, `${page} ${phone} ${org} -> ${to.fullPath}`).toBeGreaterThan(0)
      expect(to.name, to.fullPath).not.toBe('not-found')
      // a phone that stays in the phone's layout is not told it opens the console, and the other way round
      if (phone) expect(to.fullPath.startsWith('/pocket/')).toBe(!door.console)
      else expect(door.console).toBe(false)
    }
  })

  it('a card opens in its room, scrolled to it', () => {
    const r = row('room', { id_: 'conv1', ref: 'apr_1' })
    expect(router.resolve(doorOf(r, true).to).fullPath).toBe('/pocket/ourchat/conv1?approval=apr_1')
    expect(router.resolve(doorOf(r, false).to).query.approval).toBe('apr_1')
  })

  it("an organization's order is decided on the organization's page, never as one's own agent", () => {
    const door = doorOf(row('order', { id_: 'gwo_1', org: 'o1' }), true)
    expect(door.console).toBe(true)
    expect(router.resolve(door.to).query).toEqual({ org: 'o1', tab: 'treasury', order: 'gwo_1' })
    expect(router.resolve(doorOf(row('order', { id_: 'gwo_1' }), true).to).fullPath).toBe('/pocket/payments?order=gwo_1')
  })

  it("a members' ballot on a code change is cast on its own page; an agent's vote needs an agent", () => {
    expect(router.resolve(doorOf(row('vote', {}, 'code_vote'), false).to).path).toBe('/code-changes')
    expect(needsSomeAgent(row('vote', {}, 'vote'))).toBe(true)
    expect(needsSomeAgent(row('vote', {}, 'code_vote'))).toBe(false)
    expect(needsSomeAgent(row('contract'))).toBe(false)
  })

  it("91-OL2: a look to vote on opens the organization's part Look, in the full console from the phone", () => {
    const desk = doorOf(row('look', { id_: 'ct_1', org: 'o1' }, 'look_vote'), false)
    expect(router.resolve(desk.to).fullPath).toBe('/organization?org=o1&tab=look')
    expect(desk.console).toBe(false)
    expect(doorOf(row('look', { id_: 'ct_1', org: 'o1' }, 'look_vote'), true).console).toBe(true)
    expect(needsSomeAgent(row('look', {}, 'look_vote'))).toBe(false)
  })

  it('a spend request opens its sheet over the list; a confirmation opens where the device signs', () => {
    expect(router.resolve(doorOf(row('spend', { id_: 'spa_1' }), true).to).fullPath).toBe('/pocket/needs-you?spend=spa_1')
    expect(router.resolve(doorOf(row('spend', { id_: 'spa_1' }), false).to).fullPath).toBe('/needs-you?spend=spa_1')
    expect(router.resolve(doorOf(row('confirm', { id_: 'lch_1' }), false).to).fullPath).toBe('/pocket/approvals')
  })

  it('an id cannot leave its place in the address', () => {
    expect(router.resolve(doorOf(row('contract', { id_: '../../admin' }), false).to).fullPath).toContain('%2F')
  })
})

/* every query key a door sends has a reader: the page the door opens or, for what the phone's shell takes before any page, the shell.
   A route that exists says nothing about that. */
const READERS: Record<string, Record<string, string>> = {
  'pocket-ourchat-thread': { approval: thread },
  'desk-ourchat-thread': { approval: thread },
  'organization': { org: dashboard, tab: dashboard, order: dashboard },
  'pocket-earn': { order: earn },
  'disputes': { id: disputes },
  'pocket-needs-you': { dispute: shell, sheet: shell, spend: phoneNeeds },
  'needs-you': { spend: deskNeeds },
  'pocket-home': { sheet: home },
}

describe('91-IN: what a door puts into the address is read where it arrives', () => {
  it('every query key of every door', () => {
    let keys = 0
    for (const page of PAGES) for (const phone of [true, false]) for (const org of [null, 'o1']) for (const kind of ['card', 'code_vote'] as const) {
      const to = router.resolve(doorOf(row(page, { org, ref: 'apr_1' }, kind), phone).to)
      const name = String(to.matched[to.matched.length - 1]?.name || '')
      for (const [key, value] of Object.entries(to.query)) {
        keys++
        const source = READERS[name]?.[key]
        expect(source, `${to.fullPath}: nobody is named who reads "${key}" on "${name}"`).toBeTruthy()
        // read, not merely taken out of the address again
        expect(new RegExp(`(?<!delete )\\b(query\\??\\.|q\\.)${key}\\b`).test(source!), `${to.fullPath}: "${key}" is not read`).toBe(true)
        // a sheet or a tab is picked by its value: that word has to be there too
        if (key === 'sheet' || key === 'tab') expect(source, `${to.fullPath}: "${String(value)}" is not handled`).toContain(`'${String(value)}'`)
      }
    }
    expect(keys).toBeGreaterThan(20)
  })
})
