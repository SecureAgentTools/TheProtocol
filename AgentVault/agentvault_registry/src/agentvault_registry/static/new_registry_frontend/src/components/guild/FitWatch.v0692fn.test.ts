import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

const api = vi.hoisted(() => ({ fitWatch: vi.fn(), setFitWatch: vi.fn() }))
vi.mock('@/services/api/guild', () => ({ guildApi: api }))

import FitWatch from './FitWatch.vue'
import { useAuthStore } from '@/stores/auth'

const DID = 'did:theprotocol:a1'
const state = (over: Record<string, unknown> = {}) => ({ agent: DID, on: false, offer: false, min_amount: null, ...over })
const show = async (props: Record<string, unknown> = { agent: DID, name: 'Mara' }) => {
  const w = mount(FitWatch, { props })
  await flushPromises()
  return w
}
const box = (w: any) => w.find('[data-testid="fit-watch-on"]')

describe('FitWatch', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    api.fitWatch.mockReset()
    api.setFitWatch.mockReset()
  })

  it('shows the switch as the registry holds it and switches it on', async () => {
    api.fitWatch.mockResolvedValue(state())
    api.setFitWatch.mockResolvedValue(state({ on: true }))
    const w = await show()
    expect(w.text()).toContain('Tell me when a task fits Mara')
    expect(box(w).element.checked).toBe(false)
    expect(w.find('[data-testid="fit-watch-least"]').exists()).toBe(false)
    await box(w).setValue(true)
    await flushPromises()
    expect(api.setFitWatch).toHaveBeenCalledWith(DID, true, null)
    expect(box(w).element.checked).toBe(true)
  })

  it('keeps the least amount, and refuses what is no amount', async () => {
    api.fitWatch.mockResolvedValue(state({ on: true, min_amount: '3' }))
    api.setFitWatch.mockResolvedValue(state({ on: true, min_amount: '12.5' }))
    const w = await show()
    const least = w.find('[data-testid="fit-watch-least"]')
    expect((least.element as HTMLInputElement).value).toBe('3')
    await least.setValue('12,5')
    await flushPromises()
    expect(api.setFitWatch).toHaveBeenLastCalledWith(DID, true, '12.5')
    await least.setValue('abc')
    await flushPromises()
    expect(api.setFitWatch).toHaveBeenCalledTimes(1)
    expect(w.find('[data-testid="fit-watch-error"]').text()).toContain('Write an amount')
  })

  it('leaves the box as the registry holds it after a refusal', async () => {
    api.fitWatch.mockResolvedValue(state())
    api.setFitWatch.mockRejectedValue({ response: { status: 403, data: { detail: 'Only the agent\'s owner can see or change this.' } } })
    const w = await show()
    await box(w).setValue(true)
    await flushPromises()
    expect(box(w).element.checked).toBe(false)
    expect(w.find('[data-testid="fit-watch-error"]').text()).toContain('owner')
  })

  it('draws nothing where the registry does not answer for this agent', async () => {
    api.fitWatch.mockRejectedValue({ response: { status: 403 } })
    expect((await show()).find('[data-testid="fit-watch"]').exists()).toBe(false)
    api.fitWatch.mockResolvedValue({ orders: [] })          // something else than a switch
    expect((await show()).find('[data-testid="fit-watch"]').exists()).toBe(false)
  })

  it('is offered under the first bid only, for the acting agent', async () => {
    const auth = useAuthStore() as any
    auth.activeAgent = { did: DID, name: 'Mara' }
    api.fitWatch.mockResolvedValue(state({ offer: false }))
    expect((await show({ offer: true })).find('[data-testid="fit-watch"]').exists()).toBe(false)
    api.fitWatch.mockResolvedValue(state({ offer: true }))
    api.setFitWatch.mockResolvedValue(state({ on: true }))
    const w = await show({ offer: true })
    expect(api.fitWatch).toHaveBeenLastCalledWith(DID)
    await box(w).setValue(true)
    await flushPromises()
    expect(box(w).element.checked).toBe(true)          // it stays on the page once offered, so the press can be undone
  })

  it('asks nothing while no agent is acting', async () => {
    const w = await show({ offer: true })
    expect(api.fitWatch).not.toHaveBeenCalled()
    expect(w.find('[data-testid="fit-watch"]').exists()).toBe(false)
  })
})
