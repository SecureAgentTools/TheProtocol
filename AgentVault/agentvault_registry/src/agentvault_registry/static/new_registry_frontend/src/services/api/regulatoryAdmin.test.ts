// V0674 74-RF2: the certified frame's admin routes, as the console calls them: the certificates this frame holds and the frame's regulator binding.
import { describe, it, expect, vi, beforeEach } from 'vitest'

const h = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn(), del: vi.fn() }))
vi.mock('./client', () => ({ apiClient: { get: h.get, put: h.put, delete: h.del } }))

import { regulatoryAdminApi, refusalWords } from './regulatoryAdmin'

beforeEach(() => { h.get.mockReset(); h.put.mockReset(); h.del.mockReset() })

describe('the held certificates', () => {
  it('reads /admin/regulatory-certificates/held and returns the frame\'s mode with the list', async () => {
    h.get.mockResolvedValue({ data: { mode: 'shadow', certificates: [{ hash: 'h' }] } })
    const r = await regulatoryAdminApi.held()
    expect(h.get).toHaveBeenCalledWith('/admin/regulatory-certificates/held')
    expect(r).toEqual({ available: true, mode: 'shadow', certificates: [{ hash: 'h' }] })
  })
  it('a 404 is "not switched on here", never an empty list of certificates', async () => {
    h.get.mockRejectedValue({ response: { status: 404, data: { code: 'not_found', detail: 'Not Found' } } })
    expect(await regulatoryAdminApi.held()).toEqual({ available: false, mode: 'off', certificates: [] })
  })
  it('any other failure is thrown, so the view says it could not read (not "none")', async () => {
    h.get.mockRejectedValue({ response: { status: 500, data: {} } })
    await expect(regulatoryAdminApi.held()).rejects.toBeTruthy()
  })
})

describe('the regulator binding', () => {
  it('reads its status', async () => {
    h.get.mockResolvedValue({ data: { stored: false, path: '/.well-known/x' } })
    expect(await regulatoryAdminApi.binding()).toEqual({ stored: false, path: '/.well-known/x' })
    expect(h.get).toHaveBeenCalledWith('/admin/federation/regulator-binding')
  })
  it('stores the document EXACTLY as pasted: the registry keeps and serves the bytes, so nothing may re-encode them', async () => {
    h.put.mockResolvedValue({ data: { stored: true, sha256: 'abc' } })
    const doc = '{\n  "payload": {"trust_domain": "a"},\n  "signature": "s"\n}\n'
    await regulatoryAdminApi.putBinding(doc)
    const [url, body, cfg] = h.put.mock.calls[0]
    expect(url).toBe('/admin/federation/regulator-binding')
    expect(body).toBe(doc)
    expect(cfg.headers['Content-Type']).toBe('application/json')
    expect(cfg.transformRequest[0](body)).toBe(doc)
  })
  it('removes it', async () => {
    h.del.mockResolvedValue({ data: { removed: true } })
    expect(await regulatoryAdminApi.deleteBinding()).toEqual({ removed: true })
    expect(h.del).toHaveBeenCalledWith('/admin/federation/regulator-binding')
  })
})

describe('a refusal is shown as the API words it', () => {
  it('prefers the sentence the route gave', () => {
    expect(refusalWords({ response: { data: { detail: 'the regulator role is not switched on here (REGULATOR_ROLE_ENABLED)' } } }, 'x'))
      .toBe('the regulator role is not switched on here (REGULATOR_ROLE_ENABLED)')
  })
  it('reads the RFC 7807 title when there is no detail, and the fallback when there is neither', () => {
    expect(refusalWords({ response: { data: { title: 'Forbidden' } } }, 'x')).toBe('Forbidden')
    expect(refusalWords({ response: { data: {} } }, 'That did not work.')).toBe('That did not work.')
    expect(refusalWords(null, 'That did not work.')).toBe('That did not work.')
  })
  it('never draws an object: a structured detail becomes its message text or the fallback', () => {
    expect(refusalWords({ response: { data: { detail: [{ msg: 'field required' }] } } }, 'x')).toBe('field required')
    expect(refusalWords({ response: { data: { detail: { a: 1 } } } }, 'fallback')).toBe('fallback')
  })
})
