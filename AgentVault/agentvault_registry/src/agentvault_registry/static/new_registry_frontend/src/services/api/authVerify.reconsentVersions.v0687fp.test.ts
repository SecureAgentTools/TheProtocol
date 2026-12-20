/**
 * V0687 87-FP B2: the profile mapper is a whitelist; the version and the day of each open document ride the same answer that names it.
 * BASE: the three fields were dropped here, so the notice could not read them.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({ data: {} as any }))
vi.mock('./client', () => ({ apiClient: { get: vi.fn(async () => ({ data: h.data })), post: vi.fn(), defaults: { headers: { common: {} } } }, default: {} }))

import fs from 'node:fs'
import path from 'node:path'
import { authApi } from '@/services/api/auth'

const profile = (extra: any = {}) => ({ id: 7, email: 'a@b.test', name: 'A', is_admin: false, is_verified: true, created_at: '2026-01-01T00:00:00Z',
  tos_current_version: '2.7', tos_reconsent_required: true, reconsent_documents: ['terms', 'operators'], ...extra })

describe('the profile the console keeps', () => {
  beforeEach(() => { h.data = profile() })
  it('keeps the version and the day of each open document (BASE: dropped)', async () => {
    h.data = profile({ reconsent_versions: { terms: '2.7', operators: '2.9' }, reconsent_effective: { terms: '2027-01-20', operators: '2027-01-20' },
                       reconsent_effective_label: { terms: '20 January 2027', operators: '20 January 2027' } })
    const u: any = (await authApi.verify())?.user
    expect(u.reconsent_versions).toEqual({ terms: '2.7', operators: '2.9' })
    expect(u.reconsent_effective_label.operators).toBe('20 January 2027')
    expect(u.reconsent_effective.terms).toBe('2027-01-20')
  })
  it('an older registry sends none: empty, never undefined, never a thrown error', async () => {
    const u: any = (await authApi.verify())?.user
    expect(u.reconsent_versions).toEqual({}); expect(u.reconsent_effective).toEqual({}); expect(u.reconsent_effective_label).toEqual({})
  })
  it('anything that is not a map of non-empty strings is dropped', async () => {
    h.data = profile({ reconsent_versions: { terms: 2.7, operators: '', ok: '2.9', nested: { a: 1 } }, reconsent_effective: ['x'], reconsent_effective_label: 'text' })
    const u: any = (await authApi.verify())?.user
    expect(u.reconsent_versions).toEqual({ ok: '2.9' }); expect(u.reconsent_effective).toEqual({}); expect(u.reconsent_effective_label).toEqual({})
  })
})

describe('the class: every reconsent field the registry\'s profile declares reaches the console', () => {
  it('reads the names out of DeveloperRead (the answer GET /developers/me gives), so the next one added there fails here until it is mapped', async () => {
    const src = fs.readFileSync(path.resolve(__dirname, '../../../../../schemas.py'), 'utf8')
    const start = src.indexOf('class DeveloperRead(BaseModel):')
    expect(start, 'the schema was found').toBeGreaterThan(-1)
    const rest = src.slice(start + 10)
    const block = rest.slice(0, rest.search(/\nclass \w+\(/) > 0 ? rest.search(/\nclass \w+\(/) : undefined)
    const names = [...block.matchAll(/^\s+(reconsent_[a-z_]+)\s*:/gm)].map((m) => m[1])
    expect(names.length, 'a reader that finds none cannot pass').toBeGreaterThanOrEqual(4)
    h.data = profile({ reconsent_documents: ['terms'], reconsent_versions: { terms: '2.7' }, reconsent_effective: { terms: 'd' }, reconsent_effective_label: { terms: 'l' } })
    const u: any = (await authApi.verify())?.user
    for (const n of names) expect(u, n).toHaveProperty(n)
  })
})
