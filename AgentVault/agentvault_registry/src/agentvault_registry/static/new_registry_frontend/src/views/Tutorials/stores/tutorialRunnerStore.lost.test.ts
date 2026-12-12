import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

/**
 * V0683 83-TU: a step whose answer never reached the page. In the V0682 walk the browser dropped two requests the console
 * had answered; the step said "Network Error", and running it again sent it again. A writing step now carries an
 * Idempotency-Key, and the page keeps the key with the exact request until an answer arrives (across a reload too), so the
 * next run asks about that send; a read says it is safe to run again. The HTTP layer is mocked: nothing is sent.
 * RED on fe0bba062: no key is sent and the step says "Network Error".
 */
const http = vi.hoisted(() => ({ post: vi.fn(), get: vi.fn() }))
vi.mock('@/services/api/client', () => ({ apiClient: { post: http.post, get: http.get } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ activeAgent: null, token: 'console-session' }) }))

import { useTutorialRunnerStore } from './tutorialRunnerStore'
import { allTracks } from '../data/trackDefinitions'
import { isSessionStep } from '../data/sandboxLogin'
import type { TutorialTrack } from '../types/tutorial.types'

const executes = () => http.post.mock.calls.filter(([url]) => url === '/admin/tutorial/execute')
const keyOf = (call: any[]) => call[2]?.headers?.['Idempotency-Key']
const answered = (data: Record<string, any> = {}) => ({ data: { status_code: 200, response: {}, response_time: 1, ...data } })
const noAnswer = () => Object.assign(new Error('Network Error'), { code: 'ERR_NETWORK' })

/** A step of a real track as the page runs it, its earlier steps counted done (so it may run), with no captures asked. */
function stepOf(method: 'GET' | 'POST') {
  for (const track of allTracks) {
    const i = track.steps.findIndex((s) => s.apiCall.method === method && !isSessionStep(s) && !s.apiCall.readOnly
      && !s.apiCall.path.startsWith('/admin/tutorial/') && !s.apiCall.retryWhile)
    if (i < 0) continue
    const t: TutorialTrack = structuredClone(track)
    t.steps[i].captures = []
    t.steps[i].validation = { successStatusCodes: [200] }
    return { t, i, step: t.steps[i] }
  }
  throw new Error(`no ${method} step`)
}

async function run(store: ReturnType<typeof useTutorialRunnerStore>, t: TutorialTrack, i: number) {
  store.loadTrack(t)
  store.goToStep(i)
  return store.executeCurrentStep()
}

describe('a step whose answer was lost', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    localStorage.clear()
    http.get.mockReset().mockResolvedValue({ data: { ready: false, sandboxes: [] } })
    http.post.mockReset()
  })

  it('says a write may have run, not "Network Error", and takes no toast for it', async () => {
    http.post.mockRejectedValue(noAnswer())
    const { t, i } = stepOf('POST')
    const r = await run(useTutorialRunnerStore(), t, i)
    expect(r.status).toBe('failed')
    expect(r.error).toMatch(/may have run/)
    expect(r.error).not.toMatch(/Network Error/)
    expect(executes()[0][2].quietNoAnswer).toBe(true)
    expect(keyOf(executes()[0])).toBeTruthy()
  })

  it('sends the same key and request again, and a new key once an answer arrived', async () => {
    const { t, i } = stepOf('POST')
    const store = useTutorialRunnerStore()
    http.post.mockRejectedValueOnce(noAnswer()).mockResolvedValue(answered())
    await run(store, t, i)
    await run(store, t, i)
    await run(store, t, i)
    const [lost, asked, fresh] = executes()
    expect(keyOf(asked)).toBe(keyOf(lost))
    expect(asked[1]).toEqual(lost[1])
    expect(keyOf(fresh)).not.toBe(keyOf(lost))
  })

  it('asks about the send after a reload too', async () => {
    const { t, i } = stepOf('POST')
    http.post.mockRejectedValueOnce(noAnswer()).mockResolvedValue(answered())
    await run(useTutorialRunnerStore(), t, i)
    setActivePinia(createPinia())
    await run(useTutorialRunnerStore(), t, i)
    const [lost, asked] = executes()
    expect(keyOf(lost)).toBeTruthy()
    expect(keyOf(asked)).toBe(keyOf(lost))
    expect(asked[1]).toEqual(lost[1])
  })

  it('keeps the key while the console cannot say whether it ran', async () => {
    const { t, i } = stepOf('POST')
    const store = useTutorialRunnerStore()
    http.post.mockResolvedValue(answered({ status_code: 0, response: null, error: 'no answer yet', outcome: 'unknown' }))
    await run(store, t, i)
    await run(store, t, i)
    const [first, second] = executes()
    expect(keyOf(first)).toBeTruthy()
    expect(keyOf(second)).toBe(keyOf(first))
  })

  it('treats a 504 from the gateway as no answer', async () => {
    const { t, i } = stepOf('POST')
    const store = useTutorialRunnerStore()
    http.post.mockRejectedValueOnce(Object.assign(new Error('Request failed with status code 504'), { response: { status: 504 } }))
      .mockResolvedValue(answered())
    const r = await run(store, t, i)
    expect(r.error).toMatch(/may have run/)
    await run(store, t, i)
    expect(keyOf(executes()[1])).toBe(keyOf(executes()[0]))
  })

  it('forgets the send on reset', async () => {
    const { t, i } = stepOf('POST')
    const store = useTutorialRunnerStore()
    http.post.mockRejectedValueOnce(noAnswer()).mockResolvedValue(answered())
    await run(store, t, i)
    store.resetTrack()
    await run(store, t, i)
    expect(keyOf(executes()[1])).not.toBe(keyOf(executes()[0]))
  })

  it('says a read is safe to run again, and sends no key', async () => {
    http.post.mockRejectedValue(noAnswer())
    const { t, i } = stepOf('GET')
    const r = await run(useTutorialRunnerStore(), t, i)
    expect(r.error).toMatch(/Run the step again/)
    expect(r.error).not.toMatch(/may have run|Network Error/)
    expect(executes()[0][2].headers).toBeUndefined()
  })
})
