/**
 * V0687 87-WD point 4: the record of a failed check says what the check said, not only its name.
 *
 * Before: Steps.check caught the error and kept the NAME; assertChecks threw "N check(s) failed: a, b", and the reporter
 * repeated that text (the note of a failed attempt, and the "flaky" row of a lifecycle that failed once and passed on its
 * retry, which leaves no rows of the failed attempt). The 49-discovery step that failed on 19 December and passed on its
 * second try left "1 check(s) failed: a-failed-read-says-so-and-tries-again" and nothing about why.
 *
 * Now the thrown message has the names on its first line as before and, for each failed check, the first part of what it
 * said: the text of the step row's own error (cleanError: no colour, no call log, clipped), so nothing appears that the
 * record leaves out today. The reporter keeps that text for a failed attempt, cleaned the same way.
 */
import { describe, it, expect, vi, beforeAll, afterAll } from 'vitest'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'

// Steps.run wraps each step in Playwright's test.step, which only exists inside a running test: here it runs the step.
vi.mock('@playwright/test', () => ({ test: { step: async (_name: string, fn: () => Promise<unknown>) => fn() } }))

import { Steps, cleanError, failedChecksMessage, type FailedCheck } from '../../e2e/suite/support/steps'
import { STEPS_ATTACHMENT } from '../../e2e/suite/support/names'

/** a Playwright expect failure as the runner words it: colour codes, the user's message, the call log */
const PW_FAILURE = '\u001b[2mError: the page says the agent list could not be read\u001b[22m\n\n'
  + '\u001b[2mexpect(\u001b[22m\u001b[31mlocator\u001b[39m\u001b[2m).\u001b[22mtoBeVisible\u001b[2m()\u001b[22m failed\n\n'
  + "Locator: getByTestId('disc-read-failed')\nExpected: visible\nReceived: <element(s) not found>\nTimeout: 20000ms\n\n"
  + "\u001b[1mCall log:\u001b[22m\n  - the page says the agent list could not be read with timeout 20000ms\n  - waiting for getByTestId('disc-read-failed')\n"
const CAUSE = 'the page says the agent list could not be read'

function stepsWith(lifecycle = '49-discovery'): Steps {
  return new Steps(lifecycle, { attach: vi.fn() } as never)
}
async function failed(steps: Steps, name: string, error: unknown): Promise<void> {
  expect(await steps.check(name, 'ui:public', async () => { throw error })).toBe(false)
}
function thrownBy(steps: Steps): string {
  try { steps.assertChecks() } catch (e) { return (e as Error).message }
  throw new Error('assertChecks did not throw')
}

describe('the message assertChecks throws', () => {
  it('keeps the names on its first line, as before, and says what the check said below it', async () => {
    const steps = stepsWith()
    await failed(steps, 'a-failed-read-says-so-and-tries-again', new Error(PW_FAILURE))
    const lines = thrownBy(steps).split('\n')
    expect(lines[0]).toBe('1 check(s) failed: a-failed-read-says-so-and-tries-again')
    expect(lines).toHaveLength(2)
    expect(lines[1].startsWith('a-failed-read-says-so-and-tries-again: ')).toBe(true)
    expect(lines[1]).toContain(CAUSE)
    expect(lines[1]).toContain('Expected: visible')
  })

  it('carries nothing the step row leaves out: no colour, no call log, and only text of the row\'s own error', async () => {
    const steps = stepsWith()
    await failed(steps, 'a', new Error(PW_FAILURE))
    const message = thrownBy(steps)
    expect(message).not.toContain('\u001b')
    expect(message).not.toContain('Call log')
    expect(message).not.toContain('waiting for getByTestId')
    const said = message.split('\n')[1].replace(/^a: /, '').replace(/…$/, '')
    expect(steps.rows[0].error, 'the row says it first').toContain(said)
    expect(steps.rows[0].error).toBe(cleanError(new Error(PW_FAILURE)))
  })

  it('lists each failed check with its own words, in the order they failed, and leaves a passing one out', async () => {
    const steps = stepsWith()
    await failed(steps, 'first', new Error('the first thing said this'))
    expect(await steps.check('fine', 'ui:public', async () => 'ok')).toBe(true)
    await failed(steps, 'second', 'a plain string was thrown')
    const lines = thrownBy(steps).split('\n')
    expect(lines[0]).toBe('2 check(s) failed: first, second')
    expect(lines[1]).toBe('first: the first thing said this')
    expect(lines[2]).toBe('second: a plain string was thrown')
    expect(lines).toHaveLength(3)
    expect(lines.join('\n')).not.toContain('fine')
  })

  it('names twelve checks at most and still counts them all, each with the first part of what it said', async () => {
    const steps = stepsWith()
    for (let i = 1; i <= 14; i++) await failed(steps, `check-${i}`, new Error(`said ${i}`))
    const lines = thrownBy(steps).split('\n')
    expect(lines[0]).toBe(`14 check(s) failed: ${Array.from({ length: 12 }, (_, i) => `check-${i + 1}`).join(', ')}`)
    expect(lines).toHaveLength(13)
    expect(lines[12]).toMatch(/^check-12: .*said 12$/)
  })

  it('clips what a check said to its first part', async () => {
    const steps = stepsWith()
    await failed(steps, 'long', new Error(`${'x'.repeat(100)} ${'y'.repeat(900)}`))
    const line = thrownBy(steps).split('\n')[1]
    expect(line.length).toBeLessThanOrEqual('long: '.length + 240 + 1)
    expect(line.endsWith('…')).toBe(true)
    expect(line).toContain('x'.repeat(100))
  })

  it('throws nothing when no check failed', async () => {
    const steps = stepsWith()
    expect(await steps.check('fine', 'ui:public', async () => 'ok')).toBe(true)
    expect(() => steps.assertChecks()).not.toThrow()
  })

  it('is one function: failedChecksMessage builds the same text from a list', () => {
    const list: FailedCheck[] = [{ name: 'a', said: 'one' }, { name: 'b', said: 'two' }]
    expect(failedChecksMessage(list)).toBe('2 check(s) failed: a, b\na: one\nb: two')
  })
})

describe('the reporter keeps the cause of a lifecycle that failed once and passed on its retry', () => {
  const OUT = fs.mkdtempSync(path.join(os.tmpdir(), 'fesuite-wd-'))
  let Reporter: new () => { onBegin(c: never, s: never): void; onTestEnd(t: never, r: never): void; onEnd(r: never): void }
  let attemptSaid: (messages: string[], fallback: string) => string

  beforeAll(async () => {
    process.env.FESUITE_OUT = OUT       // the run record's folder, read when the reporter's module loads
    vi.spyOn(process.stdout, 'write').mockImplementation(() => true)
    const mod = await import('../../e2e/suite/support/reporter')
    Reporter = mod.default as never
    attemptSaid = mod.attemptSaid
  })
  afterAll(() => {
    vi.restoreAllMocks()
    fs.rmSync(OUT, { recursive: true, force: true })
  })

  const testCase = { id: 't1', title: '49-discovery', retries: 1, expectedStatus: 'passed', parent: { project: () => ({ name: 'desktop' }) }, annotations: [] }
  const healthyRow = { tool: 'ui:49-discovery.explore-opens-for-a-visitor', tier: 'ui:public', healthy: true, skipped: false, status: 'ok', elapsed: 1, error: null, skip_reason: null, response_excerpt: 'ok', kind: null }

  /** the run record after one lifecycle whose first attempt failed with `message` and whose second passed */
  function recordAfter(message: string): { results: { tool: string; error: string | null }[]; log_lines: { msg: string }[] } {
    const rep = new Reporter()
    rep.onBegin({} as never, { allTests: () => [1] } as never)
    rep.onTestEnd(testCase as never, { status: 'failed', retry: 0, errors: [{ message }], attachments: [], duration: 1500 } as never)
    rep.onTestEnd(testCase as never, {
      status: 'passed', retry: 1, errors: [], duration: 1200,
      attachments: [{ name: STEPS_ATTACHMENT, body: Buffer.from(JSON.stringify([healthyRow])) }],
    } as never)
    rep.onEnd({ status: 'passed' } as never)
    return JSON.parse(fs.readFileSync(path.join(OUT, 'run.json'), 'utf8'))
  }

  it('says in the flaky row and in the log what the failed check said, not only its name', async () => {
    const steps = stepsWith()
    await failed(steps, 'a-failed-read-says-so-and-tries-again', new Error(PW_FAILURE))
    const run = recordAfter(thrownBy(steps))
    const flaky = run.results.find((r) => r.tool === 'ui:49-discovery.flaky')
    expect(flaky?.error, JSON.stringify(run.results.map((r) => r.tool))).toContain('failed once, then passed on retry: 1 check(s) failed: a-failed-read-says-so-and-tries-again')
    expect(flaky?.error).toContain(CAUSE)
    expect(flaky?.error).toContain('Expected: visible')
    const note = run.log_lines.find((l) => l.msg.includes('attempt 1 failed') && l.msg.includes('retrying'))
    expect(note?.msg).toContain(CAUSE)
  })

  it('keeps no colour and no call log in what it records of a failed attempt', async () => {
    const steps = stepsWith()
    await failed(steps, 'a', new Error(PW_FAILURE))
    const flaky = recordAfter(thrownBy(steps)).results.find((r) => r.tool === 'ui:49-discovery.flaky')
    expect(flaky?.error).not.toContain('\u001b')
    expect(flaky?.error).not.toContain('Call log')
    expect(flaky?.error).not.toContain('waiting for getByTestId')
  })

  it('keeps the cause of each of several failed checks, not only the first', async () => {
    const steps = stepsWith()
    for (const n of ['one', 'two', 'three']) await failed(steps, `check-${n}-with-a-long-name-of-its-own`, new Error(`${n} said ${'z'.repeat(200)} and ended here`))
    const flaky = recordAfter(thrownBy(steps)).results.find((r) => r.tool === 'ui:49-discovery.flaky')
    expect(flaky?.error).toContain('one said')
    expect(flaky?.error, 'the second check\'s cause is in the record too').toContain('two said')
  })

  it('cleans an error that is not a check the same way: no colour, no call log', () => {
    const flaky = recordAfter(PW_FAILURE).results.find((r) => r.tool === 'ui:49-discovery.flaky')
    expect(flaky?.error).toContain(CAUSE)
    expect(flaky?.error).not.toContain('\u001b')
    expect(flaky?.error).not.toContain('Call log')
    expect(flaky?.error).not.toContain('waiting for getByTestId')
  })

  it('drops the call log of an error that is not a check too, and still reads the host\'s drop in it (no flaky row then)', () => {
    // the drop is named only in the call log: it is read from the whole text, the record keeps the cleaned one
    const run = recordAfter('Error: page.click failed\n\nCall log:\n  - connect ECONNREFUSED 127.0.0.1:8350\n')
    expect(run.results.find((r) => r.tool === 'ui:49-discovery.flaky'), 'the host dropped the call: not the product\'s flake').toBeUndefined()
    expect(run.log_lines.find((l) => l.msg.includes('attempt 1 failed'))?.msg).toContain('(the host dropped calls)')
    expect(run.log_lines.find((l) => l.msg.includes('attempt 1 failed'))?.msg).not.toContain('ECONNREFUSED')
  })

  it('attemptSaid: no colour, no call log, the messages joined, and the status when they say nothing', () => {
    expect(attemptSaid(['\u001b[31mfirst\u001b[39m\nCall log:\n  - x', 'second'], 'failed')).toBe('first | second')
    expect(attemptSaid([], 'timedOut')).toBe('timedOut')
    expect(attemptSaid(['  '], 'failed')).toBe('failed')
  })
})
