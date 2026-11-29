import { describe, it, expect } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

/**
 * V0676 76-DF: the Developers admin page offers a checkbox for EVERY admin flag the registry's flags route takes.
 *
 * The page kept its own five-flag list (the draft, the seed, the dirty check, the rows), so V0675's narrow regulator flag
 * (`admin_regulator`, 75-RO) could be granted only through the API: a frame admin opening a regulator official's permissions
 * saw no such box (found in 75-OF's hand-in). The test is for the class: it reads the admin flags out of the registry's own
 * `DeveloperAdminFlagsUpdate` schema (the body of PUT /admin/developers/{id}/admin-flags) and the page's own source, so the next
 * flag added to that schema fails here until the page carries it end to end.
 */
const HERE = __dirname
const SCHEMAS = fs.readFileSync(path.resolve(HERE, '../../../../schemas.py'), 'utf8')
const PAGE = fs.readFileSync(path.resolve(HERE, 'AdminDevelopers.vue'), 'utf8')
const LOCALES = path.resolve(HERE, '../i18n/locales')

/** The `admin_*` fields of one pydantic class in schemas.py (any bool annotation: bool or Optional[bool]). */
function schemaAdminFlags(src: string, cls: string): string[] {
  const start = src.indexOf(`class ${cls}(BaseModel):`)
  if (start < 0) return []
  const rest = src.slice(start + 10)
  const next = rest.search(/\nclass \w+\(/)
  const block = next < 0 ? rest : rest.slice(0, next)
  return [...block.matchAll(/^\s+(admin_[a-z_]+)\s*:\s*(?:Optional\[bool\]|bool\b)/gm)].map((m) => m[1])
}

/** The page's own flag list: the keys of `interface FlagSet { ... }`. */
function pageFlagSet(src: string): string[] {
  const m = src.match(/interface FlagSet \{([\s\S]*?)\n\}/)
  return m ? [...m[1].matchAll(/^\s+(admin_[a-z_]+)\s*:/gm)].map((x) => x[1]) : []
}

const FLAGS = schemaAdminFlags(SCHEMAS, 'DeveloperAdminFlagsUpdate')

describe('the admin flags the route takes (the list this test reads, and its controls)', () => {
  it('the extractor finds the six flags the route takes today, the regulator flag among them', () => {
    expect(FLAGS.length).toBeGreaterThanOrEqual(6)
    for (const f of ['admin_treasury', 'admin_support', 'admin_enforcement', 'admin_federation', 'admin_platform', 'admin_regulator']) expect(FLAGS).toContain(f)
  })

  it('the extractor sees a flag added to a schema, skips a non-flag field and stays inside its class (it can fail)', () => {
    const fake = 'class DeveloperAdminFlagsUpdate(BaseModel):\n    admin_platform: Optional[bool] = None\n    admin_newcomer: Optional[bool] = None\n    agents_unlisted_by_default: Optional[bool] = None\n\nclass Other(BaseModel):\n    admin_elsewhere: bool = False\n'
    expect(schemaAdminFlags(fake, 'DeveloperAdminFlagsUpdate')).toEqual(['admin_platform', 'admin_newcomer'])
  })
})

describe('the Developers page carries every flag end to end', () => {
  it('every flag is in the page\'s FlagSet (the draft it saves)', () => {
    const own = pageFlagSet(PAGE)
    expect(own.length).toBeGreaterThan(0)
    for (const f of FLAGS) expect(own, `${f} in interface FlagSet`).toContain(f)
  })

  it('every flag has its own checkbox bound to the draft', () => {
    for (const f of FLAGS) {
      expect(PAGE, `a checkbox v-model="flagDraft.${f}"`).toMatch(new RegExp(`<input type="checkbox"[^>]*v-model="flagDraft\\.${f}"`))
    }
  })

  it('the seed and the dirty check read the same one list (no second copy of the flag names)', () => {
    expect(PAGE).toMatch(/const FLAG_KEYS[^=]*=\s*\[/)
    const keys = PAGE.match(/const FLAG_KEYS[^=]*=\s*\[([\s\S]*?)\]/)
    const listed = keys ? [...keys[1].matchAll(/'(admin_[a-z_]+)'/g)].map((m) => m[1]) : []
    for (const f of FLAGS) expect(listed, `${f} in FLAG_KEYS`).toContain(f)
    expect(PAGE).toMatch(/FLAG_KEYS\.some\(/)
    expect(PAGE).toMatch(/FLAG_KEYS\.map\(/)
  })

  it('the regulator flag says what it opens, in every locale the page carries', () => {
    const files = fs.readdirSync(LOCALES).filter((f) => f.endsWith('.json'))
    expect(files.length).toBeGreaterThanOrEqual(9)
    for (const f of files) {
      const view = JSON.parse(fs.readFileSync(path.join(LOCALES, f), 'utf8')).adminDevelopersView
      if (!view) continue
      const text = view?.permissions?.regulatorScope
      expect(typeof text === 'string' && text.trim().length > 10, `${f}: adminDevelopersView.permissions.regulatorScope`).toBe(true)
    }
    expect(PAGE).toContain("t('adminDevelopersView.permissions.regulatorScope'")
  })
})
