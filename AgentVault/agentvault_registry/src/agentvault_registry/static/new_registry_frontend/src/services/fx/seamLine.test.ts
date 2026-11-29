import { beforeEach, describe, expect, it, vi } from 'vitest'

/**
 * V0677 77-S5: the FX Desk's line on the seam between two frames (TPSA-SEAM-1.0). The registry passes on the independent
 * auditor's signed rows for this frame's pairs (GET /admin/supply-auditor/seam); seamLine.ts reads each row for the line, and
 * fxService.seam() tells "the auditor publishes none" (null) from "the read failed" (it throws, so the desk says so).
 */
const http = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock('../api/client', () => ({ apiClient: { get: http.get } }))
vi.mock('../api/peer', () => ({ peerGet: vi.fn() }))

import { fxService } from '../api/fx'
import { SEAM_STALE_MS, seamLines, seamVerdictWord, type SeamDeskAnswer } from './seamLine'

const T = Date.parse('2026-11-27T10:00:00.000000Z')

function row(pair: string, verdict: string, counts: Record<string, number>, extra: Record<string, unknown> = {}) {
  const payload = JSON.stringify({ pair, verdict, counts, findings: [], computed_at: '2026-11-27T10:00:00.000000Z', mode: 'shadow', ...extra })
  return { id: 1, pair, ts: '2026-11-27T10:00:00.000000Z', payload, digest: 'd', prev_digest: null, signature: 's', kid: 'k' }
}

const answer = (pairs: any[]): SeamDeskAnswer => ({ available: true, auditor: 'https://auditor.example.test/', trust_domain: 'eu.theprotocol.cloud',
                                                    mode: 'shadow', pairs })

describe('the seam line', () => {
  it('names the other frame, groups the classes, and links the signed row on the auditor', () => {
    const counts = { matched: 12, in_flight: 2, refunded: 1, late: 1, unequal: 1, orphan: 2, not_measured: 5 }
    const [l] = seamLines(answer([row('asia.theprotocol.cloud~eu.theprotocol.cloud', 'breach', counts,
                                       { findings: [{}, {}, {}] })]), T)
    expect(l).toMatchObject({ other: 'asia.theprotocol.cloud', verdict: 'breach', tone: 'bad', matched: 12, inFlight: 3, late: 1,
                              broken: 3, notMeasured: 5, findings: 3, mode: 'shadow', stale: false })
    expect(l.link).toBe('https://auditor.example.test/api/auditor/seam/asia.theprotocol.cloud~eu.theprotocol.cloud')
  })

  it('takes the other side whichever way round the pair is written', () => {
    const own = { ...answer([row('eu.theprotocol.cloud~zz.test', 'ok', {})]) }
    expect(seamLines(own, T)[0].other).toBe('zz.test')
  })

  it('a verdict reads stale only past the auditor alert\'s fifteen minutes', () => {
    const a = answer([row('a.test~eu.theprotocol.cloud', 'ok', { matched: 1 })])
    expect(seamLines(a, T + SEAM_STALE_MS)[0].stale).toBe(false)
    expect(seamLines(a, T + SEAM_STALE_MS + 1)[0].stale).toBe(true)
  })

  it('a row whose payload does not parse is left out; no answer is no line', () => {
    const bad = { ...row('a.test~eu.theprotocol.cloud', 'ok', {}), payload: '{not json' }
    expect(seamLines(answer([bad, row('b.test~eu.theprotocol.cloud', 'warning', { late: 1 })]), T).map((l) => l.other)).toEqual(['b.test'])
    expect(seamLines(null, T)).toEqual([])
  })

  it('the tones and words follow the four verdicts', () => {
    const tones = ['ok', 'warning', 'breach', 'not_measured'].map((v) => seamLines(answer([row('a~eu.theprotocol.cloud', v, {})]), T)[0].tone)
    expect(tones).toEqual(['ok', 'warn', 'bad', 'dim'])
    expect(['ok', 'warning', 'breach', 'not_measured'].map(seamVerdictWord)).toEqual(['OK', 'LATE', 'BREACH', 'NOT MEASURED'])
  })
})

describe('fxService.seam(): none published is null, a failed read throws', () => {
  const answered = (status: number) => Object.assign(new Error(`Request failed with status code ${status}`), { response: { status } })
  beforeEach(() => http.get.mockReset())

  it('reads the registry route and answers its rows', async () => {
    const a = answer([row('a.test~eu.theprotocol.cloud', 'ok', { matched: 1 })])
    http.get.mockResolvedValueOnce({ data: a })
    await expect(fxService.seam()).resolves.toEqual(a)
    expect(http.get).toHaveBeenCalledWith('/admin/supply-auditor/seam')
  })

  it('an auditor that publishes none, a refusal or an absent route is null', async () => {
    http.get.mockResolvedValueOnce({ data: { available: false, reason: 'the auditor publishes no seam verdicts' } })
    await expect(fxService.seam()).resolves.toBeNull()
    for (const st of [401, 403, 404]) {
      http.get.mockRejectedValueOnce(answered(st))
      await expect(fxService.seam()).resolves.toBeNull()
    }
  })

  it('an unreachable auditor (the registry answers 502) or a network failure throws', async () => {
    http.get.mockRejectedValueOnce(answered(502))
    await expect(fxService.seam()).rejects.toThrow()
    http.get.mockRejectedValueOnce(new Error('Network Error'))
    await expect(fxService.seam()).rejects.toThrow()
  })
})
