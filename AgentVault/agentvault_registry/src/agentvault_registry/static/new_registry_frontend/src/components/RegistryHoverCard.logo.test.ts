/**
 * T10 (Batch B P5 O2, order gwo_a130731c): the registry hover card draws a PEER's logo by name from this registry's route, and this registry's own (hop 0) where it is.
 * The card is the drawing site of the galactic map and the universe view (neither is ever driven in a browser: the heavy views are tested as units) and the globe's own card
 * reads the same function. Red before: the card resolved the peer's own public address.
 */
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import RegistryHoverCard from './RegistryHoverCard.vue'

const Avatar = { name: 'UserAvatar', props: ['avatarUrl', 'name'], template: '<i data-testid="av" :data-src="avatarUrl || \'\'" />' }
const mountIt = (registry: any) => mount(RegistryHoverCard, { props: { registry }, global: { stubs: { UserAvatar: Avatar, FlareEncirclement: { template: '<div><slot /></div>' }, Icon: true } } })
const ICON = '/static/registry-cards/eu.theprotocol.cloud_registry_amsterdam/icon.png'

describe('RegistryHoverCard logo', () => {
  it('a peer registry (hop 1) is drawn from the route by name, never from its public address', () => {
    const w = mountIt({ name: 'Amsterdam', hopDepth: 1, publicUrl: 'https://amsterdam.op.theprotocol.cloud', visual: { iconUrl: ICON } })
    const srcs = w.findAll('[data-testid="av"]').map((n) => n.attributes('data-src'))
    expect(srcs.length).toBeGreaterThan(0)
    expect(srcs.every((s) => s === '/api/v1/public/registry-cards/amsterdam/icon')).toBe(true)
  })
  it('a peer discovered through the topology (hop 2) is the same', () => {
    const w = mountIt({ name: 'Sandbox Beta', hopDepth: 2, visual: { iconUrl: 'https://sandbox-b.theprotocol.cloud' + ICON } })
    expect(w.find('[data-testid="av"]').attributes('data-src')).toBe('/api/v1/public/registry-cards/sandbox-beta/icon')
  })
  it('this registry (hop 0) keeps its own logo on its own origin', () => {
    const w = mountIt({ name: 'EU', hopDepth: 0, visual: { iconUrl: '/static/registry-cards/eu/icon.png' } })
    expect(w.find('[data-testid="av"]').attributes('data-src')).toBe('/static/registry-cards/eu/icon.png')
  })
  it('a registry whose card names no icon draws none: the card\'s own placeholder', () => {
    const w = mountIt({ name: 'Amsterdam', hopDepth: 1, visual: {} })
    expect(w.findAll('[data-testid="av"]').every((n) => n.attributes('data-src') === '')).toBe(true)
  })
})
