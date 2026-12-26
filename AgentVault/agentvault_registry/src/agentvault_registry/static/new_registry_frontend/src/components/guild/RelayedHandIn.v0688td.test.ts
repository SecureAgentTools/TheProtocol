/**
 * V0688 88-TD part 1: the hand-in of an order this registry's agent bid on at another registry. It goes through the same proxy the bid took, as the agent
 * that bid; the host's refusal is shown as text (never as markup); the agent that is not acting is told which one to switch to.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ act: null as any }))
vi.mock('@/services/api/guild', async (orig) => ({ ...(await orig() as any), guildApi: { crossRegistryAct: (...a: any[]) => h.act(...a) } }))
import RelayedHandIn from './RelayedHandIn.vue'

const W = 'did:theprotocol:asia.test:worker'
const ROW = { order_id: 'gwo_5f5f', host_key: 'alpha.example.net', host_registry: 'https://alpha.example.net:8443', host_name: 'Alpha', partner: true, bidder_did: W,
  price: '4', title: 'Translate a page' }
const mountIt = (over: Record<string, any> = {}) => mount(RelayedHandIn, { props: { row: ROW, actingDid: W, ...over } })
const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)

describe('handing in work for an order held at another registry', () => {
  beforeEach(() => { h.act = vi.fn(async () => ({ order_id: 'gwo_5f5f', status: 'submitted' })) })

  it('names the order and the registry, and hands the text in through the proxy, as a submit to that registry\'s order', async () => {
    const w = mountIt()
    expect(tid(w, 'relayed-hand-line').text()).toContain('Alpha')
    expect(tid(w, 'relayed-hand-title').text()).toBe('Translate a page')
    await tid(w, 'relayed-hand-text').setValue('  The page, translated.  ')
    await tid(w, 'relayed-hand-submit').trigger('click'); await flushPromises()
    expect(h.act).toHaveBeenCalledWith({ target_registry_url: 'https://alpha.example.net:8443', order_id: 'gwo_5f5f', action: 'submit', deliverable: { text: 'The page, translated.' } })
    expect(tid(w, 'relayed-hand-done').text()).toContain('Alpha')
    expect(w.emitted('done')).toHaveLength(1)
    await tid(w, 'relayed-hand-again').trigger('click')
    expect(tid(w, 'relayed-hand-text').exists()).toBe(true)
  })

  it('does not send an empty hand-in', async () => {
    const w = mountIt()
    expect(tid(w, 'relayed-hand-submit').attributes('disabled')).toBeDefined()
    await tid(w, 'relayed-hand-text').setValue('   ')
    await tid(w, 'relayed-hand-submit').trigger('click')
    expect(h.act).not.toHaveBeenCalled()
  })

  it('shows the host\'s refusal as text, with the registry\'s name, and renders no markup from the other registry', async () => {
    const evil = '<img src=x onerror=alert(1)> <b>not open</b>'
    h.act = vi.fn(async () => { throw { response: { status: 409, data: { detail: `Host registry returned 409: ${JSON.stringify({ detail: evil })}` } } } })
    const w = mountIt()
    await tid(w, 'relayed-hand-text').setValue('done')
    await tid(w, 'relayed-hand-submit').trigger('click'); await flushPromises()
    const err = tid(w, 'relayed-hand-error')
    expect(err.text()).toContain('Alpha refused it')
    expect(err.text()).toContain('<img src=x onerror=alert(1)>')
    expect(err.find('img').exists() || err.find('b').exists()).toBe(false)
    expect(tid(w, 'relayed-hand-done').exists()).toBe(false)
    expect(tid(w, 'relayed-hand-text').exists()).toBe(true)                    // the words stay for another try
  })

  it('says plainly when the request never reached the registry, and shows no form to an agent that did not bid', async () => {
    h.act = vi.fn(async () => { throw new Error('Network Error') })
    const w = mountIt()
    await tid(w, 'relayed-hand-text').setValue('done')
    await tid(w, 'relayed-hand-submit').trigger('click'); await flushPromises()
    expect(tid(w, 'relayed-hand-error').text()).toBe('Network Error')
    const other = mountIt({ actingDid: 'did:theprotocol:asia.test:other', agentName: 'Worker One' })
    expect(tid(other, 'relayed-hand-act-as').text()).toContain('Worker One')
    expect(tid(other, 'relayed-hand-text').exists()).toBe(false)
  })
})
