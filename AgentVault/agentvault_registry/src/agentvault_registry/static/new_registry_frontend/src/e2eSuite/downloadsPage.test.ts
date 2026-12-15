/**
 * V0685 85-LC8: what the console suite holds of the Downloads page (test-side; the page itself is as built). The page reads the
 * signed release document from its own origin first, then from the apex, so a console off the apex answers its first read with
 * a 404 by design and a browser with no route to the apex logs the transport failure of the second. Pinned here: the 404 is
 * allowed on that one call on that one page and only off the apex; the apex's transport failure is passed only for that one URL
 * and only as unreachable or timed out; the page sets the sovereign theme on mount, so the sweep walks off it and reloads; and
 * the contrast baseline names the page's one known node (the landing's accent) and nothing wider.
 */
import fs from 'node:fs'
import path from 'node:path'
import { describe, expect, it, vi } from 'vitest'

vi.mock('../../e2e/suite/support/ui', () => ({ pinia: () => undefined }))

import { APEX_RELEASE_DOC_UNREACHED, APEX_RELEASE_DOC_URL, Capture, type NetRow } from '../../e2e/suite/support/capture'
import { EXPECTED_REFUSALS, FRAME_KIT_DOC_REFUSAL, SETS_THEME_ON_MOUNT, onTheApex } from '../../e2e/suite/support/pages'

const DOC = '/downloads/frame-kit/latest.json'
const ask = (route: string, status = 404, p = DOC): NetRow => ({ method: 'GET', path: p, status, ms: 9, route })

/** A capture as the fixture opens it: every entry held for the whole test, these answers recorded. */
function held(...rows: NetRow[]): Capture {
  const cap = new Capture(['https://console.test'])
  for (const e of EXPECTED_REFUSALS) if (e.everyTest) cap.holdPageRefusal(e)
  cap.refused.push(...rows)
  return cap
}

/** A console message as Playwright hands it over. */
const message = (text: string, url: string, type = 'error') => ({ type: () => type, text: () => text, location: () => ({ url }) }) as any

describe('the signed release document, off the apex', () => {
  it('knows the apex by its host and nothing else', () => {
    expect(onTheApex('https://theprotocol.cloud')).toBe(true)
    expect(onTheApex('https://theprotocol.cloud/')).toBe(true)
    expect(onTheApex('https://theprotocol.cloud:8443')).toBe(false)
    for (const base of ['https://eu.theprotocol.cloud', 'https://sandbox-b.theprotocol.cloud', 'https://theprotocol.cloud.example.org', 'http://127.0.0.1:8250', '', 'not a url']) {
      expect(onTheApex(base), base).toBe(false)
    }
  })

  it('holds the entry in every test when the target is not the apex (no target at all reads as off the apex)', () => {
    expect(EXPECTED_REFUSALS).toContain(FRAME_KIT_DOC_REFUSAL)
    expect(FRAME_KIT_DOC_REFUSAL.everyTest).toBe(true)
    expect(FRAME_KIT_DOC_REFUSAL.status).toBe(404)
  })

  it('allows the one 404 on the Downloads page and nothing near it', () => {
    const ok = held(ask('/downloads')).verdict()
    expect(ok.unexpected).toEqual([])
    expect(ok.allowedRefusals).toBe(1)
    expect(held(ask('/downloads'), ask('/downloads')).verdict().unexpected).toEqual([])
    expect(held(ask('/community')).verdict().unexpected).toEqual([`GET ${DOC} answered 404 (on /community, no bearer)`])
    expect(held(ask('/downloads', 500)).verdict().unexpected).toHaveLength(1)
    expect(held(ask('/downloads', 403)).verdict().unexpected).toHaveLength(1)
    expect(held(ask('/downloads', 404, '/downloads/frame-kit/other.json')).verdict().unexpected).toHaveLength(1)
    expect(held(ask('/downloads', 404, `${DOC}x`)).verdict().unexpected).toHaveLength(1)
    expect(held(ask('/downloads', 404, '/api/v1/downloads/manifest')).verdict().unexpected).toHaveLength(1)
  })

  it('a test that never opens the page lists nothing unused', () => {
    expect(held().verdict().unusedAllowances).toEqual([])
  })
})

describe('the apex\'s copy, from a browser with no route to the apex', () => {
  it('passes only that URL, and only an unreachable address or a connection that timed out', () => {
    expect(APEX_RELEASE_DOC_URL).toBe(`https://theprotocol.cloud${DOC}`)
    expect(APEX_RELEASE_DOC_UNREACHED.test('Failed to load resource: net::ERR_ADDRESS_UNREACHABLE')).toBe(true)
    expect(APEX_RELEASE_DOC_UNREACHED.test('Failed to load resource: net::ERR_CONNECTION_TIMED_OUT')).toBe(true)
    for (const other of ['Failed to load resource: net::ERR_FAILED', 'Failed to load resource: net::ERR_CONNECTION_REFUSED', 'Failed to load resource: net::ERR_ADDRESS_UNREACHABLE (extra)',
      'Uncaught TypeError: x is not a function']) {
      expect(APEX_RELEASE_DOC_UNREACHED.test(other), other).toBe(false)
    }
  })

  it('the capture drops it for the apex\'s document and records the same words for anything else', () => {
    const cap = new Capture(['https://console.test'])
    const text = 'Failed to load resource: net::ERR_ADDRESS_UNREACHABLE'
    ;(cap as any).onConsole(message(text, APEX_RELEASE_DOC_URL))
    expect(cap.consoleErrors).toEqual([])
    ;(cap as any).onConsole(message(text, 'https://theprotocol.cloud/api/v1/public/registry-config'))
    ;(cap as any).onConsole(message(text, `https://other.example${DOC}`))
    ;(cap as any).onConsole(message('Failed to load resource: net::ERR_FAILED', APEX_RELEASE_DOC_URL))
    expect(cap.consoleErrors).toHaveLength(3)
  })
})

describe('the page sets a theme on mount, and the contrast baseline names its one node', () => {
  it('the sweep walks off the Downloads page and reloads (it leaves the sovereign theme set)', () => {
    expect([...SETS_THEME_ON_MOUNT]).toEqual(['/downloads'])
  })

  it('the baseline: one node on the page, on desktop and on the phone, and the logo rows still at zero', () => {
    const base = JSON.parse(fs.readFileSync(path.resolve(__dirname, '../../e2e/suite/a11y-baseline.json'), 'utf8'))
    expect(base['visitor-downloads']).toEqual({ 'color-contrast': 1 })
    expect(base['visitor-phone-downloads']).toEqual({ 'color-contrast': 1 })
    expect(base['visitor-logo']).toEqual({ 'color-contrast': 0 })
    expect(base['visitor-phone-logo']).toEqual({ 'color-contrast': 0 })
    expect(Object.keys(base).filter((k) => !k.startsWith('_') && /download/.test(k)).sort()).toEqual(['visitor-downloads', 'visitor-phone-downloads'])
  })
})
