import { describe, expect, it } from 'vitest'
import { consoleRegistry, newSpec } from './spec'
import { FLAGSHIP_API_ORIGIN, registryBase } from '@/services/frameHost'

/**
 * V0681 80-F2 proxy 7 (gwo_04aab06be9d3a1446055510f): on Sandbox Gallery the proxy builder's Registry field started at
 * https://api.theprotocol.cloud, so a sandbox's spec pointed at production. A new spec now names the registry the console runs beside, by the
 * console's one hostname rule (services/frameHost.registryBase: the apex names the flagship's API, every other host itself). RED before: the
 * flagship's address on every frame.
 */
describe('a new proxy spec\'s registry', () => {
  it('is the registry this console runs beside', () => {
    expect(newSpec('x').registry).toBe(consoleRegistry())
    expect(newSpec('x').registry).not.toBe(FLAGSHIP_API_ORIGIN)
  })
  it('follows the console\'s hostname rule', () => {
    expect(consoleRegistry('https://sandbox-g.theprotocol.cloud')).toBe('https://sandbox-g.theprotocol.cloud')
    expect(consoleRegistry('https://eu.theprotocol.cloud/')).toBe(registryBase('https://eu.theprotocol.cloud/'))
    expect(consoleRegistry('https://theprotocol.cloud')).toBe(FLAGSHIP_API_ORIGIN)   // the apex serves the flagship's console
    expect(consoleRegistry('null')).toBe('')                                          // no page: no registry, never another frame's
    expect(consoleRegistry('')).toBe('')
  })
  it('is the one a caller names', () => {
    expect(newSpec('x', 'https://sandbox-g.theprotocol.cloud').registry).toBe('https://sandbox-g.theprotocol.cloud')
  })
})
