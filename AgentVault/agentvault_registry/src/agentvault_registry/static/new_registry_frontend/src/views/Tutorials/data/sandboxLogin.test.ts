import { describe, expect, it } from 'vitest'
import { allTracks } from './trackDefinitions'
import { isSessionStep, scrubSecrets, SANDBOX_ADMIN_LOGIN, SANDBOX_TUTORIAL_LOGIN } from './sandboxLogin'

/**
 * V0681 80-LC: no track carries a sandbox password, a placeholder for one, or a shared account's name. A sign-in step is a
 * session step: the console starts the person's own sandbox session on its server, and the step's body is never sent.
 * (D6-736 removed the dead literals; V0680 80-AT then asked the person to type the shared account's password: his screenshot.)
 */
function keysNamed(body: unknown, name: string, out: unknown[] = []): unknown[] {
  if (body && typeof body === 'object') {
    for (const [k, v] of Object.entries(body as Record<string, unknown>)) {
      if (k === name) out.push(v)
      else keysNamed(v, name, out)
    }
  }
  return out
}

describe('the tracks carry no sandbox credential', () => {
  const steps = allTracks.flatMap((t) => t.steps.map((s) => ({ track: t.id, step: s })))

  it('no step body carries a password other than a value captured from an earlier answer', () => {
    for (const { step } of steps) {
      for (const p of keysNamed(step.apiCall.body, 'password')) expect(String(p)).toMatch(/^\$[A-Za-z]\w*$/)
    }
  })

  it('every sign-in is a session step whose body names no account and no password', () => {
    const signIns = steps.filter(({ step }) => isSessionStep(step))
    expect(signIns.length).toBeGreaterThanOrEqual(17)
    for (const { step } of signIns) {
      expect(keysNamed(step.apiCall.body, 'password')).toEqual([])
      expect(keysNamed(step.apiCall.body, 'username')).toEqual([])
    }
    expect(JSON.stringify(SANDBOX_TUTORIAL_LOGIN)).not.toMatch(/password|@/)
    expect(SANDBOX_ADMIN_LOGIN).toBe(SANDBOX_TUTORIAL_LOGIN)
  })

  it('no track names the old shared accounts or the placeholder', () => {
    const text = JSON.stringify(allTracks)
    expect(text).not.toContain('tutorial-admin@theprotocol.cloud')
    expect(text).not.toContain('admin@test.sandbox')
    expect(text).not.toContain('ASK-YOUR-OPERATOR')
  })
})

describe('what the page may keep', () => {
  it('drops anything shaped like a credential and keeps placeholders, markers and plain values', () => {
    const kept = scrubSecrets({
      agentDid: 'did:theprotocol:abc', runTicker: 'ZX12AB', sandboxDevToken: 'session:a',
      clientSecret: '‹held for you #0123456789ab›',
      oldToken: 'eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTYifQ.c2lnbmF0dXJl',
      oldKey: 'avreg_0123456789abcdefABCD', oldPayment: 'apt_' + 'ab'.repeat(32),
    })
    expect(Object.keys(kept).sort()).toEqual(['agentDid', 'clientSecret', 'runTicker', 'sandboxDevToken'])
  })
})
