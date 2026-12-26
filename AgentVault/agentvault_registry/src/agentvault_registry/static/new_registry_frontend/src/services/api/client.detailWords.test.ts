/**
 * V0688 87-FU: a refusal whose detail the registry raised as an OBJECT reaches the console as text with braces, and the lines that show
 * `detail` as it came would show that text. Through the real apiClient (its interceptors run, an adapter stands in for the network):
 *  - an object, or an object encoded as text, becomes its own sentence on `detail`, once, before any view reads it;
 *  - the structure stays on `detailObject`, so the readers that branch on its fields (serverRefusal, the blockers lists) still get it;
 *  - an object with no sentence reads as its code in words; an object with neither is left as it came; a sentence is not touched.
 * BASE (f7c4f65a0): `detail` stayed the encoded object.
 */
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { AxiosError, type AxiosRequestConfig, type InternalAxiosRequestConfig } from 'axios'

let apiClient: any
let errorHandler: any
let ui: any

beforeAll(async () => {
  const { setActivePinia, createPinia } = await import('pinia')
  setActivePinia(createPinia())
  ;({ apiClient } = await import('@/services/api/client'))
  ;({ errorHandler } = await import('@/utils/errorHandler'))
  ui = (await import('@/stores/ui')).useUIStore()
}, 30_000)

beforeEach(() => {
  vi.spyOn(errorHandler, 'handleError').mockImplementation(() => {})
  vi.spyOn(ui, 'showWarning').mockImplementation(() => {})
  vi.spyOn(ui, 'showError').mockImplementation(() => {})
})
afterEach(() => { vi.restoreAllMocks() })

const refused = (status: number, detail: unknown) => async (cfg: AxiosRequestConfig) => {
  throw new AxiosError(`Request failed with status code ${status}`, 'ERR_BAD_REQUEST', cfg as InternalAxiosRequestConfig, null,
    { data: { detail, error: { detail } }, status, statusText: 'x', headers: {}, config: cfg as InternalAxiosRequestConfig })
}
async function met(status: number, detail: unknown): Promise<any> {
  try {
    await apiClient.post('/some/route', {}, { adapter: refused(status, detail), expectedStatuses: [status] })
  } catch (e: any) {
    return e
  }
  throw new Error('the refusal did not reach the caller')
}

describe('a detail that is no sentence reaches every view as one', () => {
  it('an object encoded as text: its message on `detail`, its structure on `detailObject`', async () => {
    const obj = { error: 'not_deniable', message: 'This prompt cannot be declined.', blockers: [{ kind: 'x' }] }
    const e = await met(409, JSON.stringify(obj))
    expect(e.response.data.detail).toBe('This prompt cannot be declined.')
    expect(e.response.data.detail).not.toContain('{')
    expect(e.response.data.detailObject).toEqual(obj)
  })

  it('an object that was not encoded: the same', async () => {
    const e = await met(409, { reason: 'The treaty is draining.', code: 'treaty_draining' })
    expect(e.response.data.detail).toBe('The treaty is draining.')
    expect(e.response.data.detailObject.code).toBe('treaty_draining')
  })

  it('an object with no sentence reads as its code in words; with no code it is left as it came', async () => {
    const e = await met(403, JSON.stringify({ error: 'held_release_unchecked' }))
    expect(e.response.data.detail).toBe('Held release unchecked')
    const raw = JSON.stringify({ unrelated: 1 })
    expect((await met(403, raw)).response.data.detail).toBe(raw)
  })

  it('a sentence is not touched and keeps no structure', async () => {
    const e = await met(404, 'Device not found')
    expect(e.response.data.detail).toBe('Device not found')
    expect(e.response.data.detailObject).toBeUndefined()
    const braces = await met(404, 'Not {found}')   // braces inside a sentence are no object
    expect(braces.response.data.detail).toBe('Not {found}')
  })

  it('the readers that branch on the structure still get it', async () => {
    const { serverRefusal, refusalMessage } = await import('@/services/api/refusal')
    const { parseBlockers } = await import('@/services/api/jurisdictionAdmin')
    const e = await met(409, JSON.stringify({ error: 'held_release_unchecked', message: 'Check it first.', blockers: [{ id: 1 }] }))
    expect(serverRefusal(e).error).toBe('held_release_unchecked')
    expect(refusalMessage(e)).toBe('Check it first.')
    expect(parseBlockers(e)).toEqual([{ id: 1 }])
  })

  it('a refusal before this change (the text, no `detailObject`) still reads through the parse', async () => {
    const { serverRefusal } = await import('@/services/api/refusal')
    const old = { response: { status: 409, data: { detail: JSON.stringify({ error: 'a_code', message: 'A sentence.' }) } } }
    expect(serverRefusal(old).error).toBe('a_code')
  })
})
