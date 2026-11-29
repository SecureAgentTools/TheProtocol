/**
 * V0672 72-T2 (Guild gwo_b4a5beeb3a90f05d71518606; V0671's console runs on 2026-11-22, session-code's trace, work room seq 698): the recovery sweep reads a
 * cold load that lost the ENTRY's own static imports to the suite's own interception as NOT MEASURED, naming the files, never as a failed page.
 *
 * The record (fixtures/b230-entry-import-drops.json, run fes-20261122T131607Z-b230, recovery_sweep_member, sbx-beta, V0671): the cold load of /pocket/home
 * lost 16 of the entry's preloaded imports (auth, useRegistryConfig, frameManifest, ..., registerSW.js), each net::ERR_FAILED, "not cancelled by the page",
 * interception true, before any API call. index.js never ran, the page kept index.html's static landing text, and the sweep failed the row ("public landing
 * kept"). Its NOT MEASURED rule for dropped chunks waited for a later chunk-import crash, which an entry that never runs does not log.
 *
 * Pinned: the entry's own imports are read from the document's head tags (modulepreload, stylesheet, every script src); a drop among them with no sign-out and
 * no crash is NOT MEASURED, named; a sign-out, any other crash, a drop of a chunk that is NOT one of the entry's own, and no drop at all stay judged as before.
 * And the narrow failer's patterns cover exactly the registry calls the sweep fails (api, mcp, .well-known), so a static asset is never held by it.
 * RED on 897a12524: neither module exists (the sweep judged the page).
 */
import { describe, expect, it } from 'vitest'
import fixture from '../../e2e/suite/fixtures/b230-entry-import-drops.json'
import { droppedEntryImports, entryDropVerdict, entryPathsFromHtml } from '../../e2e/suite/support/coldVerdict'
import { REGISTRY_CALL, REGISTRY_CALL_ROOTS, registryCallPatterns } from '../../e2e/suite/support/registryCalls'

const rows = fixture.transport as Array<{ path: string, phase: string, interception: boolean }>
const homeCold = rows.filter((r) => r.phase === 'cold of /pocket/home' && r.interception)
const entry = entryPathsFromHtml(fixture.entryHtml)

describe('the entry\'s own imports are read from the document\'s head tags', () => {
  it('names the preloads, the stylesheets and every script, as paths', () => {
    expect(entry).toContain('/assets/auth-DhC_fDw-.js')
    expect(entry).toContain('/assets/useRegistryConfig-Cgj_oyWS.js')
    expect(entry).toContain('/registerSW.js')
    expect(entry.every((p) => p.startsWith('/'))).toBe(true)
    expect(new Set(entry).size).toBe(entry.length)
  })

  it('reads an absolute address of our own as its path and ignores a tag with no address', () => {
    const html = '<link rel="modulepreload" href="https://x.test/assets/a-1.js"><script src="/assets/b-2.js"></script><script>inline()</script><link rel="icon" href="/f.ico">'
    expect(entryPathsFromHtml(html)).toEqual(['/assets/a-1.js', '/assets/b-2.js'])
  })
})

describe('b230\'s cold load of /pocket/home: the entry never ran, so nothing was judged', () => {
  it('every dropped file is one of the entry\'s own imports, named', () => {
    expect(homeCold.length).toBeGreaterThan(5)
    expect(droppedEntryImports(homeCold, entry)).toHaveLength(homeCold.length)
  })

  it('RED today: the cold document is NOT MEASURED with the dropped files named', () => {
    const v = entryDropVerdict({ dropped: homeCold, entry, signout: '', crashes: [] })
    expect(v).not.toBeNull()
    expect(v!.notMeasured).toMatch(/entry's own static imports/)
    expect(v!.notMeasured).toContain('/assets/auth-DhC_fDw-.js')
    expect(v!.notMeasured).toMatch(new RegExp(`${homeCold.length} of`))
    expect(v!.files).toHaveLength(homeCold.length)
  })

  it('the same record on /pocket/pay reads the same way', () => {
    const pay = rows.filter((r) => r.phase === 'cold of /pocket/pay' && r.interception)
    expect(pay.length).toBeGreaterThan(0)
    expect(entryDropVerdict({ dropped: pay, entry, signout: '', crashes: [] })).not.toBeNull()
  })
})

describe('what stays judged', () => {
  it('a sign-out stays a failure even when the entry lost imports', () => {
    expect(entryDropVerdict({ dropped: homeCold, entry, signout: 'the page asked POST /auth/logout 1x', crashes: [] })).toBeNull()
  })

  it('a real crash stays a failure', () => {
    expect(entryDropVerdict({ dropped: homeCold, entry, signout: '', crashes: ['uncaught TypeError: x is not a function'] })).toBeNull()
  })

  it('a console that landed on /login stays a failure (a guard\'s redirect)', () => {
    expect(entryDropVerdict({ dropped: homeCold, entry, signout: 'the console landed on /login', crashes: [] })).toBeNull()
  })

  it('a dropped chunk that is NOT one of the entry\'s own is left to the chunk-import rule', () => {
    const later = [{ path: '/assets/SomeView-Zz9.js' }]
    expect(droppedEntryImports(later, entry)).toEqual([])
    expect(entryDropVerdict({ dropped: later, entry, signout: '', crashes: [] })).toBeNull()
  })

  it('no drop at all is judged', () => {
    expect(entryDropVerdict({ dropped: [], entry, signout: '', crashes: [] })).toBeNull()
  })

  it('an empty entry list (the document gave none) never reads as a drop', () => {
    expect(entryDropVerdict({ dropped: homeCold, entry: [], signout: '', crashes: [] })).toBeNull()
  })
})

describe('the narrow failer holds the registry calls and nothing else', () => {
  it('its patterns name exactly the roots the sweep fails', () => {
    expect(REGISTRY_CALL_ROOTS).toEqual(['api', 'mcp', '.well-known'])
    expect(registryCallPatterns('https://sandbox-b.theprotocol.cloud')).toEqual([
      'https://sandbox-b.theprotocol.cloud/api/*', 'https://sandbox-b.theprotocol.cloud/mcp/*', 'https://sandbox-b.theprotocol.cloud/.well-known/*'])
  })

  it('the regex is the one the sweep always used', () => {
    expect(REGISTRY_CALL.source).toBe('^\\/(api|mcp|\\.well-known)\\/')
    for (const p of ['/api/v1/x', '/mcp/rpc', '/.well-known/registry-card.json']) expect(REGISTRY_CALL.test(p)).toBe(true)
    for (const p of ['/assets/auth-1.js', '/registerSW.js', '/static/a.png', '/', '/apix/v1']) expect(REGISTRY_CALL.test(p)).toBe(false)
  })
})
