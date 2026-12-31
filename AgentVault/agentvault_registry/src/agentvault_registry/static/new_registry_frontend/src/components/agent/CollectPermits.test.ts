/**
 * 91-PD: "Services that may collect": what is sent when a service is let collect and when that is taken back, and the words that say
 * what a yes means.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ api: null as any }))
vi.mock('@/services/api/agentAuthz', () => ({ agentAuthzApi: { putCollect: (...a: unknown[]) => h.api.put(...a), endCollect: (...a: unknown[]) => h.api.end(...a) } }))
vi.mock('@/composables/useCurrency', async () => {
  const { ref } = await import('vue')
  return { useCurrency: () => ({ localCurrency: ref('ECU') }) }
})

import CollectPermits from './CollectPermits.vue'

const permit = { service_did: 'did:theprotocol:eu.test:svc-12345678', service_name: 'Scribe', units_per_day: '10', since: '2026-12-28T10:00:00Z', taken_in_24h: '3' }
const show = (over: Record<string, unknown> = {}) => mount(CollectPermits, {
  props: { agentDid: 'did:theprotocol:eu.test:me', permits: [], canEdit: true, on: true, objectMinutes: 1440, ...over },
})

beforeEach(() => {
  h.api = { put: vi.fn(async () => ({ collect_permits: [permit] })), end: vi.fn(async () => ({ collect_permits: [], refused: 2, being_sent: 1 })) }
})

describe('91-PD: services that may collect', () => {
  it('says what a yes means, with the time and the sum typed', async () => {
    const w = show({ objectMinutes: 2880 })
    expect(w.text()).toContain('if nobody paid or refused within 48 hours')
    expect(w.text()).toContain('No service may collect from this agent.')
    await w.find('[data-testid="cp-per-day"]').setValue('5')
    expect(w.find('[data-testid="cp-nobody-looks"]').text()).toContain('At most 5 ECU for the work it takes up in one day.')
    expect(w.find('[data-testid="cp-nobody-looks"]').text()).toContain('also paid for work that was not good')
  })

  it('lets a service collect only with its identifier and a sum above zero', async () => {
    const w = show()
    const allow = () => w.find('[data-testid="cp-allow"]')
    await w.find('[data-testid="cp-service"]').setValue('not-a-did')
    await w.find('[data-testid="cp-per-day"]').setValue('5')
    expect(allow().attributes('disabled')).toBeDefined()
    await w.find('[data-testid="cp-service"]').setValue(' did:theprotocol:eu.test:svc-12345678 ')
    await w.find('[data-testid="cp-form"]').trigger('submit')
    await flushPromises()
    expect(h.api.put).toHaveBeenCalledWith('did:theprotocol:eu.test:me', 'did:theprotocol:eu.test:svc-12345678', '5')
    expect(w.emitted('update')).toEqual([[[permit]]])
  })

  it('takes a permission back, with what is open only where asked', async () => {
    const w = show({ permits: [permit] })
    expect(w.text()).toContain('Scribe')
    expect(w.text()).toContain('10 ECU a day')
    await w.find('[data-testid="cp-end"]').trigger('click')
    await w.find('[data-testid="cp-refuse-open"]').setValue(true)
    await w.find('[data-testid="cp-end-confirm"]').trigger('click')
    await flushPromises()
    expect(h.api.end).toHaveBeenCalledWith('did:theprotocol:eu.test:me', permit.service_did, true)
    expect(w.find('[data-testid="cp-noted"]').text()).toContain('Will not be paid: 2')
    expect(w.find('[data-testid="cp-noted"]').text()).toContain('Being sent at this moment: 1')
  })

  it('offers no new permission where collecting is off', () => {
    const w = show({ on: false, permits: [permit] })
    expect(w.find('[data-testid="cp-form"]').exists()).toBe(false)
    expect(w.text()).toContain('Collecting is switched off on this registry.')
  })
})
