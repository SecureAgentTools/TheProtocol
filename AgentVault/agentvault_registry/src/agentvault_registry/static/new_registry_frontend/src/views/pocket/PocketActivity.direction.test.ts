/**
 * V0684 84-PB (B4): Pocket's Activity showed "Transfer 999.7" with no sign or unit, and a ledger id or a UUID as the second
 * line. A row now says which way it moved from the acting agent's side (else yours), in what unit, and who the other party
 * is; a bare id is never printed.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { computed, ref } from 'vue'
import { balanceMove, partyName, type Viewer } from '@/services/activityRows'

const h = vi.hoisted(() => ({ get: vi.fn(), acting: { value: 'did:theprotocol:alpha-1111111111111111111111' } }))
const ALPHA = 'did:theprotocol:alpha-1111111111111111111111'
const BETA = 'did:theprotocol:beta-22222222222222222222222'
const OUTSIDE = 'did:theprotocol:sandbox-b-9f3e2d1c-7a6b-4c5d-9e8f-0a1b2c3dc8e3'

vi.mock('@/services/api/client', () => ({ apiClient: { get: (...a: unknown[]) => h.get(...a) } }))
vi.mock('@/composables/usePocketAgent', () => ({
  usePocketAgent: () => ({
    credAgents: computed(() => [{ did: 'did:theprotocol:alpha-1111111111111111111111', name: 'Alpha' }]),
    myAgents: computed(() => [{ did: 'did:theprotocol:alpha-1111111111111111111111', name: 'Alpha' }, { did: 'did:theprotocol:beta-22222222222222222222222', name: 'Beta' }]),
    actingDid: computed(() => h.acting.value),
  }),
}))
vi.mock('@/composables/useLedgerStream', () => ({
  useLedgerStream: () => ({ anyConnected: ref(false), totalEvents: ref(0), droppedForRender: ref(0), onVerbs: () => () => {} }),
}))
vi.mock('@/composables/usePullToRefresh', () => ({
  usePullToRefresh: () => ({ ptrH: ref(0), ptrArmed: ref(false), onTouchStart() {}, onTouchMove() {}, onTouchEnd() {} }),
}))
vi.mock('@/composables/useCurrency', () => ({ useCurrency: () => ({ amount: (v: unknown) => Number(v).toFixed(2), localCurrency: ref('SBXA') }) }))
vi.mock('@/services/appLocale', () => ({ appLocale: () => 'en' }))
vi.mock('@/composables/useI18n', () => ({
  useI18n: () => {
    const fill = (k: string, f?: unknown, p?: Record<string, unknown>) =>
      (typeof f === 'string' ? f : k).replace(/\{(\w+)\}/g, (_, key) => String((p || {})[key] ?? ''))
    return { t: fill, tp: fill }
  },
}))

import PocketActivity from './PocketActivity.vue'

let n = 0
const ev = (event_type: string, data: Record<string, unknown>, aggregate_id = ALPHA) =>
  ({ id: `e${++n}`, event_type, data, aggregate_id, timestamp: new Date(Date.UTC(2026, 11, 11, 10, 0, n)).toISOString() })

async function activity(events: unknown[]) {
  h.get.mockResolvedValue({ data: { events, sampled_window: 200 } })
  const w = mount(PocketActivity, { global: { stubs: { Icon: true } } })
  for (let i = 0; i < 4; i++) await flushPromises()
  return w
}
/** each row as [label, second line, amount], newest first */
const rows = (w: Awaited<ReturnType<typeof activity>>) => w.findAll('.pv-day:not(.pv-live) .pv-row').map((r) => [
  r.get('.pv-label').text(),
  r.get('.pv-sub').text().split('·').slice(1).join('·').trim(),
  r.find('.pv-amt').exists() ? r.get('.pv-amt').text().replace(/\s+/g, ' ') : '',
])

beforeEach(() => { h.get.mockReset(); h.acting.value = ALPHA })

describe('Activity says which way a transfer went, in what unit, and who with', () => {
  const OUT_SHORT = 'did:theprotoco…c8e3'

  it('signs from the acting agent\'s side, names the other party, and adds the unit', async () => {
    const w = await activity([
      ev('TokensTransferred', { from: ALPHA, to: OUTSIDE, amount: '999.7' }),
      ev('TokensTransferred', { from: OUTSIDE, to: ALPHA, amount: '12' }),
      ev('TokensTransferred', { from: ALPHA, to: 'teg:system:fee_collector', amount: '0.3' }),
    ])
    expect(rows(w)).toEqual([
      ['Transfer', 'To fee collector', '−0.30 SBXA'],
      ['Transfer', `From ${OUT_SHORT}`, '+12.00 SBXA'],
      ['Transfer', `To ${OUT_SHORT}`, '−999.70 SBXA'],
    ])
  })

  it('between two agents of yours, takes the acting one\'s side', async () => {
    const send = ev('TokensTransferred', { from: ALPHA, to: BETA, amount: '5' })
    let w = await activity([send])
    expect(rows(w)).toEqual([['Transfer', 'To Beta', '−5.00 SBXA']])
    h.acting.value = BETA
    w = await activity([send])
    expect(rows(w)).toEqual([['Transfer', 'From Alpha', '+5.00 SBXA']])
    h.acting.value = ''
    w = await activity([send])
    expect(rows(w)).toEqual([['Transfer', 'Alpha to Beta', '5.00 SBXA']])
  })

  it('signs by which agent is yours when none is acting', async () => {
    h.acting.value = ''
    const w = await activity([
      ev('TokensTransferred', { from: OUTSIDE, to: BETA, amount: '2' }),
      ev('TokensTransferred', { from: BETA, to: OUTSIDE, amount: '3' }),
    ])
    expect(rows(w)).toEqual([['Transfer', `To ${OUT_SHORT}`, '−3.00 SBXA'], ['Transfer', `From ${OUT_SHORT}`, '+2.00 SBXA']])
  })

  it('shows a balance change from the entry of yours, with who it was with and its own unit', async () => {
    const w = await activity([
      ev('LedgerBalanceChanged', {
        txid: 935761, kind: 'transfer', unit: 'ECU',
        entries: [
          { agent_did: ALPHA, delta_liquid: '-1000', delta_staked: '0' },
          { agent_did: OUTSIDE, delta_liquid: '999.7', delta_staked: '0' },
          { agent_did: 'teg:system:fee_collector', delta_liquid: '0.3', delta_staked: '0' },
        ],
      }, 'ledger-tx-teg-935761'),
    ])
    expect(rows(w)).toEqual([['Balance change', `To ${OUT_SHORT}`, '−1000.00 ECU']])
    expect(w.text()).not.toContain('ledger-tx')
  })

  it('names the agent where an id stood, and prints no bare UUID or ledger id', async () => {
    const org = 'd3c8df1c-3061-4a5e-9d8e-0d5b2c5617f4'
    const w = await activity([
      ev('OrganizationAgentAssigned', { organization_id: org, agent_did: BETA }, org),
      ev('SomethingElse', { old_status: 'active', new_status: 'revoked', from: 'active', to: 'revoked' }, org),
    ])
    expect(rows(w)).toEqual([['Something Else', '', ''], ['Organization Agent Assigned', 'Beta', '']])
    expect(w.text()).not.toContain('d3c8df1c')
  })
})

describe('a balance change that moves value into or out of a lock', () => {
  const v: Viewer = { acting: ALPHA, mine: new Set([ALPHA, BETA]), nameOf: () => undefined, wallet: 'developer wallet' }

  it('is shown by what left, or came back to, the spendable side', () => {
    expect(balanceMove([{ agent_did: ALPHA, delta_liquid: '-100', delta_staked: '100' }], v))
      .toMatchObject({ amount: '100', side: 'out', self: ALPHA })
    expect(balanceMove([{ agent_did: ALPHA, delta_liquid: '40', delta_staked: '-40' }], v))
      .toMatchObject({ amount: '40', side: 'in' })
  })

  it('has no direction when it only moved between your agents, and is nothing when none is yours', () => {
    const between = [{ agent_did: ALPHA, delta_liquid: '-7' }, { agent_did: BETA, delta_liquid: '7' }]
    expect(balanceMove(between, { ...v, acting: '' })).toMatchObject({ amount: '7', side: 'neutral', between: true })
    expect(balanceMove(between, v)).toMatchObject({ amount: '7', side: 'out', other: BETA })
    expect(balanceMove([{ agent_did: OUTSIDE, delta_liquid: '1' }], v)).toBeNull()
  })

  it('never names a developer wallet\'s email', () => {
    expect(partyName('did:theprotocol:someone_at_example.com', v)).toBe('developer wallet')
  })
})
