import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import ApiCallCard from './ApiCallCard.vue'
import { allTracks } from '../../data/trackDefinitions'

/**
 * V0681 80-LC: the call card never shows a password field; what a step does instead is said: a session step signs in for the
 * person, a read-only step is shown (and marked as read), a waiting step counts down, and a visitor reads but cannot run.
 */
const lifecycle = allTracks.find((t) => t.id === 'agent-lifecycle')!
const jurisdiction = allTracks.find((t) => t.id === 'jurisdiction')!
const base = { capturedValues: {}, isExecuting: false, canExecute: true }
const opts = { global: { stubs: { Icon: true, JsonViewer: true } } }

describe('the call card', () => {
  it('has no password field on any step of any track', () => {
    for (const t of allTracks) {
      for (const step of t.steps) {
        const w = mount(ApiCallCard, { props: { ...base, step, isSession: step.apiCall.path === '/auth/login', signedIn: true }, ...opts })
        expect(w.find('input[type="password"]').exists()).toBe(false)
        w.unmount()
      }
    }
  })

  it('says a session step signs in for the person', () => {
    const w = mount(ApiCallCard, { props: { ...base, step: lifecycle.steps[0], isSession: true, signedIn: true }, ...opts })
    expect(w.find('[data-testid="tut-session-note"]').text()).toMatch(/account of your own/)
    expect(w.text()).toContain('Start my sandbox session')
  })

  it('says a read-only step is shown, not run', () => {
    const step = jurisdiction.steps.find((s) => s.apiCall.readOnly)!
    const w = mount(ApiCallCard, { props: { ...base, step, readOnly: true, signedIn: true }, ...opts })
    expect(w.find('[data-testid="tut-readonly-note"]').text()).toMatch(/shows this step without running it/)
    expect(w.text()).toContain('Mark as read')
  })

  it('tells a visitor why the step will not run, and does not run it', () => {
    const w = mount(ApiCallCard, { props: { ...base, step: lifecycle.steps[1], signedIn: false }, ...opts })
    expect(w.find('[data-testid="tut-visitor-note"]').exists()).toBe(true)
    const button = w.findAll('button').find((b) => b.text().includes('Execute Call'))!
    expect(button.attributes('disabled')).toBeDefined()
  })

  it('counts a waiting step down', () => {
    const w = mount(ApiCallCard, { props: { ...base, step: lifecycle.steps[1], waitRemaining: 7, signedIn: true }, ...opts })
    expect(w.find('[data-testid="tut-wait-note"]').text()).toContain('7 s')
  })

  // V0682 82-TW: a step that asks again shows the asks and the bound while it waits (the walker reads the bound), and
  // nothing once its answer has come
  it('shows the asks of a step that waits for a peer\'s card, and its bound', () => {
    const xrc = allTracks.find((t) => t.id === 'cross-registry-commerce')!
    const step = xrc.steps.find((s) => s.id === 'xrc-receiver-on-a')!
    const request = { method: 'GET', url: 'https://sandbox-a.example/api/v1/agents/by-did/x', headers: {}, body: null }
    const waiting = { asked: 3, seconds: 10, upToSeconds: 90 }
    const w = mount(ApiCallCard, { props: { ...base, step, isExecuting: true, signedIn: true,
      result: { stepId: step.id, status: 'executing', request, waiting } }, ...opts })
    const note = w.find('[data-testid="tut-retry-note"]')
    expect(note.text()).toMatch(/3 times in 10 s/)
    expect(note.text()).toMatch(/up to 90 s/)
    expect(note.attributes('data-up-to-seconds')).toBe('90')
    expect(note.attributes('data-asked')).toBe('3')
    const done = mount(ApiCallCard, { props: { ...base, step, signedIn: true,
      result: { stepId: step.id, status: 'success', request, waiting, response: { statusCode: 200, body: {}, timeMs: 1 } } }, ...opts })
    expect(done.find('[data-testid="tut-retry-note"]').exists()).toBe(false)
  })
})
