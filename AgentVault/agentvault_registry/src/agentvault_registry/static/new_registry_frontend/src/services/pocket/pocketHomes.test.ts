/**
 * V0685 85-PM (design 84-PM sections 7 and 9: "the one-home test"): every Pocket page has ONE home, and the search opens a capability at
 * its home. The router's own Pocket routes are read, so a page added later without a home in services/pocket/pocketHomes.ts fails here.
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import router from '@/router'
import { CAPABILITIES, POCKET_PAGE_HOMES, POCKET_REDIRECTS, searchCapabilities } from './pocketHomes'
import { MODULES, PRESET_IDS, barOf, choiceOfPreset, goToOf, oneHomeProblems, BASIC_CHOICE, type MenuChoice } from './pocketMenu'

const here = dirname(fileURLToPath(import.meta.url))
const routerSrc = readFileSync(resolve(here, '..', '..', 'router', 'index.ts'), 'utf8')
const start = routerSrc.indexOf("path: '/pocket',")
const block = routerSrc.slice(start, routerSrc.indexOf('\n  {\n    path: ', start + 20))
const routeNames = [...block.matchAll(/name: '(pocket-[a-z-]+)'/g)].map((m) => m[1])
const redirectPaths = [...block.matchAll(/\{ path: '([^']+)', redirect/g)].map((m) => `/pocket/${m[1]}`).filter((p) => !p.endsWith('/'))

describe('every Pocket page has one home', () => {
  it('reads the router (a check over no routes passes)', () => {
    expect(start).toBeGreaterThan(0)
    expect(routeNames.length).toBeGreaterThanOrEqual(18)
  })

  it('each named Pocket route is in the page map, and the map names no route that does not exist', () => {
    expect(routeNames.filter((n) => !(n in POCKET_PAGE_HOMES)), 'a Pocket page with no home').toEqual([])
    expect(Object.keys(POCKET_PAGE_HOMES).filter((n) => !routeNames.includes(n)), 'a home for a page the router lacks').toEqual([])
  })

  it('each unnamed redirect leads somewhere the map knows (the old addresses keep working)', () => {
    const pure = redirectPaths.filter((p) => !p.includes(':'))
    for (const p of pure) expect(Object.keys(POCKET_REDIRECTS), `${p} is not listed`).toContain(p)
    for (const [from, to] of Object.entries(POCKET_REDIRECTS)) {
      expect(router.resolve(from).matched.length, `${from} resolves`).toBeGreaterThan(0)
      expect(router.resolve(to).name, `${to} is a page`).toBeTruthy()
    }
  })

  it.each(['basic', ...PRESET_IDS.filter((p) => p !== 'basic')])('every place is on the bar or in Go to in %s, once', (id) => {
    const c = id === 'basic' ? BASIC_CHOICE : choiceOfPreset(id as never)
    expect(oneHomeProblems(c)).toEqual([])
  })

  it('every place the bar or Go to can name has a page that is its home', () => {
    const homes = new Set(Object.values(POCKET_PAGE_HOMES))
    for (const m of MODULES.filter((x) => x.path.startsWith('/pocket/'))) {
      expect(homes.has(m.id as never), `${m.id} has no page`).toBe(true)
      expect(router.resolve(m.path).name, `${m.path} resolves to a page`).toBeTruthy()
    }
  })

  it('the old More address redirects to the Menu and keeps its query and hash', () => {
    const rec = router.resolve('/pocket/more?sheet=agent&tab=adopt#top')
    const redirect = rec.matched[rec.matched.length - 1].redirect as (to: unknown) => { name: string; query: Record<string, string>; hash: string }
    expect(typeof redirect).toBe('function')
    expect(redirect(rec)).toEqual({ name: 'pocket-menu', query: { sheet: 'agent', tab: 'adopt' }, hash: '#top' })
  })
})

describe('every capability opens at its home', () => {
  it('each capability is unique, and each destination is a Pocket page, the desk or the console', () => {
    const ids = CAPABILITIES.map((c) => c.id)
    expect(new Set(ids).size).toBe(ids.length)
    for (const c of CAPABILITIES) {
      const path = c.to.split('?')[0]
      if (path === '/desk' || path === '/mission-control') continue
      const r = router.resolve(path)
      expect(r.name, `${c.id}: ${c.to}`).toBeTruthy()
      expect(String(r.name).startsWith('pocket-'), `${c.id} stays in Pocket`).toBe(true)
    }
  })

  it('the home a capability names is the home of the page it opens', () => {
    for (const c of CAPABILITIES) {
      const path = c.to.split('?')[0]
      const name = String(router.resolve(path).name || '')
      const home = POCKET_PAGE_HOMES[name]
      if (!home) continue
      // a door's page may be a place's page (Settings, the Assistant); the capability's home is that page's home or one level above it
      expect([home, 'menu', 'settings', 'help', 'assistant', 'home', 'needs'], `${c.id} -> ${name}`).toContain(c.home)
    }
  })

  it('a capability whose home is a place is found on the bar or in Go to of every choice', () => {
    const places = new Set(MODULES.filter((m) => m.place).map((m) => m.id as string))
    const choices: MenuChoice[] = [BASIC_CHOICE, ...PRESET_IDS.map((p) => choiceOfPreset(p))]
    for (const c of CAPABILITIES.filter((x) => places.has(x.home))) {
      for (const ch of choices) {
        const where = [...barOf(ch), ...goToOf(ch)].filter((m) => m.id === c.home).length
        expect(where, `${c.id} (${c.home})`).toBe(1)
      }
    }
  })

  it('the emergency freeze is a door to the one freeze (the approvals page), under Needs you', () => {
    const f = CAPABILITIES.find((c) => c.id === 'freeze')!
    expect(f.to).toBe('/pocket/approvals?panic=1')
    expect(f.home).toBe('needs')
  })
})

describe('search', () => {
  const list = CAPABILITIES.map((c) => ({ label: c.label, words: c.words }))
  const hit = (q: string) => searchCapabilities(q, list).map((i) => CAPABILITIES[i].id)

  it('an empty query finds nothing (the Menu shows its list)', () => {
    expect(hit('')).toEqual([])
    expect(hit('   ')).toEqual([])
  })
  it('finds a capability by a word of its name or its keywords, from the start of the word', () => {
    expect(hit('biom')).toContain('biometric')
    expect(hit('fingerprint')).toContain('biometric')
    expect(hit('freez')).toContain('freeze')
    expect(hit('pa')).toEqual(expect.arrayContaining(['send', 'pair']))
  })
  it('every word of the query must match, in any order', () => {
    expect(hit('lock biometric')).toEqual(['biometric'])
    expect(hit('lock part')).toEqual(['lock'])
    expect(hit('zzz')).toEqual([])
  })
  it('ignores case and accents', () => {
    expect(hit('SÉAL')).toContain('seal')
  })
  it('a word in the middle of another is not a match (a result must be one the person meant)', () => {
    expect(hit('ometric')).toEqual([])
  })
})
