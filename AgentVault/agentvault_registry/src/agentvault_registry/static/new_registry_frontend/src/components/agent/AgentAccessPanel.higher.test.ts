/**
 * V0691 91-GL (DESIGN_91GL section 8): the owner's part of the higher limits an agent can earn. The section shows where the registry
 * lets an agent earn them or where an owner wrote some; it edits the four numbers beside the lower ones, says where the agent stands in
 * the registry's own fields, and takes them away with one button.
 */
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

const h = vi.hoisted(() => ({
  authz: { catalog: vi.fn(), get: vi.fn(), denials: vi.fn(), set: vi.fn() } as Record<string, ReturnType<typeof vi.fn>>,
  deleg: { listGrants: vi.fn(), listCapabilities: vi.fn(), createGrant: vi.fn(), revokeGrant: vi.fn() } as Record<string, ReturnType<typeof vi.fn>>,
}))
vi.mock('@/services/api/agentAuthz', () => ({ agentAuthzApi: h.authz }))
vi.mock('@/services/api/agentDelegation', () => ({ agentDelegationApi: h.deleg }))

import AgentAccessPanel from './AgentAccessPanel.vue'

const A = 'did:theprotocol:agent-a'
const LOWER = { max_per_tx: 5, max_per_day: 50, allowed_currencies: null, counterparty_mode: 'any', counterparty_allow: null,
  require_approval_above: 4, rate_per_hour: null, geo_allow: null }
const HIGHER = { max_per_tx: 20, max_per_day: 100, require_approval_above: 15, after_yes: 10 }
const STANDING = { raised: false, why: 'yes', reason: null, yes: 7, yes_of: 10, largest_yes: 8.4, tests: 2, tests_of: 3, next_test_by: null,
  since: null, max_per_tx: 5, max_per_day: 50, require_approval_above: 4, words: 'Not yet: 7 of 10 yes, 2 of 3 test days.' }
const answer = (spend: Record<string, unknown> | null, extra: Record<string, unknown> = {}) => ({ mode: 'enforce', roles: ['trader'],
  effective_permissions: [], role_grants: [], delegate_enabled: false, spend_policy: spend, ...extra })

async function panel(a: ReturnType<typeof answer>, mode: 'owner' | 'admin' | 'readonly' = 'owner') {
  h.authz.get.mockResolvedValue(a)
  const w = mount(AgentAccessPanel, { props: { agentDid: A, mode }, global: { stubs: { AgentLineageTree: true } } })
  await flushPromises()
  return w
}
async function saved(w: ReturnType<typeof mount>, click = '.aap-actions .aap-btn--primary') {
  h.authz.set.mockResolvedValue(answer(null))
  await w.find(click).trigger('click')
  await flushPromises()
  return h.authz.set.mock.calls[h.authz.set.mock.calls.length - 1][1]
}
const state = (w: ReturnType<typeof mount>) => w.find('[data-testid=aap-higher-state]').text()

describe('the higher limits an agent can earn, on its owner\'s page', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    for (const f of [...Object.values(h.authz), ...Object.values(h.deleg)]) f.mockReset()
    h.authz.catalog.mockResolvedValue({ assignable_roles: ['trader'], mode: 'enforce', all_permissions: [] })
    h.authz.denials.mockResolvedValue({ denials: [], summary: [] })
    h.deleg.listGrants.mockResolvedValue({ grants: [] })
    h.deleg.listCapabilities.mockResolvedValue({ tokens: [], mode: 'enforce' })
  })

  it('stays away where the registry has them off and the owner wrote none, and shows where it has them on', async () => {
    const off = await panel(answer(LOWER, { limit_tests: 'off', higher_limits: null }))
    expect(off.find('[data-testid=aap-higher]').exists()).toBe(false)
    off.unmount()
    const on = await panel(answer(LOWER, { limit_tests: 'on', higher_limits: null }))
    expect(on.find('[data-testid=aap-higher]').text()).toContain('Higher limits it can reach')
    expect(on.find('[data-testid=aap-higher]').text()).toContain('When its last 10 requests got a yes')
    on.unmount()
  })

  it('shows numbers an owner wrote even where the registry switched them off, with the reason', async () => {
    const w = await panel(answer({ ...LOWER, after_test: HIGHER },
      { limit_tests: 'off', higher_limits: { ...STANDING, why: 'off', reason: 'this registry has switched them off' } }))
    expect(state(w)).toBe('Back to the lower limits: this registry has switched them off.')
    expect(w.find('[data-testid=aap-higher-away]').exists()).toBe(true)
    w.unmount()
  })

  it('with no higher numbers written: four empty fields that say not set, no state line, no button', async () => {
    const w = await panel(answer(LOWER, { limit_tests: 'on', higher_limits: null }))
    for (const id of ['tx', 'day', 'ask', 'yes']) {
      const field = w.find(`[data-testid=aap-higher-${id}]`).element as HTMLInputElement
      expect(field.value, id).toBe('')
      expect(field.placeholder, id).toBe('not set')
    }
    expect(w.find('[data-testid=aap-higher-state]').exists()).toBe(false)
    expect(w.find('[data-testid=aap-higher-away]').exists()).toBe(false)
    await w.find('[data-testid=aap-higher-day]').setValue('80')
    expect((await saved(w)).spend_policy.after_test).toEqual({ max_per_tx: null, max_per_day: 80, require_approval_above: null, after_yes: 10 })
    w.unmount()
  })

  it('numbers that ended because the policy was written another way: empty fields, the reason, no button, a save sends none', async () => {
    const w = await panel(answer({ ...LOWER, after_test: null },
      { limit_tests: 'on', higher_limits: { ...STANDING, why: 'changed', reason: 'its limits were changed' } }))
    expect((w.find('[data-testid=aap-higher-tx]').element as HTMLInputElement).value).toBe('')
    expect(state(w)).toBe('Back to the lower limits: its limits were changed.')
    expect(w.find('[data-testid=aap-higher-away]').exists()).toBe(false)
    expect((await saved(w)).spend_policy.after_test).toBeNull()
    w.unmount()
  })

  it('without "Require approval above" the higher numbers cannot be typed, and the page says why', async () => {
    const w = await panel(answer({ ...LOWER, require_approval_above: null }, { limit_tests: 'on' }))
    expect(w.find('[data-testid=aap-higher-needs-ask]').exists()).toBe(true)
    expect((w.find('[data-testid=aap-higher-tx]').element as HTMLInputElement).disabled).toBe(true)
    await w.findAll('input.aap-in[type="number"]').find((i) => i.attributes('placeholder') === 'none')!.setValue('4')
    expect((w.find('[data-testid=aap-higher-tx]').element as HTMLInputElement).disabled).toBe(false)
    expect(w.find('[data-testid=aap-higher-needs-ask]').exists()).toBe(false)
    w.unmount()
  })

  it('Save sends the numbers as typed, with the yes it needs; none typed sends none', async () => {
    const w = await panel(answer(LOWER, { limit_tests: 'on' }))
    await w.find('[data-testid=aap-higher-tx]').setValue('25')
    await w.find('[data-testid=aap-higher-ask]').setValue('12.5')
    await w.find('[data-testid=aap-higher-yes]').setValue('20')
    expect(w.find('[data-testid=aap-higher]').text()).toContain('When its last 20 requests got a yes')
    expect((await saved(w)).spend_policy.after_test).toEqual({ max_per_tx: 25, max_per_day: null, require_approval_above: 12.5, after_yes: 20 })
    w.unmount()
    const none = await panel(answer(LOWER, { limit_tests: 'on' }))
    expect((await saved(none)).spend_policy.after_test).toBeNull()
    none.unmount()
  })

  it('the button takes them away: Save goes out with none', async () => {
    const w = await panel(answer({ ...LOWER, after_test: HIGHER }, { limit_tests: 'on', higher_limits: STANDING }))
    expect((w.find('[data-testid=aap-higher-tx]').element as HTMLInputElement).value).toBe('20')
    const body = await saved(w, '[data-testid=aap-higher-away]')
    expect(body.spend_policy.after_test).toBeNull()
    expect(body.spend_policy.max_per_tx).toBe(5)
    w.unmount()
  })

  it('the button takes away only the higher numbers: a number typed and not saved stays in the form and is not sent', async () => {
    const w = await panel(answer({ ...LOWER, after_test: HIGHER }, { limit_tests: 'on', higher_limits: STANDING }))
    const tx = w.findAll('.aap-field').find(f => f.text().startsWith('Max per transaction'))!.find('input')
    await tx.setValue('99')
    h.authz.set.mockResolvedValue(answer(LOWER, { limit_tests: 'on', higher_limits: { ...STANDING, why: 'changed' } }))
    await w.find('[data-testid=aap-higher-away]').trigger('click')
    await flushPromises()
    const body = h.authz.set.mock.calls[h.authz.set.mock.calls.length - 1][1]
    expect(body.spend_policy).toEqual({ ...LOWER, after_test: null })
    expect(body).not.toHaveProperty('roles')
    expect((tx.element as HTMLInputElement).value).toBe('99')
    expect(w.find('[data-testid=aap-higher-away]').exists()).toBe(false)
    expect((w.find('[data-testid=aap-higher-tx]').element as HTMLInputElement).value).toBe('')
    w.unmount()
  })

  it.each([
    [STANDING, 'Not yet: 7 of 10 yes, 2 of 3 test days.'],
    [{ ...STANDING, raised: true, why: null, since: '2027-01-03T08:00:00Z', next_test_by: '2027-02-02T08:00:00Z' }, /^The higher limits hold since .+3.+\. Next test by .+2.+\.$/],
    [{ ...STANDING, raised: true, why: null }, 'The higher limits hold.'],
    [{ ...STANDING, why: 'no', since: '2027-01-12T08:00:00Z' }, /^Back to the lower limits since .+12.+: a person said no to a payment\.$/],
    [{ ...STANDING, why: 'fingerprint' }, 'Back to the lower limits: it has a new secret, key or address.'],
  ])('says where the agent stands from the registry\'s fields (%#)', async (standing, said) => {
    const w = await panel(answer({ ...LOWER, after_test: HIGHER }, { limit_tests: 'on', higher_limits: standing }))
    if (typeof said === 'string') expect(state(w)).toBe(said)
    else expect(state(w)).toMatch(said)
    expect(w.find('[data-testid=aap-higher-state]').classes('aap-higher-state--up')).toBe(!!standing.raised)
    w.unmount()
  })

  it('a reader sees the numbers and the state, and can change nothing', async () => {
    const w = await panel(answer({ ...LOWER, after_test: HIGHER }, { limit_tests: 'on', higher_limits: STANDING }), 'readonly')
    expect((w.find('[data-testid=aap-higher-tx]').element as HTMLInputElement).disabled).toBe(true)
    expect(w.find('[data-testid=aap-higher-away]').exists()).toBe(false)
    expect(state(w)).toContain('7 of 10')
    w.unmount()
  })

  it('the two notices are named and described in every language (91-GL)', () => {
    const dir = resolve(__dirname, '../../i18n/locales')
    const en = JSON.parse(readFileSync(resolve(dir, 'en.json'), 'utf-8')).notifCatalog
    for (const lang of ['de', 'es', 'fr', 'pt', 'ru', 'ko', 'ja', 'zh']) {
      const got = JSON.parse(readFileSync(resolve(dir, `${lang}.json`), 'utf-8')).notifCatalog
      for (const key of ['security_agent_limits_raised', 'security_agent_limits_lowered'])
        for (const part of ['label', 'desc']) {
          expect(en[key][part], `en ${key}.${part}`).toBeTruthy()
          expect(got[key]?.[part], `${lang} ${key}.${part}`).toBeTruthy()
          expect(got[key][part], `${lang} ${key}.${part} is translated`).not.toBe(en[key][part])
        }
    }
  })

  it('every word of the section stands in every language, with the same placeholders', () => {
    const dir = resolve(__dirname, '../../i18n/locales')
    const en = JSON.parse(readFileSync(resolve(dir, 'en.json'), 'utf-8')).agentAccess.higher
    const flat = (o: Record<string, unknown>, p = ''): Record<string, string> => Object.entries(o).reduce((acc, [k, v]) =>
      typeof v === 'string' ? { ...acc, [p + k]: v } : { ...acc, ...flat(v as Record<string, unknown>, `${p}${k}.`) }, {})
    const want = flat(en)
    const src = readFileSync(resolve(__dirname, 'AgentAccessPanel.vue'), 'utf-8')
    for (const key of src.match(/agentAccess\.higher\.[\w.]+/g) || []) expect(want, key).toHaveProperty(key.replace('agentAccess.higher.', ''))
    for (const lang of ['de', 'es', 'fr', 'pt', 'ru', 'ko', 'ja', 'zh']) {
      const got = flat(JSON.parse(readFileSync(resolve(dir, `${lang}.json`), 'utf-8')).agentAccess.higher)
      expect(Object.keys(got).sort(), lang).toEqual(Object.keys(want).sort())
      for (const [k, v] of Object.entries(want)) {
        expect((got[k].match(/\{\w+\}/g) || []).sort(), `${lang} ${k}`).toEqual((v.match(/\{\w+\}/g) || []).sort())
        expect(got[k], `${lang} ${k} is translated`).not.toBe(v)
      }
    }
  })
})
