import { describe, it, expect, beforeEach, vi } from 'vitest'
vi.mock('@/services/api/client', () => ({ apiClient: { get: vi.fn() } }))
import { apiClient } from '@/services/api/client'
import { discoveryService } from './discovery'

/**
 * V0685 85-LA2: the landing asks the registry for its own selection (selection=landing: the frame's pins, then its
 * rule); /explore's request stays the one it was. RED on 43a92ea8f: the query never carried a selection.
 */
const answer = (data: unknown) => (apiClient.get as any).mockResolvedValueOnce({ data })
const sent = (): Record<string, unknown> => (apiClient.get as any).mock.calls.at(-1)[1].params

beforeEach(() => (apiClient.get as any).mockReset())

describe('discover() and the landing selection (V0685 85-LA2)', () => {
  it('asks for the landing selection when the page names it', async () => {
    answer({ items: [], total: 0 })
    await discoveryService.discover({ selection: 'landing', sort: 'proven', limit: 30 })
    expect(sent().selection).toBe('landing')
    expect((apiClient.get as any).mock.calls.at(-1)[0]).toBe('/agent-cards/discover')
  })

  it("leaves /explore's request as it was: no selection, its own sort", async () => {
    answer({ items: [], total: 0 })
    await discoveryService.discover({ sort: 'proven', limit: 30, offset: 0 })
    expect('selection' in sent()).toBe(false)
    expect(sent()).toEqual({ limit: 30, offset: 0, sort: 'proven' })
  })

  it('sends no selection the registry does not know', async () => {
    answer({ items: [], total: 0 })
    await discoveryService.discover({ selection: 'other' as any, sort: 'proven' })
    expect('selection' in sent()).toBe(false)
  })
})
