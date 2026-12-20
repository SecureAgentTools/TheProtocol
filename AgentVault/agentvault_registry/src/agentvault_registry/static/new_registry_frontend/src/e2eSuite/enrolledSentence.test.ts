import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

// V0687 87-FP2 replaced the sentence the phone says after enrolling ("Biometric signing enrolled." became the sentence under
// pocket.approvals.enrolledDone). Lifecycles 84 and 90 wait for it with getByText; a wait for the old words ran out after the enrolment had
// worked and left everything after it (the registry's device_ready, the one credential, the fingerprint sign-in) unrun.
const ROOT = path.resolve(__dirname, '../..')
const read = (rel: string) => fs.readFileSync(path.join(ROOT, rel), 'utf8')

const sentence = (): string => {
  const m = read('src/views/PocketApprovals.vue').match(/t\('pocket\.approvals\.enrolledDone',\s*'([^']+)'/)
  if (!m) throw new Error('the component no longer carries pocket.approvals.enrolledDone')
  return m[1]
}

/** The regex a spec waits for on the step that says "the phone says it enrolled". */
const waitedFor = (spec: string): RegExp => {
  const line = read(`e2e/suite/lifecycles/${spec}`).split('\n').find((l) => l.includes('the phone says it enrolled'))
  if (!line) throw new Error(`${spec}: no step waits for "the phone says it enrolled"`)
  const m = line.match(/getByText\(\/(.+?)\/([a-z]*)\)/)
  if (!m) throw new Error(`${spec}: the wait is not a getByText(/.../) on that line: ${line.trim()}`)
  return new RegExp(m[1], m[2])
}

describe('the sentence the phone says after enrolling', () => {
  for (const spec of ['84-presence-sign-in.spec.ts', '90-pocket-confirmations.spec.ts']) {
    it(`${spec} waits for words the page says`, () => {
      expect(waitedFor(spec).test(sentence()), `${waitedFor(spec)} against "${sentence()}"`).toBe(true)
    })
  }

  it('the old words no longer match: the wait they were, would have run out', () => {
    expect(/biometric signing enrolled/i.test(sentence())).toBe(false)
  })

  it('the sentence the page says when this device already held a key is a different one (the specs enrol a first key)', () => {
    const found = read('src/views/PocketApprovals.vue').includes("This device already held one of your account's keys")
    expect(found).toBe(true)
    expect(waitedFor('84-presence-sign-in.spec.ts').test("This device already held one of your account's keys: it is used again, and no second key was made.")).toBe(false)
  })
})
