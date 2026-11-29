import { describe, it, expect, vi, beforeEach } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

const get = vi.fn()
vi.mock('./api/client', () => ({ apiClient: { get: (...a: unknown[]) => get(...a) } }))

import { authApi } from './api/auth'

/**
 * V0675 75-OF: the profile mapper keeps EVERY admin flag the registry's profile carries.
 *
 * `authApi.verify()` builds the console's user from GET /developers/me by a whitelist, so a flag it does not name is dropped
 * silently. V0675's 75-RO added `admin_regulator` to the registry's profile and to the console's `isAdmin`, but not to this
 * mapper, so an official holding ONLY that flag had `is_admin` false and no flag at all in the console: the route guard sent
 * them to Mission Control and the Regulator page never opened (found on Sandbox Regulator with a real login; the API side was right).
 *
 * The test is for the class: it reads the flag names out of the registry's own `DeveloperRead` schema (the answer GET /developers/me
 * gives), so the next flag added there fails here until the mapper names it, and it goes through the real `verify()`, not a built object.
 */
const SCHEMAS = fs.readFileSync(path.resolve(__dirname, '../../../../schemas.py'), 'utf8')

/** The `admin_*` flags (bool fields) of the schema GET /developers/me answers with. */
function profileAdminFlags(src: string): string[] {
  const start = src.indexOf('class DeveloperRead(BaseModel):')
  if (start < 0) return []
  const rest = src.slice(start + 10)
  const next = rest.search(/\nclass \w+\(/)
  const block = next < 0 ? rest : rest.slice(0, next)
  return [...block.matchAll(/^\s+(admin_[a-z_]+)\s*:\s*bool\b/gm)].map((m) => m[1])
}

beforeEach(() => get.mockReset())

describe('the admin flags the profile carries (the list the test reads, and its control)', () => {
  it('the extractor finds the six flags the profile names today, so a reader that finds none cannot pass', () => {
    const flags = profileAdminFlags(SCHEMAS)
    expect(flags.length).toBeGreaterThanOrEqual(6)
    for (const f of ['admin_treasury', 'admin_support', 'admin_enforcement', 'admin_federation', 'admin_platform', 'admin_regulator']) {
      expect(flags).toContain(f)
    }
  })

  it('the extractor sees a flag added to a schema (its own control: it can fail)', () => {
    const fake = 'class DeveloperRead(BaseModel):\n    id: int\n    admin_platform: bool = Field(default=False)\n    admin_newcomer: bool = Field(default=False)\n\nclass Other(BaseModel):\n    admin_elsewhere: bool = False\n'
    expect(profileAdminFlags(fake)).toEqual(['admin_platform', 'admin_newcomer'])
  })
})

describe('authApi.verify keeps every admin flag the profile returns', () => {
  const FLAGS = profileAdminFlags(SCHEMAS)

  it('a profile holding ONLY one flag (and not is_admin) arrives with exactly that flag, for each flag', async () => {
    expect(FLAGS.length).toBeGreaterThan(0)
    for (const only of FLAGS) {
      const data: Record<string, unknown> = { id: 7, email: 'official@example.test', name: 'Official', is_admin: false }
      for (const f of FLAGS) data[f] = f === only
      get.mockResolvedValueOnce({ data })
      const r = await authApi.verify()
      expect(r.valid).toBe(true)
      for (const f of FLAGS) {
        expect((r.user as any)[f], `${f} in the user verify() builds when the profile holds only ${only}`).toBe(f === only)
      }
    }
  })

  it('the narrow regulator flag alone is not is_admin and is not lost (the official of a regulator frame)', async () => {
    get.mockResolvedValueOnce({ data: { id: 7, email: 'official@example.test', is_admin: false, admin_regulator: true } })
    const r = await authApi.verify()
    expect((r.user as any).admin_regulator).toBe(true)
    expect((r.user as any).is_admin).toBe(false)
  })

  it('a profile that does not name a flag leaves it false, never undefined', async () => {
    get.mockResolvedValueOnce({ data: { id: 7, email: 'dev@example.test', is_admin: false } })
    const r = await authApi.verify()
    for (const f of FLAGS) expect((r.user as any)[f]).toBe(false)
  })
})
