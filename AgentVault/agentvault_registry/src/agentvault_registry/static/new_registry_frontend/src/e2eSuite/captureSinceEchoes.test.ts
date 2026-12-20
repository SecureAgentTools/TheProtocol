import { describe, expect, it, vi } from 'vitest'

vi.mock('../../e2e/suite/support/ui', () => ({ pinia: () => undefined }))

import { Capture, type MsgRow, type NetRow } from '../../e2e/suite/support/capture'

// The console's echo of a read the suite's interception dropped at the connection's request limit ("Failed to load resource:
// net::ERR_FAILED", located at that read). verdict() counts the drop once and absorbs one echo per drop of the same path. since()
// (the per-page rows of the sweeps) did not: the V0687 console proof's /senate?tab=federation lost 25 ballot reads and judged their 25 echoes.
const READ = '/api/v1/federation/governance/ballots'
const ECHO = 'Failed to load resource: net::ERR_FAILED'

function drop(cap: Capture, path: string, at: number): void {
  const row: NetRow = { method: 'GET', path, status: 0, ms: null, failure: 'net::ERR_FAILED', at, route: '/senate' }
  cap.transport.push(row)
  ;(cap as any).cdpFailed.push({ path, at, canceled: false, blocked: '' })
}
const echo = (cap: Capture, where: string, text = ECHO): void => {
  const row: MsgRow = { type: 'error', text, where, route: '/senate', at: 1 }
  cap.consoleErrors.push(row)
}

describe('since(): one echo per interception drop of its own path', () => {
  it('absorbs the echo of each drop since the checkpoint, as verdict() does', () => {
    const cap = new Capture(['https://console.test'])
    const cp = cap.checkpoint()
    for (let i = 0; i < 25; i++) { drop(cap, READ, 1000 + i); echo(cap, READ) }
    expect(cap.since(cp)).toEqual([])
    expect(cap.verdict().unexpected).toEqual([])
    expect(cap.verdict().summary.interception_drops).toBe(25)
  })

  it('an echo beyond the drops stays judged, in since() and in verdict() alike', () => {
    const cap = new Capture(['https://console.test'])
    const cp = cap.checkpoint()
    for (let i = 0; i < 3; i++) { drop(cap, READ, 1000 + i); echo(cap, READ) }
    echo(cap, READ)                                   // a fourth echo, a third drop's worth too many
    expect(cap.since(cp)).toEqual([`console error: ${ECHO} on /senate`])
    expect(cap.verdict().unexpected).toHaveLength(1)
  })

  it('an echo located at another path is not covered by this path\'s drops', () => {
    const cap = new Capture(['https://console.test'])
    const cp = cap.checkpoint()
    drop(cap, READ, 1000); echo(cap, '/api/v1/other')
    expect(cap.since(cp)).toHaveLength(1)
    expect(cap.verdict().unexpected).toHaveLength(1)
  })

  it('only the words of the dropped read count: another console error at the same path stays judged', () => {
    const cap = new Capture(['https://console.test'])
    const cp = cap.checkpoint()
    drop(cap, READ, 1000); echo(cap, READ, 'Failed to load resource: net::ERR_CONNECTION_RESET')
    expect(cap.since(cp)).toHaveLength(1)
  })

  it('counts only the drops since the checkpoint: an earlier drop covers no later echo', () => {
    const cap = new Capture(['https://console.test'])
    drop(cap, READ, 1000); echo(cap, READ)           // before the checkpoint
    const cp = cap.checkpoint()
    echo(cap, READ)                                  // a stray one afterwards, no drop beside it
    expect(cap.since(cp)).toEqual([`console error: ${ECHO} on /senate`])
  })

  it('a read that failed without the shape of a refused stream is a failure, and its echo is judged too', () => {
    const cap = new Capture(['https://console.test'])
    const cp = cap.checkpoint()
    cap.transport.push({ method: 'GET', path: READ, status: 0, ms: null, failure: 'net::ERR_FAILED', at: 1000, route: '/senate' })   // Chromium said nothing about it
    echo(cap, READ)
    const out = cap.since(cp)
    expect(out).toHaveLength(2)
    expect(out[0]).toContain('failed in transport')
  })

  it('an allowed console error is still allowed and spends no drop\'s echo', () => {
    const cap = new Capture(['https://console.test'])
    ;(cap as any).consoleAllowances.push({ re: /^Failed to load resource: net::ERR_FAILED$/, reason: 'a stand-in', hits: 0 })
    const cp = cap.checkpoint()
    drop(cap, READ, 1000); echo(cap, READ)
    expect(cap.since(cp)).toEqual([])
  })
})
