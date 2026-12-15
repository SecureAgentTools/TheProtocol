/**
 * V0685 85-DB: the opening notes of the audit-grants chapter (42), the regulator-frame chapter (43), the regulator
 * officials' guide (44) and the auditor's guide (45), and View 11 of the architecture chapter (35), state no frame's
 * switch. Each frame decides, and its public registry-config says which; the notes name only the keys the registry's
 * public configuration publishes, and each key is found in the code that publishes it.
 *
 * Held here so a later edit cannot put "switched off on the production frames" back (it was true when written, and was
 * not true any more once a frame turned the feature on), and cannot name a key the configuration does not publish.
 */
import { describe, it, expect } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import auditGrants from '@/assets/docs/oracle/42_audit_grants.md?raw'
import regulatorFrame from '@/assets/docs/oracle/43_regulator_frame.md?raw'
import officialsGuide from '@/assets/docs/oracle/44_regulator_officials_guide.md?raw'
import auditorGuide from '@/assets/docs/oracle/45_auditor_guide.md?raw'
import architecture from '@/assets/docs/oracle/35_architecture.md?raw'

const HERE = path.dirname(new URL(import.meta.url).pathname)
// …/agentvault_registry/static/new_registry_frontend/src/composables/docs -> …/agentvault_registry (the package)
const PKG = path.resolve(HERE, '../../../../..')
const read = (rel: string): string => fs.readFileSync(path.join(PKG, rel), 'utf8')

/** The first blockquote of a page: its opening note. */
function openingNote(md: string): string {
  const lines = md.split('\n')
  const start = lines.findIndex((l) => l.startsWith('> '))
  if (start < 0) return ''
  const out: string[] = []
  for (let i = start; i < lines.length && lines[i].startsWith('>'); i++) out.push(lines[i].replace(/^>\s?/, ''))
  return out.join(' ')
}

/** The quoted names of a module-level tuple, `NAME = ( "a", "b", … )`, with the comments left out. */
function tupleNames(src: string, name: string): string[] {
  const m = new RegExp(`^${name}\\s*=\\s*\\(([\\s\\S]*?)^\\)`, 'm').exec(src)
  if (!m) return []
  return [...m[1].replace(/#.*$/gm, '').matchAll(/"([a-z_]+)"/g)].map((x) => x[1])
}

/** Every backticked lower-case snake_case name in a note: the keys it names. */
function keysNamed(note: string): string[] {
  return [...new Set([...note.matchAll(/`([a-z]+(?:_[a-z]+)+)`/g)].map((m) => m[1]))]
}

const POSTURE = read('services/registry_card_posture.py')
const MAIN = read('main.py')
const POSTURE_KEYS = tupleNames(POSTURE, 'POSTURE_KEYS')
const REGULATION_KEYS = tupleNames(POSTURE, 'REGULATION_POSTURE_KEYS')
// the keys /api/v1/public/registry-config publishes from these two readers (main.py spreads both into its answer)
const PUBLISHED = new Set([...POSTURE_KEYS, ...REGULATION_KEYS])

const PAGES = [
  { name: '42 audit grants', md: auditGrants, keys: ['audit_grants_enabled'], envs: ['AUDIT_GRANTS_MODE'] },
  { name: '43 regulator frame', md: regulatorFrame, keys: ['regulator_role_enabled', 'regulatory_certificates_mode'], envs: [] as string[] },
  { name: '44 regulator officials guide', md: officialsGuide, keys: ['regulator_role_enabled', 'regulatory_certificates_mode'], envs: ['REGULATOR_ROLE_ENABLED', 'REGULATORY_CERTIFICATES_MODE'] },
  { name: '45 auditor guide', md: auditorGuide, keys: ['audit_grants_enabled'], envs: ['AUDIT_GRANTS_MODE'] },
]

/** What a note may not say: a frame's switch (the old sentence, "for now", a frame named as running or holding the feature). */
const SWITCH_STATEMENTS: Array<[string, RegExp]> = [
  ['switched off', /switched off/i],
  ['for now', /for now/i],
  ['on the production or sandbox frames', /\bon the (?:production|sandbox) frames?\b/i],
  ['a production or sandbox frame running it', /\b(?:production|sandbox) frames? (?:runs?|holds?|has|have|serves?)\b/i],
  ['EU or ASIA named', /\b(?:EU|ASIA)\b/],
]

describe('the code that publishes the keys', () => {
  it('the posture and the regulation readers list keys (the parser reads the real files)', () => {
    expect(POSTURE_KEYS.length).toBeGreaterThan(10)
    expect(REGULATION_KEYS).toEqual(['jurisdiction_mode', 'regulatory_certificates_mode'])
  })

  it('the public registry-config answers with both readers', () => {
    expect(MAIN).toMatch(/\*\*\(await _posture_fields\(\)\)/)
    expect(MAIN).toMatch(/\*\*_regulation_fields\(\)/)
  })

  it('the posture reader builds each key it lists, from the function the feature itself reads', () => {
    expect(POSTURE).toMatch(/"audit_grants_enabled": audit_grants_enabled\(\)/)
    expect(POSTURE).toMatch(/"regulator_role_enabled": bool\(await regulator_role\.holds_role\(\)\)/)
    expect(POSTURE).toMatch(/"regulatory_certificates_mode": regulatory_certificates\.mode\(\)/)
  })
})

describe.each(PAGES)('chapter $name: the opening note', ({ md, keys, envs }) => {
  const note = openingNote(md)

  it('has an opening note', () => {
    expect(note.length).toBeGreaterThan(100)
  })

  it('states no frame\'s switch: not "switched off on the production frames", and no frame named as running it', () => {
    expect(md).not.toMatch(/switched off on the production frames/i)
    for (const [what, re] of SWITCH_STATEMENTS) expect(note, what).not.toMatch(re)
  })

  it('says that each frame decides, and where the frame says it', () => {
    expect(note).toMatch(/^\*\*Each frame decides\b/)
    expect(note).toMatch(/decision on each frame/i)
    expect(note).toMatch(/registry-config/)
  })

  it('names the keys its feature publishes', () => {
    for (const k of keys) expect(note).toContain(`\`${k}\``)
  })

  it('names no key that the public registry-config does not publish', () => {
    for (const k of keysNamed(note)) expect(PUBLISHED.has(k), `${k} is not a key of POSTURE_KEYS or REGULATION_POSTURE_KEYS`).toBe(true)
  })

  it('keeps what the page says about the defaults', () => {
    expect(note).toMatch(/default(?:s)? to off/)
    for (const e of envs) expect(note).toContain(`\`${e}\``)
  })
})

describe('the audit-grants chapter: the switch it names is the one the code reads', () => {
  it('AUDIT_GRANTS_MODE is read by the audit-grants service, and "on" is what serves the rail', () => {
    const svc = read('services/audit_grants.py')
    expect(svc).toMatch(/AUDIT_GRANTS_MODE/)
    expect(svc).toMatch(/def enabled\(\) -> bool:\s+return mode\(\) == "on"/)
  })
})

describe('View 11 of the architecture chapter', () => {
  const start = architecture.indexOf('\n## View 11')
  const end = architecture.indexOf('\n## ', start + 10)
  const view = architecture.slice(start, end < 0 ? undefined : end)
  const intro = view.split('\n\n')[1] ?? ''

  it('is found, with its introduction', () => {
    expect(view.length).toBeGreaterThan(2000)
    expect(intro).toMatch(/Three layers sit on top/)
  })

  it('states no frame\'s switch, in its introduction or anywhere in the view', () => {
    expect(architecture).not.toMatch(/switched off on the production frames/i)
    for (const [what, re] of SWITCH_STATEMENTS) expect(view, what).not.toMatch(re)
  })

  it('says each frame decides, and names the four keys the registry-config publishes for the three layers', () => {
    expect(intro).toMatch(/Each frame decides whether each of the three is on/)
    for (const k of ['compliance_packs_mode', 'audit_grants_enabled', 'regulator_role_enabled', 'regulatory_certificates_mode']) {
      expect(intro).toContain(`\`${k}\``)
    }
  })

  it('names no key the public registry-config does not publish', () => {
    for (const k of keysNamed(intro)) expect(PUBLISHED.has(k), `${k} is not a key of POSTURE_KEYS or REGULATION_POSTURE_KEYS`).toBe(true)
  })

  it('keeps the switches it named and the defaults its table row states', () => {
    for (const e of ['COMPLIANCE_PACKS_MODE', 'AUDIT_GRANTS_MODE']) expect(intro).toContain(`\`${e}\``)
    expect(view).toMatch(/off by default/)
  })
})
