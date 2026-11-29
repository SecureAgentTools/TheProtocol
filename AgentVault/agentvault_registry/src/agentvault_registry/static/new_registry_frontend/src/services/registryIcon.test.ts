/**
 * T10 (Batch B P5 O2, order gwo_a130731c, 2026-11-20): every peer registry's logo is drawn through ONE console function, by NAME, from the registry's own route
 * GET /api/v1/public/registry-cards/{name}/icon (routers/registry_logos, C5). Never the address the peer's card names: EU's four operators run on EU's own host, so
 * the outbound guard refused those addresses and three of four logos stopped showing. The registry's OWN logo stays on its own origin.
 * The key is the server's: core/federation_view.key_of (lower case, every run of other characters one '-').
 * Red before: registryKey, registryIconSrc and registryLogo do not exist.
 */
import { describe, expect, it } from 'vitest'
import { registryIconSrc, registryKey } from './registryImage'
import { registryLogo } from './peerAssets'

describe('registryKey (the server\'s key_of)', () => {
  it.each([['amsterdam', 'amsterdam'], ['Amsterdam', 'amsterdam'], ['EU', 'eu'], ['Sandbox Beta', 'sandbox-beta'], ['  ASIA ', 'asia'], ['op-amsterdam', 'op-amsterdam'],
    ['a..b__c', 'a-b-c'], ['Zürich', 'z-rich'], ['--x--', 'x'], ['', ''], ['***', '']])('%j -> %j', (name, key) => {
    expect(registryKey(name)).toBe(key)
  })
  it('anything that is not a string has no key', () => {
    expect(registryKey(null)).toBe(''); expect(registryKey(undefined)).toBe(''); expect(registryKey(7)).toBe('')
  })
})

describe('registryIconSrc', () => {
  it('is the registry route for the key, on this console\'s API base', () => {
    expect(registryIconSrc('Amsterdam')).toBe('/api/v1/public/registry-cards/amsterdam/icon')
    expect(registryIconSrc('Sandbox Beta')).toBe('/api/v1/public/registry-cards/sandbox-beta/icon')
  })
  it('names no address: a name that is one is reduced to its key, never passed through', () => {
    expect(registryIconSrc('https://evil.example/x.png')).toBe('/api/v1/public/registry-cards/https-evil-example-x-png/icon')
    expect(registryIconSrc('../../etc')).toBe('/api/v1/public/registry-cards/etc/icon')
  })
  it('is null for no name', () => {
    expect(registryIconSrc('')).toBeNull(); expect(registryIconSrc('  ')).toBeNull(); expect(registryIconSrc(null)).toBeNull(); expect(registryIconSrc('!!')).toBeNull()
  })
})

describe('registryLogo: the one answer for a site', () => {
  const ICON = '/static/registry-cards/eu.theprotocol.cloud_registry_amsterdam/icon.png'
  it('a peer registry is drawn from the route by name, whatever address its card names and wherever its public URL is', () => {
    const route = '/api/v1/public/registry-cards/amsterdam/icon'
    expect(registryLogo('Amsterdam', ICON, 'https://amsterdam.op.theprotocol.cloud', false)).toBe(route)
    expect(registryLogo('Amsterdam', 'https://amsterdam.op.theprotocol.cloud' + ICON, null, false)).toBe(route)
    expect(registryLogo('Amsterdam', ICON, undefined, false)).toBe(route)
  })
  it('this registry\'s own logo stays where it is: a path on its own origin as it is, an absolute one through the registry', () => {
    expect(registryLogo('EU', '/static/registry-cards/eu/icon.png', undefined, true)).toBe('/static/registry-cards/eu/icon.png')
    expect(registryLogo('EU', 'https://eu.theprotocol.cloud/static/registry-cards/eu/icon.png', undefined, true)).toBe(
      `/api/v1/public/images?src=${encodeURIComponent('https://eu.theprotocol.cloud/static/registry-cards/eu/icon.png')}`)
  })
  it('a card that names no icon draws none (the site\'s own placeholder), peer or self', () => {
    for (const none of [undefined, null, '', '  ']) {
      expect(registryLogo('Amsterdam', none as any, 'https://x.example', false)).toBeUndefined()
      expect(registryLogo('EU', none as any, undefined, true)).toBeUndefined()
    }
  })
  it('a peer with no usable name draws none rather than a request to nowhere', () => {
    expect(registryLogo('', ICON, undefined, false)).toBeUndefined(); expect(registryLogo(null as any, ICON, undefined, false)).toBeUndefined()
  })
})
