/**
 * V0685 85-PM2: two more sources for Needs you. A code change's members' ballot (a governance proposal of type `code_change`) is
 * its own decision with its own door, no longer one of the ordinary open votes; the steps of the person's own workflow runs that wait
 * for an act (post again, skip) are decisions too. BASE (85-PM tip 56d0eb71f): `votesAwaiting` counted a code-change ballot among the
 * ordinary votes and nothing read a workflow step.
 */
import { describe, expect, it } from 'vitest'
import { codeChangeVotesAwaiting, votesAwaiting, workflowRunsToCheck, workflowStepsAwaiting, WORKFLOW_RUNS_CHECKED } from './attention'

const NOW = Date.parse('2026-12-12T00:00:00Z')
const soon = '2026-12-14T00:00:00Z'
const prop = (id: string, type: string, extra: Record<string, unknown> = {}) =>
  ({ id, title: `T ${id}`, status: 'voting', proposalType: type, votingEnd: soon, ...extra })

describe('code change ballots are their own decision', () => {
  const feed = [prop('s1', 'standard'), prop('c1', 'code_change'), prop('p1', 'policy_change'), prop('c2', 'code_change'), prop('f1', 'federation_ballot')]

  it('the ordinary open votes leave the code change ballots out', () => {
    expect(votesAwaiting(feed, [], NOW).map((v) => v.id)).toEqual(['s1', 'p1', 'f1'])
  })

  it('the code change source holds exactly the code change ballots', () => {
    expect(codeChangeVotesAwaiting(feed, [], NOW).map((v) => v.id)).toEqual(['c1', 'c2'])
  })

  it('a ballot is in exactly one of the two lists', () => {
    const a = votesAwaiting(feed, [], NOW).map((v) => v.id)
    const b = codeChangeVotesAwaiting(feed, [], NOW).map((v) => v.id)
    expect(a.filter((id) => b.includes(id))).toEqual([])
    expect([...a, ...b].sort()).toEqual(['c1', 'c2', 'f1', 'p1', 's1'])
  })

  it('a ballot already voted, closed, or not open is not a decision', () => {
    const rows = [prop('c1', 'code_change'), prop('c2', 'code_change', { votingEnd: '2026-12-11T00:00:00Z' }), prop('c3', 'code_change', { status: 'passed' }),
                  prop('c4', 'code_change')]
    expect(codeChangeVotesAwaiting(rows, { votes: [{ proposalId: 'c4' }] }, NOW).map((v) => v.id)).toEqual(['c1'])
  })

  it('reads the snake_case type a raw feed carries, and keeps the deadline', () => {
    const got = codeChangeVotesAwaiting([{ id: 'c9', title: 'X', status: 'active', proposal_type: 'code_change', voting_end: soon }], [], NOW)
    expect(got).toHaveLength(1)
    expect(got[0].closesInMs).toBe(Date.parse(soon) - NOW)
  })

  it('never throws on any shape', () => {
    for (const j of [null, undefined, 0, '', 'x', {}, { items: null }, [null, undefined, 3]]) {
      expect(() => codeChangeVotesAwaiting(j, j, NOW)).not.toThrow()
      expect(codeChangeVotesAwaiting(j, j, NOW)).toEqual([])
    }
  })
})

describe('which workflow runs are read for a waiting step', () => {
  const run = (id: string, status: string, created: string) => ({ id, status, created_at: created, title: id })

  it('only running runs, newest first', () => {
    const got = workflowRunsToCheck({ workflows: [run('old', 'running', '2026-12-01T00:00:00Z'), run('done', 'done', '2026-12-10T00:00:00Z'),
      run('new', 'running', '2026-12-09T00:00:00Z'), run('draft', 'draft', '2026-12-11T00:00:00Z'), run('gone', 'cancelled', '2026-12-11T00:00:00Z')] })
    expect(got.ids).toEqual(['new', 'old'])
    expect(got.total).toBe(2)
  })

  it('reads at most the cap and says how many are running in all', () => {
    const rows = Array.from({ length: 9 }, (_, i) => run(`r${i}`, 'running', `2026-12-0${i + 1}T00:00:00Z`))
    const got = workflowRunsToCheck(rows)
    expect(got.ids).toHaveLength(WORKFLOW_RUNS_CHECKED)
    expect(got.ids[0]).toBe('r8')
    expect(got.total).toBe(9)
    expect(workflowRunsToCheck(rows, 2).ids).toEqual(['r8', 'r7'])
    expect(workflowRunsToCheck(rows, 0).ids).toEqual([])
  })

  it('never throws on any shape', () => {
    for (const j of [null, undefined, 0, '', 'x', {}, { workflows: null }, [null, 4, { status: 'running' }]]) {
      expect(() => workflowRunsToCheck(j)).not.toThrow()
      expect(workflowRunsToCheck(j).ids).toEqual([])
    }
  })
})

describe('the steps that wait on the person', () => {
  const step = (key: string, extra: Record<string, unknown> = {}) => ({ key, role: `role ${key}`, needs_attention: true, receipt: null, ...extra })

  it('one item for each step the server marked, naming the run', () => {
    const got = workflowStepsAwaiting([{ id: 'w1', title: 'Ship the docs', steps: [step('a'), step('b', { needs_attention: false }), step('c')] },
                                       { id: 'w2', title: 'Second', steps: [step('d')] }])
    expect(got.map((s) => `${s.workflowId}/${s.step}`)).toEqual(['w1/a', 'w1/c', 'w2/d'])
    expect(got[0]).toMatchObject({ workflowTitle: 'Ship the docs', role: 'role a', noPass: false })
  })

  it('a step settled through a dispute says so', () => {
    const got = workflowStepsAwaiting([{ id: 'w1', title: 'T', steps: [step('a', { no_pass: { resolution: 'split', why: 'x' } })] }])
    expect(got[0].noPass).toBe(true)
  })

  it('a step with a receipt, or one skipped, waits on no one', () => {
    const got = workflowStepsAwaiting([{ id: 'w1', title: 'T', steps: [step('a', { receipt: 'r1' }), step('b', { skipped: { at: 'x', by: 'y' } }), step('c')] }])
    expect(got.map((s) => s.step)).toEqual(['c'])
  })

  it('a flag that is not exactly true is not a decision', () => {
    const got = workflowStepsAwaiting([{ id: 'w1', title: 'T', steps: [step('a', { needs_attention: 'yes' }), step('b', { needs_attention: 1 })] }])
    expect(got).toEqual([])
  })

  it('never throws on any shape', () => {
    for (const j of [null, undefined, 0, '', 'x', {}, [null, 3, { id: 'w' }, { id: 'w', steps: 'no' }, { id: 'w', steps: [null, 7] }]]) {
      expect(() => workflowStepsAwaiting(j)).not.toThrow()
      expect(workflowStepsAwaiting(j)).toEqual([])
    }
  })
})
