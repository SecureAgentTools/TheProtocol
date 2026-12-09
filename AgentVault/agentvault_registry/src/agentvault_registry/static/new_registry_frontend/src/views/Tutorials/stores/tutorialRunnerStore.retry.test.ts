import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

/**
 * V0682 82-TW: a step with `retryWhile` asks again while the answer is one of its codes (a peer's card that has not
 * arrived yet), every `everySeconds`, for at most `upToSeconds`; the result shows the wait while it runs, and the last
 * answer decides the step. A step without it, or another code, fails on the first answer as before. The HTTP layer is
 * mocked and the clock is fake: nothing reaches a sandbox and nothing sleeps. RED on 3ccdaaf61: no step is asked again.
 */
const http = vi.hoisted(() => ({ post: vi.fn(), get: vi.fn() }))
vi.mock('@/services/api/client', () => ({ apiClient: { post: http.post, get: http.get } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ activeAgent: null, token: 'console-session' }) }))

import { useTutorialRunnerStore } from './tutorialRunnerStore'
import { allTracks } from '../data/trackDefinitions'
import type { TutorialTrack } from '../types/tutorial.types'

const executes = () => http.post.mock.calls.filter(([url]) => url === '/admin/tutorial/execute')
const answers = (codes: number[]) => {
  let i = 0
  http.post.mockImplementation(async (url: string) => {
    if (url !== '/admin/tutorial/execute') return { data: {} }
    const code = codes[Math.min(i++, codes.length - 1)]
    return { data: { status_code: code, response: code === 200 ? { did: 'did:x' } : { detail: 'Agent not found' }, response_time: 1 } }
  })
}
/** The cross-registry track with its lookup step's wait as given (undefined: none). */
function lookupTrack(retryWhile?: { statusCodes: number[]; everySeconds: number; upToSeconds: number }) {
  const t: TutorialTrack = structuredClone(allTracks.find((x) => x.id === 'cross-registry-commerce')!)
  const i = t.steps.findIndex((s) => s.id === 'xrc-receiver-on-a')
  if (retryWhile) t.steps[i].apiCall.retryWhile = retryWhile
  else delete t.steps[i].apiCall.retryWhile
  return { t, i }
}
const W = { statusCodes: [404], everySeconds: 5, upToSeconds: 90 }

describe('a step that waits for a peer\'s card asks again, bounded, and shows the wait', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    setActivePinia(createPinia())
    localStorage.clear()
    http.get.mockReset().mockResolvedValue({ data: { ready: false, sandboxes: [] } })
    http.post.mockReset()
  })
  afterEach(() => { vi.useRealTimers() })

  it('asks again on 404 and succeeds when the card arrives, showing the wait while it runs', async () => {
    answers([404, 404, 200])
    const store = useTutorialRunnerStore()
    const { t, i } = lookupTrack(W)
    store.loadTrack(t)
    store.goToStep(i)
    const run = store.executeCurrentStep()
    await vi.advanceTimersByTimeAsync(0)
    const shown = store.stepResults['xrc-receiver-on-a']
    expect(shown.status).toBe('executing')
    expect(shown.waiting).toMatchObject({ asked: 1, upToSeconds: 90 })
    expect(store.isExecuting).toBe(true)
    await vi.advanceTimersByTimeAsync(5000)
    expect(store.stepResults['xrc-receiver-on-a'].waiting).toMatchObject({ asked: 2 })
    await vi.advanceTimersByTimeAsync(5000)
    const r = await run
    expect(r.status).toBe('success')
    expect(r.response?.statusCode).toBe(200)
    expect(r.waiting).toMatchObject({ asked: 3, seconds: 10 })
    expect(executes().length).toBe(3)
    expect(store.completedStepIds.has('xrc-receiver-on-a')).toBe(true)
    expect(store.isExecuting).toBe(false)
  })

  it('stops after upToSeconds and fails with the last answer (19 asks over 90 s at 5 s)', async () => {
    answers([404])
    const store = useTutorialRunnerStore()
    const { t, i } = lookupTrack(W)
    store.loadTrack(t)
    store.goToStep(i)
    const run = store.executeCurrentStep()
    await vi.advanceTimersByTimeAsync(200_000)
    const r = await run
    expect(r.status).toBe('failed')
    expect(r.response?.statusCode).toBe(404)
    expect(executes().length).toBe(19)
    expect(r.waiting).toMatchObject({ asked: 19, seconds: 90, upToSeconds: 90 })
    expect(store.completedStepIds.has('xrc-receiver-on-a')).toBe(false)
  })

  it('a code it does not wait for fails on the first answer', async () => {
    answers([500, 200])
    const store = useTutorialRunnerStore()
    const { t, i } = lookupTrack(W)
    store.loadTrack(t)
    store.goToStep(i)
    const r = await store.executeCurrentStep()
    expect(r.status).toBe('failed')
    expect(executes().length).toBe(1)
    expect(r.waiting).toBeUndefined()
  })

  it('a step without the wait fails on the first 404, as before', async () => {
    answers([404, 200])
    const store = useTutorialRunnerStore()
    const { t, i } = lookupTrack(undefined)
    store.loadTrack(t)
    store.goToStep(i)
    const r = await store.executeCurrentStep()
    expect(r.status).toBe('failed')
    expect(executes().length).toBe(1)
  })

  it('leaving the track stops the asking', async () => {
    answers([404])
    const store = useTutorialRunnerStore()
    const { t, i } = lookupTrack(W)
    store.loadTrack(t)
    store.goToStep(i)
    const run = store.executeCurrentStep()
    await vi.advanceTimersByTimeAsync(0)
    expect(executes().length).toBe(1)
    store.loadTrack(allTracks.find((x) => x.id === 'agent-lifecycle')!)
    await vi.advanceTimersByTimeAsync(200_000)
    await run
    expect(executes().length).toBe(1)
  })

  it('the shipped lookup step waits (the track data, not a copy made here)', async () => {
    answers([404, 200])
    const store = useTutorialRunnerStore()
    const t = allTracks.find((x) => x.id === 'cross-registry-commerce')!
    store.loadTrack(t)
    store.goToStep(t.steps.findIndex((s) => s.id === 'xrc-receiver-on-a'))
    const run = store.executeCurrentStep()
    await vi.advanceTimersByTimeAsync(30_000)
    const r = await run
    expect(r.status).toBe('success')
    expect(executes().length).toBe(2)
  })
})
