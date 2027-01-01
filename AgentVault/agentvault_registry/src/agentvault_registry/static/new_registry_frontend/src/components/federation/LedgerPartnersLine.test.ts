/** V0692 92-CN point 6: the line says who the ledger lacks and lost, and offers the act that puts one back. */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises, DOMWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

const get = vi.fn()
const post = vi.fn()
vi.mock('@/services/api/client', () => ({ apiClient: { get: (...a: unknown[]) => get(...a), post: (...a: unknown[]) => post(...a) } }))
const perms = { platform: true }
vi.mock('@/composables/usePermissions', async () => {
  const { computed } = await import('vue')
  return { usePermissions: () => ({ canPlatform: computed(() => perms.platform) }) }
})

import LedgerPartnersLine from './LedgerPartnersLine.vue'

const row = (put_back: string | null, over: Record<string, unknown> = {}) => ({
  teg_id: 'teg-a-neighbour', peer_id: 7, name: 'a-neighbour', at: '2026-12-30T10:00:00+00:00',
  by: 'PeerRegistryDeactivated', heard: true, put_back, ...over,
})
const answer = (over: Record<string, unknown> = {}) => ({ data: { ledger: 'teg-own', holds: [], missing: [], taken_off: [], ...over } })

const render = async () => {
  const w = mount(LedgerPartnersLine, {
    global: { stubs: { 'router-link': { props: ['to'], template: '<a :data-to="to.name"><slot /></a>' }, Icon: true } },
  })
  await flushPromises()
  return w
}

beforeEach(() => {
  setActivePinia(createPinia())
  get.mockReset()
  post.mockReset()
  perms.platform = true
  document.body.innerHTML = ''
})

describe('LedgerPartnersLine', () => {
  it('says nothing when the ledger has everybody and nobody was taken off', async () => {
    get.mockResolvedValue(answer())
    const w = await render()
    expect(get).toHaveBeenCalledWith('/admin/federation/ledger-partners')
    expect(w.find('[data-test="ledger-partners"]').exists()).toBe(false)
  })

  it('names the missing partners', async () => {
    get.mockResolvedValue(answer({ missing: [{ teg_id: 'teg-a', name: 'alpha' }, { teg_id: 'teg-b', name: 'beta' }] }))
    const w = await render()
    expect(w.get('[data-test="lp-missing"]').text()).toContain('alpha, beta')
  })

  it('says so when the ledger cannot be asked, and when the read fails', async () => {
    get.mockResolvedValue(answer({ holds: null, missing: null }))
    expect((await render()).find('[data-test="lp-unasked"]').exists()).toBe(true)
    get.mockRejectedValue(new Error('down'))
    expect((await render()).find('[data-test="lp-failed"]').exists()).toBe(true)
  })

  it('offers each partner the act that puts it back', async () => {
    get.mockResolvedValue(answer({ taken_off: [
      row('reactivate_peer'),
      row('lift_quarantine', { teg_id: 'teg-q', name: 'quarry', by: 'RegistryQuarantined' }),
      row('reinstate_licence', { teg_id: 'teg-l', name: 'lodge', by: 'FederationLicenseSuspended' }),
      row(null, { teg_id: 'teg-x', name: null, by: 'SomethingElse', heard: false }),
    ] }))
    const w = await render()
    const rows = w.findAll('[data-test="lp-taken"]')
    expect(rows.map(r => r.find('strong').text())).toEqual(['a-neighbour', 'quarry', 'lodge', 'teg-x'])
    expect(rows[0].find('[data-test="lp-reactivate"]').exists()).toBe(true)
    expect(rows[1].get('[data-test="lp-lift"]').attributes('data-to')).toBe('consul-compliance-monitor')
    expect(rows[2].get('[data-test="lp-licence"]').attributes('data-to')).toBe('operator-management')
    expect(rows[3].findAll('button, a')).toHaveLength(0)
    expect(rows[3].text()).toContain('has not answered')
  })

  it('names the quarantine act without a link for who may not open that page', async () => {
    perms.platform = false
    get.mockResolvedValue(answer({ taken_off: [row('lift_quarantine', { by: 'RegistryQuarantined' })] }))
    const w = await render()
    expect(w.find('[data-test="lp-lift"]').exists()).toBe(false)
    expect(w.text()).toContain('a platform administrator lifts the quarantine')
  })

  it('reactivates after the question, with a name that is no markup, and reads again', async () => {
    get.mockResolvedValueOnce(answer({ taken_off: [row('reactivate_peer', { name: '<img src=x>' })] })).mockResolvedValue(answer())
    post.mockResolvedValue({ data: {} })
    const w = await render()
    await w.get('[data-test="lp-reactivate"]').trigger('click')
    await flushPromises()
    expect(post).not.toHaveBeenCalled()
    const dialog = document.body.querySelector('.ca-modal') as HTMLElement
    expect(dialog.querySelector('img')).toBeNull()
    expect(dialog.textContent).toContain('<img src=x>')
    const confirm = [...dialog.querySelectorAll('button')].pop() as HTMLElement
    await new DOMWrapper(confirm).trigger('click')
    await flushPromises()
    expect(post).toHaveBeenCalledWith('/admin/federation/peers/7/reactivate')
    expect(w.emitted('changed')).toHaveLength(1)
    expect(w.find('[data-test="ledger-partners"]').exists()).toBe(false)
  })
})
