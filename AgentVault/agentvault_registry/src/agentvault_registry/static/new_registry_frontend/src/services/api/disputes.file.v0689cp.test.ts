// V0689 89-CP: a file as evidence goes to the file route as a form, and comes back with its name and size, never as a row of keys.
import { beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({ post: vi.fn(), get: vi.fn() }))
vi.mock('@/services/api/client', () => ({ apiClient: { post: h.post, get: h.get }, default: { post: h.post, get: h.get } }))

import { disputesApi } from './disputes'

const row = (data: Record<string, unknown>) => ({ data: { id: 5, submitter_did: 'did:a', created_at: '2026-12-26T10:00:00Z', evidence_data: data } })
const stored = { filename: 'log.txt', mime: 'text/plain', bytes: 2048, sha256: 'x', available: true }

beforeEach(() => { h.post.mockReset(); h.get.mockReset() })

describe('a file as evidence', () => {
  it('is sent as a form, for the agent or for its owner', async () => {
    h.post.mockResolvedValue(row({ type: 'file', stored_file: stored }))
    const file = new File(['hello'], 'log.txt', { type: 'text/plain' })
    const got = await disputesApi.submitEvidenceFile('7', file, '')
    expect(h.post.mock.calls[0][0]).toBe('/disputes/7/evidence/file')
    const form = h.post.mock.calls[0][1] as FormData
    expect((form.get('file') as File).name).toBe('log.txt')
    expect(form.has('description')).toBe(false)
    expect(got.content, 'the stored file is not written out as words').toBe('')
    expect(got.file).toEqual({ name: 'log.txt', bytes: 2048, available: true })

    await disputesApi.submitEvidenceFile('7', file, 'what it shows', { agentDid: 'did:a' })
    expect(h.post.mock.calls[1][0]).toBe('/disputes/7/evidence/file/as-owner')
    const owned = h.post.mock.calls[1][1] as FormData
    expect([owned.get('description'), owned.get('agent_did')]).toEqual(['what it shows', 'did:a'])
  })

  it('says when the file is gone, and is read with the caller\'s sign-in', async () => {
    h.post.mockResolvedValue(row({ type: 'file', description: 'the log', stored_file: { ...stored, available: false } }))
    const got = await disputesApi.submitEvidenceFile('7', new File(['x'], 'a.txt'), 'the log')
    expect(got.content).toBe('the log')
    expect(got.file?.available).toBe(false)
    h.get.mockResolvedValue({ data: new Blob(['x']) })
    await disputesApi.evidenceFile('7', '5')
    expect(h.get).toHaveBeenCalledWith('/disputes/7/evidence/5/file', { responseType: 'blob' })
  })
})
