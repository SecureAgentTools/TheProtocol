import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

/**
 * V0681 80-LC: the runner never asks for, holds or saves a credential. A sign-in step starts this person's own sandbox
 * session on the console's server and records only a marker (`session:a`); a read-only step is shown and completed without a
 * call; registry B steps go through the console's execute; nothing shaped like a credential is saved, and progress an older
 * page saved with tokens is scrubbed when it loads. The HTTP layer is mocked: nothing reaches a sandbox.
 */
const http = vi.hoisted(() => ({ post: vi.fn(), get: vi.fn() }))
vi.mock('@/services/api/client', () => ({ apiClient: { post: http.post, get: http.get } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ activeAgent: null, token: 'console-session' }) }))

import { newRunTicker, useTutorialRunnerStore } from './tutorialRunnerStore'
import { allTracks } from '../data/trackDefinitions'

const JWT = 'eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTYifQ.c2lnbmF0dXJlLXZhbHVl'
const track = (id: string) => allTracks.find((t) => t.id === id)!
const executes = () => http.post.mock.calls.filter(([url]) => url === '/admin/tutorial/execute').map(([, body]) => body)
const sessionReady = { data: { ready: true, sandboxes: [{ registry: 'a', name: 'Sandbox Alpha', public_url: 'https://sandbox-a.example' }, { registry: 'b', name: 'Sandbox Beta', public_url: 'https://sandbox-b.example' }] } }

describe('the runner on a session of the person\'s own', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    localStorage.clear()
    http.get.mockReset().mockResolvedValue({ data: { ready: false, sandboxes: [] } })
    http.post.mockReset().mockImplementation(async (url: string) =>
      url === '/admin/tutorial/session' ? sessionReady : { data: { status_code: 200, response: { ok: true }, response_time: 1 } })
  })

  it('a sign-in step starts the session on the console and records only a marker', async () => {
    const store = useTutorialRunnerStore()
    store.loadTrack(track('agent-lifecycle'))
    expect(store.currentStepIsSession).toBe(true)
    expect(store.canExecuteCurrentStep).toBe(true)          // nothing to type
    const r = await store.executeCurrentStep()
    expect(r.status).toBe('success')
    expect(http.post).toHaveBeenCalledWith('/admin/tutorial/session', {})
    expect(executes()).toEqual([])                         // no call to the sandbox, no password anywhere
    expect(store.capturedValues.sandboxDevToken).toBe('session:a')
    expect(r.request.body).toBeNull()
    expect(r.request.url).toContain('/admin/tutorial/session')
  })

  it('an open session is reused, not started again', async () => {
    http.get.mockResolvedValue(sessionReady)
    const store = useTutorialRunnerStore()
    store.loadTrack(track('agent-lifecycle'))
    await store.executeCurrentStep()
    expect(http.post.mock.calls.filter(([u]) => u === '/admin/tutorial/session')).toEqual([])
  })

  it('a later step sends the marker, never a token, and the address shown is the sandbox\'s own', async () => {
    const store = useTutorialRunnerStore()
    store.loadTrack(track('agent-lifecycle'))
    await store.executeCurrentStep()
    store.nextStep()
    const r = await store.executeCurrentStep()
    const body = executes()[0]
    expect(body.auth_token).toBe('session:a')
    expect(body.registry).toBe('a')
    expect(r.request.url.startsWith('https://sandbox-a.example/api/v1/')).toBe(true)
    expect(JSON.stringify(r.request.headers)).not.toMatch(/eyJ/)
  })

  it('a registry B step goes through the console with registry b', async () => {
    const store = useTutorialRunnerStore()
    const t = track('cross-registry-commerce')
    store.loadTrack(t)
    const i = t.steps.findIndex((s) => !!s.apiCall.targetBase && s.apiCall.path !== '/auth/login')
    expect(i).toBeGreaterThan(0)
    store.goToStep(i)
    await store.executeCurrentStep()
    expect(executes()[0].registry).toBe('b')
  })

  it('a read-only step is shown and completed without any call', async () => {
    const store = useTutorialRunnerStore()
    const t = track('jurisdiction')
    store.loadTrack(t)
    const i = t.steps.findIndex((s) => s.apiCall.readOnly)
    store.goToStep(i)
    expect(store.currentStepReadOnly).toBe(true)
    const r = await store.executeCurrentStep()
    expect(r.status).toBe('skipped')
    expect(executes()).toEqual([])
    expect(store.completedStepIds.has(t.steps[i].id)).toBe(true)
  })

  it('nothing shaped like a credential is saved, and an older page\'s tokens are dropped on load', () => {
    localStorage.setItem('theprotocol_tutorial_progress', JSON.stringify({
      'agent-lifecycle': { trackId: 'agent-lifecycle', completedStepIds: [], lastStepIndex: 0,
                           capturedValues: { agentToken: JWT, clientSecret: 'avreg_0123456789abcdefABCD', agentDid: 'did:theprotocol:x' } },
    }))
    const store = useTutorialRunnerStore()
    store.loadTrack(track('agent-lifecycle'))
    expect(store.capturedValues.agentToken).toBeUndefined()
    expect(store.capturedValues.clientSecret).toBeUndefined()
    expect(store.capturedValues.agentDid).toBe('did:theprotocol:x')
  })

  it('the staking tally waits out the voting period', async () => {
    const store = useTutorialRunnerStore()
    const t = track('staking-governance')
    store.loadTrack(t)
    const i = t.steps.findIndex((s) => (s.apiCall.waitSeconds || 0) > 0)
    const step = t.steps[i]
    store.goToStep(i)
    store.completedStepIds.add(step.requiresStepId!)
    store.stepResults[step.requiresStepId!] = { stepId: step.requiresStepId!, status: 'success', request: { method: 'POST', url: '', headers: {}, body: null }, executedAt: new Date().toISOString() }
    expect(store.waitRemaining).toBeGreaterThan(0)
    expect(store.canExecuteCurrentStep).toBe(false)
  })
})

describe("a track's run has a ticker of its own", () => {
  beforeEach(() => { setActivePinia(createPinia()); localStorage.clear() })

  it('a loaded track carries $runTicker, shaped as a listing symbol is (^[A-Z0-9]{2,6}$)', () => {
    const store = useTutorialRunnerStore()
    store.loadTrack(track('agora-trading'))
    expect(store.capturedValues.runTicker).toMatch(/^[A-Z0-9]{2,6}$/)
  })

  it('a reset starts a new run with a new ticker, and tickers are not one fixed value', () => {
    const store = useTutorialRunnerStore()
    store.loadTrack(track('agora-trading'))
    const first = store.capturedValues.runTicker
    store.resetTrack()
    expect(store.capturedValues.runTicker).toMatch(/^[A-Z0-9]{2,6}$/)
    const many = new Set(Array.from({ length: 50 }, () => newRunTicker()))
    expect(many.size).toBeGreaterThan(45)
    expect(many.has(first) && many.size === 1).toBe(false)
  })
})
