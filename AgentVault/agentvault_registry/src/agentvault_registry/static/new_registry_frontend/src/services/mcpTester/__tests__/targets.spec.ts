import { describe, it, expect } from 'vitest'
import { offerFor, pickTarget, notOffered, refusalSentence } from '../targets'
import type { McpTesterTarget, McpTesterTargets } from '@/services/api/mcpTester'

const REG = 'flow_regulator_frame_complete'
const MCP = 'flow_mcp_lifecycle_complete'

function t(key: string, name: string, offers: Record<string, { fits: boolean; why: string }>, over: Partial<McpTesterTarget> = {}): McpTesterTarget {
  return { key, name, url: `https://${key}.example.org`, trust_domain: `${key}.example.org`, kind: 'frame', source: 'peer', parent: null,
           sandbox: true, sandbox_why: '', regulator: false, regulator_why: '', reachable: true, operators: [], offers, ...over }
}
const answer: McpTesterTargets = {
  default_target: 'sandbox-alpha', test_genesis: ['sandbox-a.example.org'],
  targets: [
    t('sandbox-alpha', 'Sandbox Alpha', { [MCP]: { fits: true, why: '' }, [REG]: { fits: false, why: 'Sandbox Alpha is not a regulator frame: its licence carries no regulator role' } }, { source: 'configured' }),
    t('sandbox-regulator', 'Sandbox Regulator', { [MCP]: { fits: true, why: '' }, [REG]: { fits: true, why: '' } }),
    t('eu', 'EU', { [MCP]: { fits: false, why: 'EU is not proven sandbox: its licence does not verify to a test genesis' },
                    [REG]: { fits: false, why: 'EU is not proven sandbox: its licence does not verify to a test genesis' } }, { sandbox: false }),
  ],
}

describe('the target the page shows for a suite (V0677 77-RT)', () => {
  it('keeps the configured target for a suite it fits, and moves to the regulator frame for the regulator suite', () => {
    expect(pickTarget(answer, MCP, '')).toBe('sandbox-alpha')
    expect(pickTarget(answer, REG, 'sandbox-alpha')).toBe('sandbox-regulator')
    expect(pickTarget(answer, MCP, 'sandbox-regulator')).toBe('sandbox-regulator')
  })
  it('never moves to a target that does not fit: with none fitting it stays put, so the page can say why', () => {
    const onlyEu: McpTesterTargets = { ...answer, default_target: 'eu', targets: [answer.targets[2]] }
    expect(pickTarget(onlyEu, MCP, '')).toBe('eu')
    expect(offerFor(onlyEu.targets[0], MCP)).toEqual({ fits: false, why: 'EU is not proven sandbox: its licence does not verify to a test genesis' })
    expect(pickTarget(null, MCP, '')).toBe('')
  })
  it('lists what is not offered for a suite, each with its reason', () => {
    expect(notOffered(answer, REG).map((x) => x.key)).toEqual(['sandbox-alpha', 'eu'])
    expect(notOffered(answer, REG)[0].why).toContain('not a regulator frame')
    expect(notOffered(answer, MCP).map((x) => x.key)).toEqual(['eu'])
  })
  it('reads the reason out of the server\'s refusal, and nothing out of anything else', () => {
    expect(refusalSentence('target_does_not_fit: Regulator frame cannot run on Sandbox Alpha: no role')).toBe('Regulator frame cannot run on Sandbox Alpha: no role')
    expect(refusalSentence('unknown_target: this console lists no target \'x\'')).toContain('lists no target')
    expect(refusalSentence('Bearer token required')).toBeNull()
    expect(refusalSentence({ detail: 'x' })).toBeNull()
  })
})
