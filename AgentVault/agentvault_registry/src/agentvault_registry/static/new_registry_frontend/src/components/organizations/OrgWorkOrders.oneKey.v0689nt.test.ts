/**
 * V0689 89-NT: the post form of an organization's work orders uses one key per filled form. The bounty is escrowed from the organization's
 * treasury, so after a lost answer the same press comes again under the same key and counts once; a changed form, or a form the server
 * refused, gets a new key. And the form can be posted at all: its number field hands the model a number.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { AxiosError } from 'axios'

const h = vi.hoisted(() => ({
  org: { listOrgWorkOrders: vi.fn(), postOrgWorkOrder: vi.fn() } as Record<string, ReturnType<typeof vi.fn>>,
  guild: { detail: vi.fn() } as Record<string, ReturnType<typeof vi.fn>>,
}))
vi.mock('@/services/api/organizationService', () => ({ organizationService: h.org }))
vi.mock('@/services/api/guild', () => ({ guildApi: h.guild }))

import OrgWorkOrders from './OrgWorkOrders.vue'

const lost = () => new AxiosError('Network Error', 'ERR_NETWORK')
const refused = (status: number, detail: string) => Object.assign(new AxiosError(detail), { response: { status, data: { detail } } })
const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)

async function filled(bounty = '5') {
  const w = mount(OrgWorkOrders, { props: { orgId: 'org-1', canManage: true } })
  await flushPromises()
  await tid(w, 'owo-post-door').trigger('click')
  await w.find('[data-testid="owo-form"] input[type="text"]').setValue('Index the ledger')
  await tid(w, 'owo-bounty').setValue(bounty)
  return w
}
const press = async (w: any) => { await tid(w, 'owo-submit').trigger('click'); await flushPromises() }
const keys = () => h.org.postOrgWorkOrder.mock.calls.map((c: any[]) => c[2])

describe('one key per filled form: posting work', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    h.org.listOrgWorkOrders.mockReset().mockResolvedValue({ orders: [] })
    h.org.postOrgWorkOrder.mockReset()
  })

  it('posts the typed bounty as text', async () => {
    h.org.postOrgWorkOrder.mockResolvedValue({ ok: true })
    const w = await filled('12.5'); await press(w)
    expect(h.org.postOrgWorkOrder).toHaveBeenCalledTimes(1)
    expect(h.org.postOrgWorkOrder.mock.calls[0][1]).toEqual({ title: 'Index the ledger', bounty: '12.5' })
  })

  it('after a lost answer the same press comes again under the same key, and the page says it is not known', async () => {
    h.org.postOrgWorkOrder.mockRejectedValueOnce(lost()).mockResolvedValue({ ok: true })
    const w = await filled()
    await press(w)
    expect(tid(w, 'owo-post-err').text()).toContain('Not known yet. Do not post it again another way.')
    await press(w)
    expect(keys()).toHaveLength(2)
    expect(keys()[1]).toBe(keys()[0])
    // once answered, the same content posted again is a new order with a new key
    await tid(w, 'owo-post-door').trigger('click')
    await w.find('[data-testid="owo-form"] input[type="text"]').setValue('Index the ledger')
    await tid(w, 'owo-bounty').setValue('5')
    await press(w)
    expect(keys()[2]).not.toBe(keys()[1])
  })

  it('a changed form, and a form the server refused, get a new key', async () => {
    h.org.postOrgWorkOrder.mockRejectedValueOnce(lost()).mockRejectedValueOnce(refused(403, 'Over your procurement limit')).mockRejectedValue(lost())
    const w = await filled()
    await press(w)
    await tid(w, 'owo-bounty').setValue('6')
    await press(w)
    expect(keys()[1]).not.toBe(keys()[0])
    expect(tid(w, 'owo-post-err').text()).toBe('Over your procurement limit')
    await press(w)
    expect(keys()[2]).not.toBe(keys()[1])
  })
})
