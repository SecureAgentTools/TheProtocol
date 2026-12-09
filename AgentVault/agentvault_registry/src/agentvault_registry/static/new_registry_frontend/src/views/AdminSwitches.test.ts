/**
 * V0682 82-ST, the switch tree page: it draws the read the way it is meant to be read. A blocked feature names the
 * input that is missing; a feature this registry cannot judge says "cannot tell", never "on"; a text or secret switch
 * shows only whether it is set; the rows any one admin can change are shown as they stand, and a row that was not read
 * says why; what the card states sits beside what works; a failed read says it failed. The page changes nothing.
 * Red on 07f959d32: views/AdminSwitches.vue does not exist.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import fs from 'node:fs'
import path from 'node:path'

const h = vi.hoisted(() => ({ view: vi.fn() }))
vi.mock('@/services/api/switches', () => ({ switchesApi: { view: (...a: unknown[]) => h.view(...a) } }))

import AdminSwitches from './AdminSwitches.vue'

const keeper = {
  name: 'GATEWAY_KEEPER_ENABLED', component: 'registry', type: 'bool', layer: 'env', source: 'set', value: 'true', word: 'on',
  state: 'BLOCKED', decided_by: 'EXCHANGE_PASSPORT_ENABLED', missing: ['EXCHANGE_PASSPORT_ENABLED reads off, not on'],
  warnings: [], needs: [{ need: 'EXCHANGE_PASSPORT_ENABLED=on', ok: false, reason: 'EXCHANGE_PASSPORT_ENABLED reads off, not on' }],
  env_only: false, backfilled: false, tree: 'gateway_keeper', note: 'The gateway float keeper tops up each gateway.',
}
const grants = {
  name: 'AUDIT_GRANTS_MODE', type: 'mode', layer: 'env', source: 'set', value: 'on', word: 'on', state: 'UNKNOWN',
  decided_by: 'opa_audit_policy', missing: ['the sidecar did not answer'], warnings: [], needs: [], env_only: true,
  env_only_reason: 'who may read this frame\'s audit records', backfilled: false, tree: 'audit_grants', stated: 'true', stated_on_card: true,
  posture_key: 'audit_grants_enabled',
}
const voice = {
  name: 'VOICE_INPUT_MODE', type: 'mode', layer: 'env', source: 'default', value: 'off', word: 'off', state: 'OFF',
  decided_by: 'VOICE_INPUT_MODE', missing: [], warnings: [], needs: [], env_only: false, backfilled: false, tree: 'voice',
}
const VIEW = {
  generated_at: '2026-12-05T12:40:00Z',
  role: 'frame',
  states: {},
  parsers: {},
  trees: [
    { id: 'gateway_keeper', title: 'The gateway float keeper', switch: 'GATEWAY_KEEPER_ENABLED', state: 'BLOCKED', missing: keeper.missing, warnings: [], head: keeper,
      inputs: [
        { name: 'EXCHANGE_PASSPORT_ENABLED', layer: 'env', state: 'OFF', source: 'set', value: 'false', word: 'off', need: 'EXCHANGE_PASSPORT_ENABLED=on', when: [], applies: true, shown_beside: false, holds: false, reason: 'EXCHANGE_PASSPORT_ENABLED reads off, not on' },
        { name: 'TEG_API_BASE_URL', layer: 'env', type: 'config', state: 'ON', source: 'set', value: null, need: 'TEG_API_BASE_URL=set', when: [], applies: true, shown_beside: false, holds: true, reason: 'TEG_API_BASE_URL is set' },
        { name: 'db:gateway_float_keeper_config.max_move_per_cycle', layer: 'db', state: 'ON', source: 'row', value: '0', word: '0: unlimited', need: null, when: [], applies: false, shown_beside: true },
      ] },
    { id: 'voice', title: 'Voice input', switch: 'VOICE_INPUT_MODE', state: 'OFF', missing: [], warnings: [], head: voice,
      inputs: [{ name: 'probe:speech_pack', layer: 'probe', state: 'UNKNOWN', reason: 'not read', need: 'probe:speech_pack', when: ['device', 'device+frame'], applies: false, shown_beside: false }] },
    { id: 'audit_grants', title: 'Audit grants', switch: 'AUDIT_GRANTS_MODE', state: 'UNKNOWN', missing: grants.missing, warnings: [], head: grants,
      inputs: [{ name: 'probe:opa_audit_policy', layer: 'probe', state: 'UNKNOWN', reason: 'the sidecar did not answer', need: 'probe:opa_audit_policy', when: ['on'], applies: true, shown_beside: false, holds: null }] },
  ],
  env_only: ['AUDIT_GRANTS_MODE', 'MINT_PROXY_SECRET'],
  database: ['db:peer_registries.auto_slash_enabled'],
  rows: {
    auto_slash: { read: 'ok', who_changes: 'any admin with the federation flag, with no proposal', peers: [
      { peer: 'asia', peer_type: 'frame', status: 'ACTIVE', enabled: true, max_per_request: '50', max_means: null, daily_cap: null, daily_cap_means: 'unset: the per-request ceiling', works: true },
      { peer: 'amsterdam', peer_type: 'cloud_operator', status: 'ACTIVE', enabled: true, max_per_request: '0', max_means: '0: off (nothing is approved automatically)', daily_cap: '0', daily_cap_means: '0: off', works: false },
    ] },
    enforcement_policy: { read: 'ok', version: 1, source: 'factory_default', hash: 'abc', levels: [
      { level: '1', slash_percent: 0, action_types: ['warning'], pause_days: null, admin_review_required: false },
      { level: '3', slash_percent: 25, action_types: ['slash', 'pause'], pause_days: 7, admin_review_required: true },
    ], policy_change_requires_proposal: true, policy_change_requires_proposal_read: 'no code reads it: a change takes effect when an admin saves it', who_changes: 'any admin with the enforcement flag, with no proposal' },
  },
  switches: [
    keeper, grants, voice,
    { name: 'MINT_PROXY_SECRET', type: 'secret', layer: 'env', source: 'set', value: null, word: null, state: 'ON', decided_by: 'MINT_PROXY_SECRET', missing: [], warnings: [], needs: [], env_only: true, env_only_reason: 'it creates money', backfilled: false },
    { name: 'SOME_UNDESCRIBED_FLAG', layer: 'env', source: 'set', value: 'true', word: 'on', state: 'ON', decided_by: 'SOME_UNDESCRIBED_FLAG', missing: [], warnings: ['not described by hand yet'], needs: [], env_only: false, backfilled: true },
    { name: 'db:peer_registries.auto_slash_enabled', type: 'bool', layer: 'db', source: 'per_row', value: 'on for 2 of 2 peer(s); works for 1', word: 'on', state: 'ON', decided_by: 'db:peer_registries.auto_slash_enabled', missing: [], warnings: [], needs: [], env_only: false, backfilled: false },
  ],
  stated_here: { AUDIT_GRANTS_MODE: { value: 'true', via: 'card' }, OPA_ENFORCE: { value: 'true', via: 'card' } },
  summary: { switches: 4, database: 1, config: 900, described: 5, states: {} },
  peers: [
    { peer: 'asia', peer_type: 'frame', read: 'ok', values: { AUDIT_GRANTS_MODE: { value: 'false', via: 'card' }, OPA_ENFORCE: { value: 'true', via: 'card' } } },
    { peer: 'lisbon', peer_type: 'cloud_operator', read: 'ConnectTimeout', values: {} },
  ],
}

async function page() {
  const w = mount(AdminSwitches, { global: { stubs: { Icon: true, RouterLink: true } } })
  for (let i = 0; i < 4; i++) await flushPromises()
  return w
}
const rowOf = (w: ReturnType<typeof mount>, name: string) => w.find(`[data-testid="sw-row-${name}"]`)
const shownRows = (w: ReturnType<typeof mount>) => w.findAll('[data-testid^="sw-row-"]').map((r) => r.attributes('data-testid'))

describe('the switch tree page', () => {
  beforeEach(() => { h.view.mockReset() })

  it('a blocked feature names the missing input; one this registry cannot judge says so, never "on"', async () => {
    h.view.mockResolvedValue(VIEW)
    const w = await page()
    expect(h.view).toHaveBeenCalledWith(true)
    const k = w.find('[data-testid="sw-tree-gateway_keeper"]')
    expect(k.attributes('data-state')).toBe('BLOCKED')
    expect(k.find('[data-testid="sw-tree-state"]').text()).toBe('blocked')
    expect(k.find('[data-testid="sw-tree-missing"]').text()).toContain('EXCHANGE_PASSPORT_ENABLED reads off')
    const passport = k.find('[data-testid="sw-input-gateway_keeper-EXCHANGE_PASSPORT_ENABLED"]')
    expect(passport.attributes('data-status')).toBe('missing')
    expect(k.find('[data-testid="sw-input-gateway_keeper-TEG_API_BASE_URL"]').attributes('data-status')).toBe('holds')
    expect(k.find('[data-testid="sw-input-gateway_keeper-TEG_API_BASE_URL"]').text()).not.toContain('http')
    expect(k.find('[data-testid="sw-input-gateway_keeper-db:gateway_float_keeper_config.max_move_per_cycle"]').attributes('data-status')).toBe('beside')
    const g = w.find('[data-testid="sw-tree-audit_grants"]')
    expect(g.find('[data-testid="sw-tree-state"]').text()).toBe('cannot tell')
    expect(g.find('[data-testid="sw-input-audit_grants-probe:opa_audit_policy"]').attributes('data-status')).toBe('unknown')
    const v = w.find('[data-testid="sw-input-voice-probe:speech_pack"]')
    expect(v.attributes('data-status')).toBe('notNow')
    expect(v.text()).toContain('needed when it reads device, device+frame')
  })

  it('lists what does not work first, hides the undescribed until asked, and narrows by state', async () => {
    h.view.mockResolvedValue(VIEW)
    const w = await page()
    expect(shownRows(w)).toEqual(['sw-row-GATEWAY_KEEPER_ENABLED', 'sw-row-AUDIT_GRANTS_MODE',
      'sw-row-db:peer_registries.auto_slash_enabled', 'sw-row-MINT_PROXY_SECRET', 'sw-row-VOICE_INPUT_MODE'])
    await w.find('[data-testid="sw-scope"]').setValue('all')
    expect(shownRows(w)).toContain('sw-row-SOME_UNDESCRIBED_FLAG')
    await w.find('[data-testid="sw-filter-BLOCKED"]').trigger('click')
    expect(shownRows(w)).toEqual(['sw-row-GATEWAY_KEEPER_ENABLED'])
    await w.find('[data-testid="sw-filter-any"]').trigger('click')
    await w.find('[data-testid="sw-search"]').setValue('secret')
    expect(shownRows(w)).toEqual(['sw-row-MINT_PROXY_SECRET'])
  })

  it('a secret shows only whether it is set; a database switch read per row says how many', async () => {
    h.view.mockResolvedValue(VIEW)
    const w = await page()
    expect(rowOf(w, 'MINT_PROXY_SECRET').find('[data-testid="sw-cell-value"]').text()).toBe('set')
    expect(rowOf(w, 'MINT_PROXY_SECRET').find('[data-testid="sw-tag-env-only"]').exists()).toBe(true)
    expect(rowOf(w, 'db:peer_registries.auto_slash_enabled').find('[data-testid="sw-cell-value"]').text()).toBe('on for 2 of 2 peer(s); works for 1')
    expect(rowOf(w, 'VOICE_INPUT_MODE').find('[data-testid="sw-cell-value"]').text()).toBe('off · unset: the default')
  })

  it('what the card states sits beside what works: stated as set while it cannot be told is not called a gap, blocked is', async () => {
    h.view.mockResolvedValue(VIEW)
    const w = await page()
    const g = rowOf(w, 'AUDIT_GRANTS_MODE').find('[data-testid="sw-cell-stated"]')
    expect(g.text()).toContain('true')
    expect(g.text()).toContain('on the registry card')
    expect(g.find('[data-testid="sw-stated-gap"]').exists()).toBe(false)
    h.view.mockResolvedValue({ ...VIEW, switches: VIEW.switches.map((n) => (n.name === 'AUDIT_GRANTS_MODE' ? { ...n, state: 'BLOCKED' } : n)) })
    await w.find('[data-testid="sw-refresh"]').trigger('click')
    for (let i = 0; i < 4; i++) await flushPromises()
    expect(rowOf(w, 'AUDIT_GRANTS_MODE').find('[data-testid="sw-stated-gap"]').text()).toContain('it does not work here')
  })

  it('a row opens to what it needs and why it is set only in the env file', async () => {
    h.view.mockResolvedValue(VIEW)
    const w = await page()
    await rowOf(w, 'GATEWAY_KEEPER_ENABLED').find('button.sw-expand').trigger('click')
    const d = w.find('[data-testid="sw-detail-GATEWAY_KEEPER_ENABLED"]')
    expect(d.text()).toContain('EXCHANGE_PASSPORT_ENABLED=on')
    expect(d.find('li[data-ok="false"]').exists()).toBe(true)
    await rowOf(w, 'AUDIT_GRANTS_MODE').find('button.sw-expand').trigger('click')
    expect(w.find('[data-testid="sw-detail-AUDIT_GRANTS_MODE"]').text()).toContain("who may read this frame's audit records")
  })

  it('83-ST: a row\'s detail sits in ONE body that keeps to the visible part of the table, inside the table\'s box', async () => {
    h.view.mockResolvedValue(VIEW)
    const w = await page()
    await rowOf(w, 'GATEWAY_KEEPER_ENABLED').find('button.sw-expand').trigger('click')
    const d = w.find('[data-testid="sw-detail-GATEWAY_KEEPER_ENABLED"]')
    const bodies = d.findAll('.sw-detail-body')
    expect(bodies, 'one body per detail').toHaveLength(1)
    expect(bodies[0].find('dl.sw-facts').exists(), 'the facts sit in that body').toBe(true)
    expect(d.find('td').element.children, 'the cell holds nothing else').toHaveLength(1)
    const box = d.element.closest('.sw-table-wrap')
    expect(box, 'the table is inside the box the body measures itself against').not.toBeNull()
    expect(box!.querySelector('table.sw-table--all'), 'the table of every switch carries its own floor class').not.toBeNull()
  })

  it('the rows any one admin can change: each peer as a switch, the policy and which levels wait for review', async () => {
    h.view.mockResolvedValue(VIEW)
    const w = await page()
    const s = w.find('[data-testid="sw-autoslash"]')
    expect(s.find('[data-testid="sw-slash-asia"] .sw-pill').text()).toBe('on')
    expect(s.find('[data-testid="sw-slash-amsterdam"] .sw-pill').text()).toBe('blocked')
    expect(s.find('[data-testid="sw-slash-amsterdam"]').text()).toContain('nothing is approved automatically')
    expect(s.text()).toContain('with no proposal')
    const p = w.find('[data-testid="sw-policy"]')
    expect(p.find('[data-testid="sw-policy-source"]').text()).toContain('the shipped default')
    expect(p.find('[data-testid="sw-level-3"] td[data-review]').attributes('data-review')).toBe('yes')
    expect(p.find('[data-testid="sw-level-1"] td[data-review]').attributes('data-review')).toBe('no')
    expect(p.find('[data-testid="sw-policy-proposal"]').text()).toContain('no code reads it')
  })

  it('a row that was not read says why, never an empty table', async () => {
    h.view.mockResolvedValue({ ...VIEW, rows: { auto_slash: { read: 'not read (OperationalError)', peers: [] }, enforcement_policy: { read: 'not read (OperationalError)' } } })
    const w = await page()
    expect(w.find('[data-testid="sw-autoslash-unread"]').text()).toContain('OperationalError')
    expect(w.find('[data-testid="sw-policy-unread"]').text()).toContain('OperationalError')
    expect(w.find('[data-testid^="sw-slash-"]').exists()).toBe(false)
  })

  it('the other registries: a stated value that differs is marked; a peer that was not read says why', async () => {
    h.view.mockResolvedValue(VIEW)
    const w = await page()
    expect(w.find('[data-testid="sw-stated-AUDIT_GRANTS_MODE"]').attributes('data-differs')).toBe('true')
    expect(w.find('[data-testid="sw-stated-OPA_ENFORCE"]').attributes('data-differs')).toBe('false')
    expect(w.find('[data-testid="sw-peer-unread-lisbon"]').text()).toContain('ConnectTimeout')
  })

  it('a failed read says it failed, never an empty table, and reads again on Try again', async () => {
    h.view.mockRejectedValueOnce(new Error('502'))
    const w = await page()
    expect(w.find('[data-testid="sw-unread"]').exists()).toBe(true)
    expect(w.find('[data-testid="sw-table"]').exists()).toBe(false)
    h.view.mockResolvedValue(VIEW)
    await w.find('[data-testid="read-failed-retry"]').trigger('click')
    for (let i = 0; i < 4; i++) await flushPromises()
    expect(w.find('[data-testid="sw-table"]').exists()).toBe(true)
  })

  it('changes nothing: the page asks one read, and its API module has no write', async () => {
    h.view.mockResolvedValue(VIEW)
    const w = await page()
    const buttons = w.findAll('button').map((b) => b.attributes('data-testid') || b.classes().join(' '))
    expect(buttons.every((b) => /^sw-refresh$|^sw-filter-|sw-expand|read-failed-retry/.test(b))).toBe(true)
    const api = fs.readFileSync(path.resolve(__dirname, '../services/api/switches.ts'), 'utf8')
    expect(api).not.toMatch(/apiClient\.(post|put|patch|delete)\(/)
    expect(api).toMatch(/apiClient\.get\('\/admin\/switches'/)
  })
})
