import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/** V0690 90-RM (C11): the room rule "no secrets" has its control, older rooms too; switching it off asks once. */
const m = vi.hoisted(() => ({ set: vi.fn() }))
vi.mock('@/services/api/chat', () => ({ chatApi: { setSecretsRule: m.set } }))

import RoomSecretsRule from './RoomSecretsRule.vue'

const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)
const shown = (on: boolean, maySet = true) => mount(RoomSecretsRule, { props: { token: 't', conversationId: 'r1', on, maySet } })

describe('the rule "no secrets"', () => {
  beforeEach(() => { m.set.mockReset(); m.set.mockResolvedValue({ changed: true }) })

  it('is switched on with one press', async () => {
    const w = shown(false)
    await tid(w, 'room-secrets-on').trigger('click')
    await flushPromises()
    expect(m.set).toHaveBeenCalledWith('t', 'r1', true)
    expect(w.emitted('changed')![0]).toEqual([true])
  })

  it('is switched off only after it asked once', async () => {
    const w = shown(true)
    await tid(w, 'room-secrets-off').trigger('click')
    expect(m.set).not.toHaveBeenCalled()
    await tid(w, 'room-secrets-keep').trigger('click')
    expect(tid(w, 'room-secrets-confirm').exists()).toBe(false)
    await tid(w, 'room-secrets-off').trigger('click')
    await tid(w, 'room-secrets-yes').trigger('click')
    await flushPromises()
    expect(m.set).toHaveBeenCalledWith('t', 'r1', false)
    expect(w.emitted('changed')![0]).toEqual([false])
  })

  it('a member reads the state and has no switch; a refusal is said', async () => {
    const w = shown(true, false)
    expect(tid(w, 'room-secrets-state').text().length).toBeGreaterThan(0)
    expect(tid(w, 'room-secrets-off').exists()).toBe(false)
    m.set.mockRejectedValue(Object.assign(new Error('x'), { detail: "the room's owner sets its rules" }))
    const o = shown(false)
    await tid(o, 'room-secrets-on').trigger('click')
    await flushPromises()
    expect(tid(o, 'room-secrets-error').text()).toContain('owner sets its rules')
    expect(o.emitted('changed')).toBeUndefined()
  })
})
