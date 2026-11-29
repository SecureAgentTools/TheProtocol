import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * V0670 70-C9 (order gwo_30073540709833a1f37853cd): the `remote` branch of OurStateIdentity. BASE (cut 21b0b4572): `if (props.ptype === 'remote') { idn.value = null; return }`,
 * so every line from another registry drew a bare initial. Now: an agent is drawn from the card the federation mirrors here (found by the DID in its address, through
 * the same resolver as every agent's face); a person by the identity their home stated (a flare ring, never an image address); nothing resolvable keeps the initial.
 */
const m = vi.hoisted(() => ({ resolveIdentity: vi.fn(), peekIdentity: vi.fn() }))
vi.mock('@/services/chat/participants', async (orig) => {
  const real: any = await (orig as any)()
  return { ...real, resolveIdentity: m.resolveIdentity, peekIdentity: m.peekIdentity }
})

import OurStateIdentity from './OurStateIdentity.vue'

const AGENT = 'did:theprotocol:eu.theprotocol.cloud:8db7b75e@https://eu.theprotocol.cloud'
const PERSON = 'commander@https://eu.theprotocol.cloud'
const UserAvatar = { name: 'UserAvatar', props: ['user', 'avatarUrl', 'displayName', 'trackRecord', 'size'], template: '<i class="ua" />' }
const mountIt = (props: { ptype: 'developer' | 'agent' | 'remote'; pid: string | number; [k: string]: any }) => mount(OurStateIdentity, { props: { size: 'xs', showName: true, ...props }, global: { stubs: { UserAvatar } } })
const avatar = (w: any) => w.findComponent(UserAvatar).props()

describe('a principal on another registry', () => {
  beforeEach(() => { m.resolveIdentity.mockReset(); m.peekIdentity.mockReset(); m.peekIdentity.mockReturnValue(null) })

  it('an agent with a mirrored card is drawn from it, found by the DID in its address', async () => {
    m.resolveIdentity.mockResolvedValue({ key: 'agt:x', ptype: 'agent', name: 'session-lead', avatarUrl: '/api/v1/agent-cards/did%3Ax/icon?v=1',
      user: { name: 'session-lead', flare_tier: 'sovereign' }, trackRecord: null, resolved: true })
    const w = mountIt({ ptype: 'remote', pid: AGENT, fallbackName: 'session-lead' })
    await flushPromises()
    expect(m.resolveIdentity).toHaveBeenCalledWith('agent', 'did:theprotocol:eu.theprotocol.cloud:8db7b75e', 'session-lead')
    expect(avatar(w).avatarUrl).toBe('/api/v1/agent-cards/did%3Ax/icon?v=1')
    expect(avatar(w).user.flare_tier).toBe('sovereign')
    expect(w.text()).toContain('session-lead')
  })

  it('an agent with no mirror keeps the initial and its stated name', async () => {
    m.resolveIdentity.mockResolvedValue({ key: 'agt:x', ptype: 'agent', name: 'session-lead', avatarUrl: null, user: null, trackRecord: null, resolved: false })
    const w = mountIt({ ptype: 'remote', pid: AGENT, fallbackName: 'session-lead' })
    await flushPromises()
    expect(avatar(w).user).toBeNull()
    expect(avatar(w).avatarUrl).toBeNull()
    expect(w.text()).toContain('session-lead')
  })

  it('a person is drawn by the flare their home stated, and no lookup is made for them', async () => {
    const w = mountIt({ ptype: 'remote', pid: PERSON, fallbackName: 'The Commander',
      statedIdentity: { flare_tier: 'blackhole', flare_encirclement_variant: 'event-horizon', flare_logo_url: 'https://evil.example/x.png' } })
    await flushPromises()
    expect(m.resolveIdentity).not.toHaveBeenCalled()
    expect(avatar(w).user.flare_tier).toBe('blackhole')
    expect(avatar(w).user.flare_encirclement_variant).toBe('event-horizon')
    expect(avatar(w).avatarUrl).toBeNull()
    expect(Object.keys(avatar(w).user).some((k) => /logo|link|url/.test(k))).toBe(false)
    expect(w.text()).toContain('The Commander')
  })

  it('a person with nothing stated keeps the initial', async () => {
    const w = mountIt({ ptype: 'remote', pid: PERSON, fallbackName: 'The Commander' })
    await flushPromises()
    expect(m.resolveIdentity).not.toHaveBeenCalled()
    expect(avatar(w).user).toBeNull()
    expect(w.text()).toContain('The Commander')
  })

  it('a stated identity that arrives after the first draw is drawn', async () => {
    const w = mountIt({ ptype: 'remote', pid: PERSON, fallbackName: 'The Commander' })
    await flushPromises()
    expect(avatar(w).user).toBeNull()
    await w.setProps({ statedIdentity: { flare_tier: 'supernova' } })
    await flushPromises()
    expect(avatar(w).user.flare_tier).toBe('supernova')
  })
})
