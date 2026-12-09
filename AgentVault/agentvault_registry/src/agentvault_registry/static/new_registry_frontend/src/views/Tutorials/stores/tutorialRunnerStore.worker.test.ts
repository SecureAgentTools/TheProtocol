import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

/**
 * V0682 82-TW: the Guild refuses an order that would pay the poster's own developer, so the Guild agreed-test track's worker
 * needs another developer than its poster. Its worker step opens the person's second sandbox account (the worker's, made on the
 * console's server: POST /admin/tutorial/session?role=worker) and the page holds only its marker, `session:a:worker`; the
 * worker's own steps run on that marker, the poster's on `session:a`. The HTTP layer is mocked: nothing reaches a sandbox.
 * RED on 3ccdaaf61: the worker step opened the person's one session again, so poster and worker were one developer.
 */
const http = vi.hoisted(() => ({ post: vi.fn(), get: vi.fn() }))
vi.mock('@/services/api/client', () => ({ apiClient: { post: http.post, get: http.get } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ activeAgent: null, token: 'console-session' }) }))

import { useTutorialRunnerStore } from './tutorialRunnerStore'
import { allTracks } from '../data/trackDefinitions'
import { tutorialApiService } from '../services/tutorialApiService'

const guild = allTracks.find((t) => t.id === 'guild-agreed-test')!
const at = (id: string) => guild.steps.findIndex((s) => s.id === id)
const sandboxes = [{ registry: 'a', name: 'Sandbox Alpha', public_url: 'https://sandbox-a.example' }]
const sessionPosts = () => http.post.mock.calls.filter(([url]) => url === '/admin/tutorial/session')
const executes = () => http.post.mock.calls.filter(([url]) => url === '/admin/tutorial/execute').map(([, body]) => body)

describe('the guild track\'s worker runs on a second account of the person\'s own', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    localStorage.clear()
    http.get.mockReset().mockResolvedValue({ data: { ready: true, sandboxes, roles: {} } })
    http.post.mockReset().mockImplementation(async (url: string) =>
      url === '/admin/tutorial/session'
        ? { data: { ready: true, sandboxes, roles: { worker: { ready: true } } } }
        : { data: { status_code: 200, response: { bootstrap_token: '‹held for you #0123456789ab›' }, response_time: 1 } })
  })

  it('the worker step opens the worker\'s session on the server and records only its marker', async () => {
    const store = useTutorialRunnerStore()
    store.loadTrack(guild)
    store.goToStep(at('gat-worker-developer'))
    expect(store.currentStepIsSession).toBe(true)
    const r = await store.executeCurrentStep()
    expect(r.status).toBe('success')
    expect(sessionPosts()).toEqual([['/admin/tutorial/session', {}, { params: { role: 'worker' } }]])
    expect(store.capturedValues.workerDevToken).toBe('session:a:worker')
    expect(r.request.body).toBeNull()
    expect(executes()).toEqual([])
  })

  it('an open worker session is reused, not opened again', async () => {
    http.get.mockResolvedValue({ data: { ready: true, sandboxes, roles: { worker: { ready: true } } } })
    const store = useTutorialRunnerStore()
    store.loadTrack(guild)
    store.goToStep(at('gat-worker-developer'))
    await store.executeCurrentStep()
    expect(sessionPosts()).toEqual([])
    expect(store.capturedValues.workerDevToken).toBe('session:a:worker')
  })

  it('the person\'s own session step still opens the person\'s session, not the worker\'s', async () => {
    http.get.mockResolvedValue({ data: { ready: false, sandboxes: [] } })
    const store = useTutorialRunnerStore()
    store.loadTrack(guild)
    await store.executeCurrentStep()
    expect(sessionPosts()).toEqual([['/admin/tutorial/session', {}]])
    expect(store.capturedValues.sandboxDevToken).toBe('session:a')
  })

  it('the worker\'s agent is made on the worker\'s marker, the poster\'s on the person\'s', async () => {
    const store = useTutorialRunnerStore()
    store.loadTrack(guild)
    store.goToStep(at('gat-worker-developer'))
    await store.executeCurrentStep()
    store.goToStep(at('gat-worker-bootstrap'))
    await store.executeCurrentStep()
    store.goToStep(at('gat-poster-bootstrap'))
    store.capturedValues.sandboxDevToken = 'session:a'
    await store.executeCurrentStep()
    expect(executes().map((b) => b.auth_token)).toEqual(['session:a:worker', 'session:a'])
  })

  it('in the track data, the worker step is the worker\'s session and only the worker\'s agent rides it', () => {
    const step = guild.steps[at('gat-worker-developer')]
    expect(step.apiCall.sessionRole).toBe('worker')
    expect(step.explanation).toMatch(/second sandbox account of your own/)
    expect(guild.steps.filter((s) => s.apiCall.authTokenRef === '$workerDevToken').map((s) => s.id)).toEqual(['gat-worker-bootstrap'])
    expect(guild.steps.filter((s) => (s.captures || []).some((c) => c.key === 'workerDevToken')).map((s) => s.id))
      .toEqual(['gat-worker-developer'])
    // no other track opens a role session
    expect(allTracks.flatMap((t) => t.steps.filter((s) => s.apiCall.sessionRole).map((s) => `${t.id}/${s.id}`)))
      .toEqual(['guild-agreed-test/gat-worker-developer'])
  })

  it('the request preview names the worker\'s session, never a token', () => {
    expect(tutorialApiService.buildDisplayHeaders('developer', 'session:a:worker').Authorization).toMatch(/worker's sandbox session/)
  })
})
