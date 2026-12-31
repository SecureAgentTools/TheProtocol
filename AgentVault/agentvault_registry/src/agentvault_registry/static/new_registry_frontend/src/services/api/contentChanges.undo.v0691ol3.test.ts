import { describe, it, expect, vi, beforeEach } from 'vitest'

const h = vi.hoisted(() => ({ post: vi.fn() }))
vi.mock('./client', () => ({ apiClient: { post: h.post } }))

import { takenBackOf, undoContentChange } from './contentChanges'

/** 91-OL3 (DESIGN_91OL.md, its last section): the registry names the parts of a look it takes back; a refused proposal names the part it took. */
beforeEach(() => { h.post.mockReset(); h.post.mockResolvedValue({ data: { id: 'ct_1' } }) })

describe('the undo of a content change', () => {
  it('sends the parts the registry takes back, and none when it names none', async () => {
    await undoContentChange('ct_1', 'Misleading', ['tagline'])
    expect(h.post.mock.calls[0].slice(0, 2)).toEqual(['/content-changes/ct_1/undo', { reason: 'Misleading', parts: ['tagline'] }])
    await undoContentChange('ct_1', '')
    expect(h.post.mock.calls[1][1]).toEqual({ reason: '' })
  })
  it('reads the part a refusal names, and none from an older registry', () => {
    expect(takenBackOf({ response: { data: { taken_back: { at: '2026-12-28', reason: 'x', part: 'logo' } } } })).toEqual({ at: '2026-12-28', reason: 'x', part: 'logo' })
    expect(takenBackOf({ response: { data: { taken_back: { at: '2026-12-28', reason: 'x' } } } })).toEqual({ at: '2026-12-28', reason: 'x', part: '' })
    expect(takenBackOf({ response: { data: { detail: 'no' } } })).toBe(null)
  })
})
