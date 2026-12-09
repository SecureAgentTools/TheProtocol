/**
 * V0683 83-PH: Pocket's panic and its emergency sweep also freeze each agent where the registry offers the owner's
 * freeze. The registry's "not offered" stops the asking for the rest of a sweep and is no failure; an agent the
 * registry already stopped is no failure either; any other refusal counts as a failed step, so the result never says
 * complete while an agent could not be frozen.
 */
import { describe, expect, it } from 'vitest'
import src from './PocketApprovals.vue?raw'

function body(name: string): string {
  const i = src.indexOf(`async function ${name}(`)
  expect(i).toBeGreaterThan(-1)
  const next = src.indexOf('\nasync function ', i + 10)
  return src.slice(i, next === -1 ? undefined : next)
}

describe('the owner\'s freeze in Pocket', () => {
  it('reads the registry\'s refusals by their code', () => {
    const f = body('ownerFreeze')
    expect(f).toContain("agentDelegationApi.ownerFreeze(did, 'Pocket freeze')")
    expect(f).toMatch(/code === 'owner_freeze_off'\) return 'off'/)
    expect(f).toMatch(/code === 'suspended_by_registry' \|\| code === 'agent_revoked'\)\) return 'stopped'/)
    expect(f).toMatch(/return 'failed'\s*\n\s*\}/)
  })
  it('the agent\'s panic freezes it and counts a failed freeze as a failed step', () => {
    const p = body('doPanic')
    expect(p).toContain('await ownerFreeze(selectedDid.value)')
    expect(p).toMatch(/if \(frozen === 'failed'\) failed\+\+/)
  })
  it('the sweep asks each agent until the registry says it does not offer the freeze, and reports what failed', () => {
    const g = body('doGlobalPanic')
    expect(g).toMatch(/if \(freezeOffered\) \{\s*const f = await ownerFreeze\(a\.did\)/)
    expect(g).toMatch(/if \(f === 'off'\) freezeOffered = false/)
    expect(g).toMatch(/else if \(f === 'failed'\) freezeFails\+\+/)
    expect(g).toMatch(/if \(revokeFails \|\| unreadable \|\| freezeFails\)/)
  })
})
