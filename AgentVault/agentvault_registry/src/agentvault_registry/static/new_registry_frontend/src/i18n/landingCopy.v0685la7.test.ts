import { describe, it, expect } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

/**
 * V0685 85-LA7: the landing page's copy rules, over all nine bundles and the landing sources.
 *
 *  - No em dash in a landing string (the eight translations used to carry 11 to 27 each).
 *  - No "founder" (the public title is Maintainer), in any of the nine languages.
 *  - No internal label, no stale count and no promise the page no longer keeps.
 *  - The showcase roster is off the page, and no landingPage key is left without a reader.
 *  - The two fragment strings read as fragments (a comma-led aside, a bare note) and the template spaces them right.
 */

const SRC = path.resolve(__dirname, '..')
const LOCALES = ['en', 'de', 'es', 'fr', 'ja', 'ko', 'pt', 'ru', 'zh'] as const
type Loc = typeof LOCALES[number]

function bundle(l: Loc): Record<string, any> {
  return JSON.parse(fs.readFileSync(path.join(SRC, 'i18n', 'locales', `${l}.json`), 'utf8'))
}

function leaves(o: unknown, prefix = ''): Array<[string, string]> {
  if (typeof o === 'string') return [[prefix, o]]
  if (o && typeof o === 'object') {
    return Object.entries(o as Record<string, unknown>).flatMap(([k, v]) => leaves(v, prefix ? `${prefix}.${k}` : k))
  }
  return []
}

const LANDING: Record<Loc, Array<[string, string]>> = Object.fromEntries(
  LOCALES.map((l) => [l, leaves(bundle(l).landingPage)]),
) as Record<Loc, Array<[string, string]>>

function read(rel: string): string {
  return fs.readFileSync(path.join(SRC, rel), 'utf8')
}

/** The landing sources whose visible text the page shows. */
const LANDING_FILES = [
  'views/LandingPage.vue',
  'components/landing/LandingDiscovery.vue',
  'components/landing/LandingSurfaces.vue',
  'components/landing/LandingSdkLine.vue',
  'components/landing/LandingWhatsNew.vue',
]

describe('85-LA7: no em dash in a landing string', () => {
  for (const l of LOCALES) {
    it(`${l}: none of its landingPage strings has one`, () => {
      const bad = LANDING[l].filter(([, v]) => v.includes('—')).map(([k]) => k)
      expect(bad).toEqual([])
    })
  }

  it('the landing sources carry none in their template text or in a t() default', () => {
    const bad: string[] = []
    for (const f of LANDING_FILES) {
      const full = read(f)
      const template = full
        .replace(/<script[\s\S]*?<\/script>/g, '')
        .replace(/<style[\s\S]*?<\/style>/g, '')
        .replace(/<!--[\s\S]*?-->/g, '')
      for (const line of template.split('\n')) if (line.includes('—')) bad.push(`${f}: ${line.trim().slice(0, 80)}`)
      for (const m of full.matchAll(/\bt\(\s*'landingPage\.[^']+'\s*,\s*'((?:[^'\\]|\\.)*)'/g)) {
        if (m[1]!.includes('—')) bad.push(`${f}: default ${m[1]!.slice(0, 60)}`)
      }
    }
    expect(bad).toEqual([])
  })
})

describe('85-LA7: the public title is Maintainer, never founder', () => {
  const FOUNDER: Record<Loc, RegExp> = {
    en: /founder/i,
    de: /gründer/i,
    es: /fundador/i,
    fr: /fondateur/i,
    ja: /創設者|創業者/,
    ko: /창업자|설립자/,
    pt: /fundador/i,
    ru: /основател/i,
    zh: /创始人|创办人/,
  }
  for (const l of LOCALES) {
    it(`${l}: no landing string says it`, () => {
      expect(LANDING[l].filter(([, v]) => FOUNDER[l].test(v)).map(([k]) => k)).toEqual([])
    })
  }
  it('the Maintainer lines name the Maintainer (get3, ships.s10, betaProg.lead)', () => {
    const get = (l: Loc, k: string) => Object.fromEntries(LANDING[l])[k] ?? ''
    for (const k of ['betaProg.get3', 'ships.s10', 'betaProg.lead']) {
      expect(get('en', k)).toMatch(/Maintainer/)
      expect(get('de', k)).toMatch(/Maintainer/)
      expect(get('ja', k)).toMatch(/メンテナー/)
      expect(get('ko', k)).toMatch(/메인테이너/)
      expect(get('ru', k)).toMatch(/мейнтейнер/i)
      expect(get('zh', k)).toMatch(/维护者/)
    }
  })
})

describe('85-LA7: no internal label, stale count or lapsed promise on the page', () => {
  /** Tokens that read the same in every language. */
  const EVERYWHERE: Array<[string, RegExp]> = [
    ['a section label', /\bSECTION [ABC]\b/],
    ['a design-doc tag', /\bD6\b/],
    ['an internal event name', /treasury_recycle|RegistryBlacklisted/],
    ['an implementation name', /cert-writer|\bnginx\b|FSN1|NumPy|SciPy/],
    ['the retired legacy frame', /legacy[- ]frame/i],
    ['a stale count', /(?<![\d.,])(?:266|650)(?![\d.,])|3,000|5,000|100,000\+/],
    ['a container count', /(?<![\d,.])9[\s-]*(?:containers?|Container|contenedores|conteneurs|contêineres|контейнер\w*|个容器|つのコンテナ|コンテナ|개의? ?컨테이너|容器)/i],
    ['a boot time', /(?<![\d,.])90\s?(?:seconds?|Sekunden|segundos|secondes|секунд\w*|秒|초)/i],
    ['a date of the old beta', /MARCH 20|March 20/i],
  ]
  for (const [what, re] of EVERYWHERE) {
    it(`no language shows ${what}`, () => {
      const bad: string[] = []
      for (const l of LOCALES) for (const [k, v] of LANDING[l]) if (re.test(v)) bad.push(`${l}:${k}`)
      expect(bad).toEqual([])
    })
  }

  it('the English page makes none of the retired claims', () => {
    const CLAIMS = /promptly|Free\. No catch|Built from scratch|designed in-house|continuously gated|sole creator|free for testing|Free for testing|zero license cost/
    expect(LANDING.en.filter(([, v]) => CLAIMS.test(v)).map(([k]) => k)).toEqual([])
  })

  it('the funding line, the hosting line and the ISO line say what the owner decided', () => {
    const en = Object.fromEntries(LANDING.en)
    expect(en['betaEconomyBody2']).toMatch(/Every legitimate request is reviewed\./)
    expect(en['betaNotice.factA']).toBe('Hosted in Germany (Hetzner)')
    expect(en['iso.desc']).toMatch(/one known gap is tracked in the risk register/)
    expect(en['sectionC.ctaCloud']).toBe('APPLY FOR A CLOUD OPERATOR')
    expect(en['openBeta.perk2']).toMatch(/^Apply for a cloud operator/)
  })
})

describe('85-LA7: the showcase roster is off the page', () => {
  it('LandingPage.vue has no roster section, composable or decision', () => {
    const src = read('views/LandingPage.vue')
    expect(src).not.toMatch(/ag-triptych|ag-agent-card|useShowcaseRoster|data-roster|SOVEREIGN_COUNT/)
    expect(fs.existsSync(path.join(SRC, 'composables', 'useShowcaseRoster.ts'))).toBe(false)
    expect(read('services/frameHost.ts')).not.toMatch(/rosterDecision/)
  })
  it('its strings are gone from all nine bundles', () => {
    for (const l of LOCALES) {
      const lp = bundle(l).landingPage
      for (const g of ['agents', 'agentLead', 'serviceTiles', 'gccTeaser', 'infra', 'ledger', 'mobile', 'services', 'theatre']) {
        expect(lp[g], `${l}.landingPage.${g}`).toBeUndefined()
      }
      for (const k of ['sovereignAgentsEyebrow', 'sovereignAgentsH2Line1', 'sovereignAgentsH2Line2', 'sovereignAgentsLegacyNote', 'sovereignNotHere', 'rosterBadge']) {
        expect(lp.sections?.[k], `${l}.landingPage.sections.${k}`).toBeUndefined()
      }
    }
  })
  it('the capacity bar, the test-count stat and the fourth need are gone with their strings', () => {
    const src = read('views/LandingPage.vue')
    expect(src).not.toMatch(/op-capacity-bar|sdk\.stats\.testsPassing|betaProg\.need4|serviceTiles/)
    for (const l of LOCALES) {
      const lp = bundle(l).landingPage
      expect(lp.sectionC?.capA).toBeUndefined()
      expect(lp.betaProg?.need4).toBeUndefined()
      expect(lp.invariant?.s4).toBeUndefined()
      expect(lp.invariant?.s5).toBeUndefined()
    }
  })
})

describe('85-LA7: every landingPage key has a reader', () => {
  function sources(dir: string, out: string[] = []): string[] {
    for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
      const p = path.join(dir, e.name)
      if (e.isDirectory()) { if (e.name !== 'locales' && e.name !== 'node_modules') sources(p, out) }
      else if (/\.(vue|ts|js)$/.test(e.name) && !/\.test\.ts$/.test(e.name)) out.push(p)
    }
    return out
  }
  it('no key of the English landing group is unread', () => {
    const text = sources(SRC).map((f) => fs.readFileSync(f, 'utf8')).join('\n')
    const read = new Set([...text.matchAll(/landingPage\.([A-Za-z0-9_.]+)/g)].map((m) => m[1]!))
    const unread = LANDING.en.map(([k]) => k).filter(
      (k) => !read.has(k) && ![...read].some((r) => r.startsWith(`${k}.`) || k.startsWith(`${r}.`)),
    )
    expect(unread).toEqual([])
  })
  it('the nine bundles keep the same landing keys', () => {
    const en = LANDING.en.map(([k]) => k).sort()
    for (const l of LOCALES) expect(LANDING[l].map(([k]) => k).sort(), l).toEqual(en)
  })
})

describe('85-LA7: the two fragment strings read as fragments', () => {
  it('agentBundle.step3Mid opens with a comma, and the template puts no space before it', () => {
    for (const l of LOCALES) {
      const v = Object.fromEntries(LANDING[l])['agentBundle.step3Mid'] ?? ''
      expect(v, l).toMatch(/^[,，、]/)
    }
    expect(read('views/LandingPage.vue')).toMatch(/<code>docker compose up -d<\/code>\{\{ t\('landingPage\.agentBundle\.step3Mid'\) \}\}/)
  })
  it('zkp.neverTransmitted is a bare note: no leading or trailing punctuation', () => {
    for (const l of LOCALES) {
      const v = Object.fromEntries(LANDING[l])['zkp.neverTransmitted'] ?? ''
      expect(v, l).toMatch(/^[^\s,，、—·:;.]/u)
      expect(v, l).not.toMatch(/[,，、—]\s*$/u)
    }
  })
})

describe('85-LA7: the shared ledger strip no longer prints table sizes', () => {
  it('BridgeLedger.vue has no drawn-and-counted footer and its strings are gone', () => {
    const src = read('components/bridge/BridgeLedger.vue')
    expect(src).not.toMatch(/blg-foot-types|silentCount|drawnTypeCount|SILENT_BY_DESIGN/)
    for (const l of LOCALES) {
      const led = bundle(l).bridge?.ledger ?? {}
      for (const k of ['drawn', 'counted', 'footHelp']) expect(led[k], `${l}.bridge.ledger.${k}`).toBeUndefined()
    }
  })
})
