/**
 * T13 (Batch B P6-9, 2026-11-20): the proposal form can name the PUBLIC repository. The body is what POST /code-changes takes (routers/code_changes.ProposeIn), as
 * session-code's production test of 2026-11-17 (EU proposal 5) sent it: repository `public:theprotocol/TheProtocol`, branch `<fork owner>/TheProtocol:<branch>`,
 * the full commit, paths under `AgentVault/` (CODE_CHANGE_OPEN_PATHS on EU: the console's src under the public repository's AgentVault folder).
 */
import { describe, expect, it } from 'vitest'
import { bodyFor, emptyDraft, fullPath, pathRows, problemsFor, type Draft } from './propose'
import { CONSOLE_PREFIX, PUBLIC_PREFIX, PUBLIC_REPOSITORY, REPOSITORY, checkPaths } from './pathRules'

const tr = (_k: string, fb: string, p?: Record<string, unknown>) => fb.replace(/\{(\w+)\}/g, (_m, k) => String(p?.[k] ?? ''))
const SHA = 'a38fc04e'.padEnd(40, '0')
const pub = (o: Partial<Draft> = {}): Draft => ({ ...emptyDraft(), repository: PUBLIC_REPOSITORY, title: 'Key words in the specification index', problem: 'The index does not mark the key words the way the rest of the specifications do.', mode: 'branch', paths: [PUBLIC_PREFIX + 'assets/docs/specs/index.md'], fork: 'ada-builds/TheProtocol', branch: 'key-words', commit: SHA, ...o })

describe('the public repository in the proposal form', () => {
  it('the private repository stays the default and its body is unchanged', () => {
    const d = emptyDraft()
    expect(d.repository).toBe(REPOSITORY)
    expect(bodyFor({ ...d, title: 't', problem: 'p'.repeat(30), paths: [CONSOLE_PREFIX + 'views/A.vue'], bounty: '5' }).repository).toBe(REPOSITORY)
  })
  it('the body is what the route takes: the public repository, the fork and the branch as owner/name:branch, the full commit', () => {
    expect(bodyFor(pub())).toEqual({ repository: 'public:theprotocol/TheProtocol', paths: [PUBLIC_PREFIX + 'assets/docs/specs/index.md'], title: 'Key words in the specification index',
      problem: 'The index does not mark the key words the way the rest of the specifications do.', branch: 'ada-builds/TheProtocol:key-words', commit: SHA })
  })
  it('a public change is a branch from a fork, never a bounty, even if the draft still holds one', () => {
    const b = bodyFor(pub({ mode: 'bounty', bounty: '9' }))
    expect(b.bounty).toBeUndefined(); expect(b.branch).toBe('ada-builds/TheProtocol:key-words')
  })
  it('the open paths of the public repository sit under AgentVault/ and the registry\'s own sentence refuses the rest', () => {
    expect(checkPaths(PUBLIC_REPOSITORY, [PUBLIC_PREFIX + 'views/A.vue']).ok).toBe(true)
    const no = checkPaths(PUBLIC_REPOSITORY, [CONSOLE_PREFIX + 'views/A.vue'])
    expect(no.ok).toBe(false); expect(no.reason).toMatch(/not open in this phase/)
    expect(checkPaths(PUBLIC_REPOSITORY, [PUBLIC_PREFIX + 'secret.ts']).reason).toMatch(/forbidden path/)
  })
  it('a typed path is placed under the repository it is proposed on', () => {
    expect(fullPath('views/A.vue')).toBe(CONSOLE_PREFIX + 'views/A.vue')
    expect(fullPath('views/A.vue', PUBLIC_REPOSITORY)).toBe(PUBLIC_PREFIX + 'views/A.vue')
    expect(fullPath(PUBLIC_PREFIX + 'views/A.vue', PUBLIC_REPOSITORY)).toBe(PUBLIC_PREFIX + 'views/A.vue')
  })
  it('the files step checks the paths against the chosen repository', () => {
    expect(problemsFor('files', pub(), tr)).toEqual([])
    expect(problemsFor('files', pub({ paths: [CONSOLE_PREFIX + 'views/A.vue'] }), tr)[0].sentence).toMatch(/not open in this phase/)
    expect(pathRows([PUBLIC_PREFIX + 'views/A.vue'], tr, null, PUBLIC_REPOSITORY)[0].status).toBe('ok')
  })
  it('the how step asks for the fork as owner/name, the branch and the full commit', () => {
    expect(problemsFor('how', pub(), tr)).toEqual([])
    expect(problemsFor('how', pub({ fork: '' }), tr).map((p) => p.field)).toEqual(['fork'])
    expect(problemsFor('how', pub({ fork: 'ada-builds' }), tr)[0].sentence).toMatch(/owner\/name/)
    expect(problemsFor('how', pub({ fork: 'a b/c' }), tr)[0].field).toBe('fork')
    expect(problemsFor('how', pub({ branch: '', commit: 'abc' }), tr).map((p) => p.field)).toEqual(['branch', 'commit'])
  })
})
