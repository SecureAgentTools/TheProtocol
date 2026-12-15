import { describe, it, expect } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { createHash } from 'node:crypto'
import ts from 'typescript'

import { NOT_READ } from '@/services/landing/liveCounts'
import { i18n } from '@/i18n'

/**
 * V0685 85-LB4: the story landing page's copy, English first and then the eight translations.
 *
 *  - No em dash anywhere the story page or the showcase chat shows (the nine bundles, the sources' script strings and
 *    template text: a parser reads the strings, so a comment never counts).
 *  - The same keys, the same slots and a real translation in every bundle, for the story's own group, the registry
 *    card's regulation block, the explore card and the showcase chat's call strings.
 *  - What the owner decided: "Apply for a cloud operator", "Hosted in Germany (Hetzner)", the ISO body's one known gap,
 *    no "promptly", no founder, no count of industries on the blueprints band.
 *  - The old translations of the strings whose English moved on are gone (their fingerprints), and each new one says
 *    what the English says.
 *  - A bundle that lacks a key falls back to English, per key, through the app's own i18n instance.
 */

const SRC = path.resolve(__dirname, '..')
const LOCALES = ['en', 'de', 'es', 'fr', 'ja', 'ko', 'pt', 'ru', 'zh'] as const
const OTHERS = LOCALES.filter((l) => l !== 'en')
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

const FLAT = Object.fromEntries(LOCALES.map((l) => [l, Object.fromEntries(leaves(bundle(l)))])) as Record<Loc, Record<string, string>>

/** The groups this order translates: the story's own, the card's regulation block, the explore card, the chat's call strings. */
const GROUPS = [
  'landingStory.',
  'sovereignRegistryCard.regulation.',
  'sovereignRegistryCard.demoTitle2',
  'showcaseChat.callDidYouMean',
  'showcaseChat.callAskEg',
  'landingPage.explore.blueprints.',
]
const inGroups = (k: string) => GROUPS.some((g) => k.startsWith(g))
const KEYS = Object.keys(FLAT.en).filter(inGroups)
const STORY_KEYS = KEYS.filter((k) => k.startsWith('landingStory.'))

function walk(dir: string): string[] {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap((e) => {
    const p = path.join(dir, e.name)
    return e.isDirectory() ? walk(p) : [p]
  })
}

/** Every source the story page is made of, and the showcase chat it shows. Tests are not part of the page. */
const PAGE_SOURCES = [
  ...['components/landing/story', 'views/landing', 'services/landing', 'composables/landing'].flatMap((d) => walk(path.join(SRC, d))),
  path.join(SRC, 'components/landing/ShowcaseChat.vue'),
].filter((f) => /\.(vue|ts)$/.test(f) && !/\.test\./.test(f))

/** The em dashes a reader can see in a source: the string literals of its script and the text of its template. */
export function visibleEmDashes(file: string, source: string): string[] {
  const out: string[] = []
  const scan = (code: string, label: string) => {
    const sf = ts.createSourceFile('x.ts', code, ts.ScriptTarget.Latest, true)
    const visit = (n: ts.Node) => {
      if (
        (ts.isStringLiteral(n) || ts.isNoSubstitutionTemplateLiteral(n) || ts.isTemplateHead(n) || ts.isTemplateMiddle(n) || ts.isTemplateTail(n)) &&
        n.text.includes('—')
      ) out.push(`${label} script: ${n.text.slice(0, 80)}`)
      ts.forEachChild(n, visit)
    }
    visit(sf)
  }
  if (file.endsWith('.vue')) {
    const script = /<script[^>]*>([\s\S]*?)<\/script>/.exec(source)
    if (script) scan(script[1]!, file)
    const open = source.indexOf('<template>')
    const close = source.lastIndexOf('</template>')
    const template = open >= 0 ? source.slice(open, close).replace(/<!--[\s\S]*?-->/g, '') : ''
    for (const line of template.split('\n')) if (line.includes('—')) out.push(`${file} template: ${line.trim().slice(0, 80)}`)
  } else {
    scan(source, file)
  }
  return out
}

describe('85-LB4: no em dash on the story page or in the showcase chat', () => {
  it('the scanner sees an em dash in a script string and in template text, and not in a comment', () => {
    const vue = [
      '<template>', '  <!-- a — in a comment -->', '  <p>one — two</p>', '</template>',
      '<script setup lang="ts">', '// a — in a comment', "const a = 'x — y'", 'const b = `p ${1} — q`', '</script>',
    ].join('\n')
    expect(visibleEmDashes('x.vue', vue)).toHaveLength(3)
    expect(visibleEmDashes('y.ts', "// — only a comment\nconst k = 'plain'\n")).toEqual([])
  })

  it('the page has sources to scan (the guard is not an empty loop)', () => {
    expect(PAGE_SOURCES.length).toBeGreaterThanOrEqual(20)
    expect(PAGE_SOURCES.some((f) => f.endsWith('ShowcaseChat.vue'))).toBe(true)
    expect(PAGE_SOURCES.some((f) => f.endsWith('StoryFooter.vue'))).toBe(true)
  })

  it('no story source and not the showcase chat shows one', () => {
    const bad = PAGE_SOURCES.flatMap((f) => visibleEmDashes(path.relative(SRC, f), fs.readFileSync(f, 'utf8')))
    expect(bad).toEqual([])
  })

  for (const l of LOCALES) {
    it(`${l}: none of the story, regulation, explore or chat strings has one`, () => {
      expect(KEYS.filter((k) => FLAT[l][k]?.includes('—'))).toEqual([])
    })
  }

  it('the placeholder a count shows before it is read is an en dash', () => {
    expect(NOT_READ).toBe('–')
  })
})

describe('85-LB4: the nine bundles carry the same keys, the same slots and a real translation', () => {
  it('the English has what the order names (the guard is not an empty loop)', () => {
    expect(STORY_KEYS.length).toBeGreaterThanOrEqual(139)
    expect(KEYS.filter((k) => k.startsWith('sovereignRegistryCard.')).length).toBeGreaterThanOrEqual(98)
    expect(KEYS.filter((k) => k.startsWith('landingPage.explore.blueprints.')).length).toBe(3)
  })

  for (const l of OTHERS) {
    it(`${l}: every key is there, with the English's slots`, () => {
      const missing = KEYS.filter((k) => !(k in FLAT[l]))
      expect(missing).toEqual([])
      const slots = (s: string) => [...s.matchAll(/\{\w+\}/g)].map((m) => m[0]).sort().join(',')
      expect(KEYS.filter((k) => slots(FLAT[l][k]!) !== slots(FLAT.en[k]!))).toEqual([])
    })

    it(`${l}: it is translated, apart from the names that read the same`, () => {
      expect(KEYS.filter((k) => FLAT[l][k] === FLAT.en[k] && !NAMES.has(k))).toEqual([])
      expect(KEYS.filter((k) => FLAT[l][k] === '')).toEqual([])
    })
  }

  /** Names and product words that are the same in every language (or in a language that borrows them). */
  const NAMES = new Set([
    'landingStory.header.compliance', 'landingStory.header.docs', 'landingStory.header.journal', 'landingStory.pill.live', 'landingStory.badge.beta', 'landingStory.badge.sandbox',
    'landingStory.s3.cockpit.title', 'landingStory.s3.pocket.title',
    'landingStory.s4.physical.title', 'landingStory.s4.sdk.title', 'landingStory.s4.proxy.title', 'landingStory.s4.mcp.title',
    'landingStory.s4.tab.pip', 'landingStory.s4.tab.python', 'landingStory.s6.iso.title', 'landingStory.s6.own.door',
    'landingStory.math.eigentrust.name',
    'landingStory.get.downloads',        // V0685 85-LC6: "Downloads" is the word in German and in Brazilian Portuguese too
    'landingStory.arch.part.mtls',       // V0685 85-LC7: "SPIFFE mTLS" names a standard, the same in every language
    'landingStory.arch.part.auditor',    // "auditor" is the word in Spanish and in Portuguese too
    'landingStory.arch.part.licence',    // "licence" is the word in French too
  ])

  it('the allowlist of names holds only keys that exist', () => {
    expect([...NAMES].filter((k) => !(k in FLAT.en))).toEqual([])
  })

  it('every landingStory key has a reader in the story sources', () => {
    const all = PAGE_SOURCES.map((f) => fs.readFileSync(f, 'utf8')).join('\n')
    const unread = STORY_KEYS.filter((k) => {
      if (all.includes(`'${k}'`) || all.includes(`"${k}"`) || all.includes(`\`${k}\``)) return false
      // the status line builds landingStory.status.<wait|up|partial> from the verdict
      return !(k.startsWith('landingStory.status.') && all.includes('`landingStory.status.${'))
    })
    expect(unread).toEqual([])
  })

  it('every key the story reads by a literal exists in the English', () => {
    const all = PAGE_SOURCES.map((f) => fs.readFileSync(f, 'utf8')).join('\n')
    const used = new Set([...all.matchAll(/['"`](landingStory\.[A-Za-z0-9_.]+)['"`]/g)].map((m) => m[1]!))
    expect([...used].filter((k) => !(k in FLAT.en))).toEqual([])
  })
})

describe('85-LB4: what the owner decided, in the story and its translations', () => {
  it('the operator door says "Apply for a cloud operator", and the story says nothing is "promptly" done', () => {
    expect(FLAT.en['landingStory.s7.operator']).toBe('Apply for a cloud operator')
    const english = STORY_KEYS.map((k) => FLAT.en[k]!).join('\n')
    expect(english).not.toMatch(/promptly/i)
  })

  it('the footer names where it is hosted: Germany, with Hetzner, in every language', () => {
    expect(FLAT.en['landingStory.footer.hosting']).toBe('Hosted in Germany (Hetzner)')
    for (const l of OTHERS) expect(FLAT[l]['landingStory.footer.hosting']).toMatch(/Hetzner/)
  })

  it('the ISO body names the one known gap in the risk register, and each language says "gap"', () => {
    expect(FLAT.en['landingStory.s6.iso.body']).toMatch(/One known gap is tracked in the risk register\./)
    const GAP: Record<string, RegExp> = {
      de: /Lücke/, es: /laguna/i, fr: /lacune/i, ja: /ギャップ/, ko: /공백/, pt: /lacuna/i, ru: /пробел/i, zh: /差距/,
    }
    for (const l of OTHERS) expect(FLAT[l]['landingStory.s6.iso.body']).toMatch(GAP[l]!)
  })

  it('the story names the maintainer nowhere as a founder, in any language', () => {
    const FOUNDER: Record<Loc, RegExp> = {
      en: /founder/i, de: /gründer/i, es: /fundador/i, fr: /fondateur/i, ja: /創設者|創業者/,
      ko: /창업자|설립자/, pt: /fundador/i, ru: /основател/i, zh: /创始人|创办人/,
    }
    for (const l of LOCALES) expect(KEYS.filter((k) => FOUNDER[l].test(FLAT[l][k]!))).toEqual([])
  })

  it('no internal label, stale count or implementation name reaches a reader of the story', () => {
    const BAD = /\bSECTION [ABC]\b|\bD6\b|treasury_recycle|RegistryBlacklisted|cert-writer|\bnginx\b|FSN1|NumPy|SciPy|legacy[- ]frame|\b(?:AVT|JDAY|BVT)\b|Frame [ABC]\b/
    for (const l of LOCALES) expect(KEYS.filter((k) => BAD.test(FLAT[l][k]!))).toEqual([])
  })
})

describe('85-LB4: the blueprints band no longer types a count', () => {
  const TWENTY_ONE: Record<Loc, RegExp> = {
    en: /twenty[- ]one|\b21\b/i, de: /einundzwanzig|\b21\b/i, es: /veinti[uú]n|\b21\b/i, fr: /vingt et un|\b21\b/i,
    ja: /二十一|21|２１/, ko: /스물한|이십일|21/, pt: /vinte e um|\b21\b/i, ru: /двадцать одна|двадцати одн|\b21\b/i, zh: /二十一|21/,
  }
  const INDUSTRY: Record<Loc, RegExp> = {
    en: /^(?:industry|industries)\b/i, de: /branchen/i, es: /por sector|sectoriales/i, fr: /sectoriel/i, ja: /業種別/,
    ko: /산업별/, pt: /por setor/i, ru: /отраслев/i, zh: /行业蓝图/,
  }
  const BAND = ['landingPage.blueprints.eyebrow', 'landingPage.blueprints.statBlueprints', 'landingPage.blueprints.lead']
  const EXPLORE = ['landingPage.explore.blueprints.label', 'landingPage.explore.blueprints.desc', 'landingPage.explore.blueprints.cta']

  for (const l of LOCALES) {
    it(`${l}: the band and the explore card have no numeral and no count of industries`, () => {
      for (const k of [...BAND, ...EXPLORE]) {
        expect(FLAT[l][k], k).toBeTruthy()
        expect(TWENTY_ONE[l].test(FLAT[l][k]!), `${l} ${k}`).toBe(false)
        expect(/\d/.test(FLAT[l][k]!), `${l} ${k} has a digit`).toBe(false)
      }
      expect(INDUSTRY[l].test(FLAT[l]['landingPage.blueprints.statBlueprints']!), `${l} stat label`).toBe(false)
      expect(INDUSTRY[l].test(FLAT[l]['landingPage.blueprints.eyebrow']!), `${l} eyebrow`).toBe(false)
    })
  }

  it('the classic page and the English bundle read the same band', () => {
    const page = fs.readFileSync(path.join(SRC, 'views/LandingPage.vue'), 'utf8')
    for (const k of ['landingPage.blueprints.eyebrow', 'landingPage.blueprints.statBlueprints'] as const) {
      expect(page).toContain(`t('${k}', '${FLAT.en[k]}')`)
    }
    expect(page).toContain(`label: '${FLAT.en['landingPage.explore.blueprints.label']}'`)
    expect(page).toContain(`desc: '${FLAT.en['landingPage.explore.blueprints.desc']}'`)
  })
})

describe('85-LB4: the strings whose English moved on were translated again', () => {
  /** sha1 (12 hex) of the old translation, as it stood on the base: none of them may come back. */
  const OLD: Record<string, string> = {
  'de:zkp.body': 'b59e38c1bf41',
  'de:zkp.circuits.fairMarkupDesc': 'b47d0792187c',
  'de:zkp.circuits.accurateResourceDesc': 'e60e2288c1e3',
  'de:zkp.resultText': '83c3cd8d1baf',
  'de:details.zkp.text': '4362f02fdd59',
  'de:eigen.steps.s1d': 'f7a4663a25ff',
  'de:eigen.body': 'dfc76349c64f',
  'de:eigen.signals.attestationEffect': 'c4c637024479',
  'de:blueprints.lead': '4dc69a2aab05',
  'de:blueprints.eyebrow': '7c9ac93058c4',
  'de:blueprints.statBlueprints': '3f2d86f76022',
  'es:zkp.body': 'f99e7e4b8109',
  'es:zkp.circuits.fairMarkupDesc': '5b3fc7675cd4',
  'es:zkp.circuits.accurateResourceDesc': '122f8652d5b6',
  'es:zkp.resultText': 'b3edd53a99fe',
  'es:details.zkp.text': 'd720c607b6c7',
  'es:eigen.steps.s1d': '858f1532c37c',
  'es:eigen.body': '6f15631d5942',
  'es:eigen.signals.attestationEffect': '914fb5af7a3b',
  'es:blueprints.lead': '971aa837246d',
  'es:blueprints.eyebrow': '2a4ab77aa90a',
  'es:blueprints.statBlueprints': '9d509fed97ff',
  'fr:zkp.body': '2d1e472bd94d',
  'fr:zkp.circuits.fairMarkupDesc': '2340645ca0ce',
  'fr:zkp.circuits.accurateResourceDesc': 'c0436e8ff27d',
  'fr:zkp.resultText': '99875f66a266',
  'fr:details.zkp.text': '927ce8234b8e',
  'fr:eigen.steps.s1d': '76c6bfae10b9',
  'fr:eigen.body': 'be515fece576',
  'fr:eigen.signals.attestationEffect': '6bb5f9db7671',
  'fr:blueprints.lead': 'c6c68623821e',
  'fr:blueprints.eyebrow': 'e84da7ff67af',
  'fr:blueprints.statBlueprints': '07ff34884207',
  'ja:zkp.body': '84a8f71884b2',
  'ja:zkp.circuits.fairMarkupDesc': 'b7e830912fc0',
  'ja:zkp.circuits.accurateResourceDesc': 'ce62f5c85998',
  'ja:zkp.resultText': '5def7208c905',
  'ja:details.zkp.text': 'f4fbe23100bc',
  'ja:eigen.steps.s1d': 'dba41e0bea00',
  'ja:eigen.body': '55f2abb44c8c',
  'ja:eigen.signals.attestationEffect': 'd268cf2d7236',
  'ja:blueprints.lead': 'c449443d153d',
  'ja:blueprints.eyebrow': 'ade54f554393',
  'ja:blueprints.statBlueprints': 'ade54f554393',
  'ko:zkp.body': 'b2e1754b8fa1',
  'ko:zkp.circuits.fairMarkupDesc': '3370d110595d',
  'ko:zkp.circuits.accurateResourceDesc': '6292922d3227',
  'ko:zkp.resultText': 'd5a964606902',
  'ko:details.zkp.text': '00697ad29111',
  'ko:eigen.steps.s1d': '082c8227b7fe',
  'ko:eigen.body': '47a0843aac7d',
  'ko:eigen.signals.attestationEffect': 'b9416793a1eb',
  'ko:blueprints.lead': '1793ad90bc99',
  'ko:blueprints.eyebrow': 'd5cb6dede577',
  'ko:blueprints.statBlueprints': 'd5cb6dede577',
  'pt:zkp.body': 'eb305c94a662',
  'pt:zkp.circuits.fairMarkupDesc': '8d6183d811df',
  'pt:zkp.circuits.accurateResourceDesc': 'd2a9f9ac932a',
  'pt:zkp.resultText': 'bcf3ebd9b34c',
  'pt:details.zkp.text': '1fb3be4ccce7',
  'pt:eigen.steps.s1d': '4e5e490d73d4',
  'pt:eigen.body': 'b1ca0df39f7b',
  'pt:eigen.signals.attestationEffect': '0fc73a37aaea',
  'pt:blueprints.lead': 'd1ceb09ce8a0',
  'pt:blueprints.eyebrow': '28d4f768a442',
  'pt:blueprints.statBlueprints': 'f63fc6e392db',
  'ru:zkp.body': '63b9fe909fce',
  'ru:zkp.circuits.fairMarkupDesc': 'e5c4f3cd98d6',
  'ru:zkp.circuits.accurateResourceDesc': '73b90d2b32d7',
  'ru:zkp.resultText': 'fe6376cbe800',
  'ru:details.zkp.text': 'c21817fced56',
  'ru:eigen.steps.s1d': '99cc4d7fb4e5',
  'ru:eigen.body': 'b0f01fd210e9',
  'ru:eigen.signals.attestationEffect': '5d8b695c2c50',
  'ru:blueprints.lead': 'c23c07d993d1',
  'ru:blueprints.eyebrow': 'c129643263e9',
  'ru:blueprints.statBlueprints': '20576b1f84d7',
  'zh:zkp.body': 'b91407e9eae0',
  'zh:zkp.circuits.fairMarkupDesc': 'e9803295920b',
  'zh:zkp.circuits.accurateResourceDesc': '2eea8057959f',
  'zh:zkp.resultText': 'e9767ee0af1e',
  'zh:details.zkp.text': '4e0a1534a77a',
  'zh:eigen.steps.s1d': 'c0ad1bd65ae2',
  'zh:eigen.body': 'b1b47edcc5b2',
  'zh:eigen.signals.attestationEffect': '521171082203',
  'zh:blueprints.lead': '9e4d59d64555',
  'zh:blueprints.eyebrow': '44dc629a9455',
  'zh:blueprints.statBlueprints': '44dc629a9455'
  }
  const sha = (s: string) => createHash('sha1').update(s).digest('hex').slice(0, 12)

  it('no old translation is left (the fingerprints cover 11 strings in 8 languages)', () => {
    expect(Object.keys(OLD)).toHaveLength(88)
    const back = Object.keys(OLD).filter((id) => {
      const [l, key] = id.split(':') as [Loc, string]
      return sha(FLAT[l][`landingPage.${key}`] ?? '') === OLD[id]
    })
    expect(back).toEqual([])
  })

  it('reputation is built from transfers and dispute rulings, and no language adds zero-knowledge attestations', () => {
    for (const l of LOCALES) {
      expect(FLAT[l]['landingPage.eigen.steps.s1d'], l).not.toMatch(/ZKP/)
      expect(FLAT[l]['landingPage.eigen.steps.s1d'], l).toMatch(/\+1/)
      expect(FLAT[l]['landingPage.eigen.steps.s1d'], l).toMatch(/±3/)
      expect(FLAT[l]['landingPage.eigen.body'], l).not.toMatch(/ZKP/)
    }
  })

  it('the attestation effect says +1, once per circuit and UTC day, outside the trust matrix', () => {
    for (const l of LOCALES) {
      expect(FLAT[l]['landingPage.eigen.signals.attestationEffect'], l).toMatch(/\+1/)
      expect(FLAT[l]['landingPage.eigen.signals.attestationEffect'], l).toMatch(/UTC/)
    }
  })

  it('the proof result reads price against cost and the cap, not a policy_max the English dropped', () => {
    for (const l of LOCALES) {
      expect(FLAT[l]['landingPage.zkp.resultText'], l).toMatch(/≤/)
      expect(FLAT[l]['landingPage.zkp.resultText'], l).toMatch(/\(1 \+ /)
      expect(FLAT[l]['landingPage.zkp.resultText'], l).not.toMatch(/policy_max/)
    }
  })

  it('the three proof descriptions do not claim a witness or a policy maximum the English no longer states', () => {
    const PRIVATE_WITNESS = /Zeuge|testigo|témoin|ウィットネス|증인|testemunha|свидетел|见证|witness/i
    for (const l of LOCALES) {
      for (const k of ['landingPage.zkp.circuits.fairMarkupDesc', 'landingPage.zkp.circuits.accurateResourceDesc', 'landingPage.zkp.body', 'landingPage.details.zkp.text']) {
        expect(FLAT[l][k], `${l} ${k}`).not.toMatch(PRIVATE_WITNESS)
      }
    }
  })
})

describe('85-LB4: a bundle that lacks a string falls back to English, one string at a time', () => {
  const g = i18n.global as any
  const withBundle = (l: Loc, edit: (b: Record<string, any>) => void, run: () => void) => {
    const b = bundle(l)
    edit(b)
    g.setLocaleMessage(l, b)
    g.locale = l
    try { run() } finally { g.locale = 'en'; g.setLocaleMessage(l, {}) }
  }

  it('the app falls back to English', () => {
    expect(g.fallbackLocale).toBe('en')
  })

  it('a key missing from a bundle reads the English, and a key it has reads its own language', () => {
    withBundle('de', (b) => { delete b.landingStory.s1.lead }, () => {
      expect(g.t('landingStory.s1.lead')).toBe(FLAT.en['landingStory.s1.lead'])
      expect(g.t('landingStory.s1.title')).toBe(FLAT.de['landingStory.s1.title'])
      expect(FLAT.de['landingStory.s1.title']).not.toBe(FLAT.en['landingStory.s1.title'])
    })
  })

  it('a bundle that has no story group at all reads the whole story in English', () => {
    for (const l of OTHERS) {
      withBundle(l, (b) => { delete b.landingStory }, () => {
        const plain = STORY_KEYS.filter((k) => !/\{\w+\}/.test(FLAT.en[k]!))
        expect(plain.length).toBeGreaterThan(100)
        expect(plain.filter((k) => g.t(k) !== FLAT.en[k]), l).toEqual([])
      })
    }
  })
})
