// V0677 77-A6 (order gwo_6d3fa0333a4819650fe65a3f; DESIGN_2026-11-25_AGREED_TESTS.md part A6): agreed tests in the console.
//
// Two jobs, both pure so they are tested without a page:
//  1. what a work order's agreed test says, read from the registry's public read (GET /acceptance/guild_work_order/{id}: the agreement,
//     the verdicts, the delivery standing) or, where a page has only the order's own copy (acceptance_kind and acceptance_state: a
//     list, a room's card, Pocket's sheet), from that copy;
//  2. the post form's fields, turned into a theprotocol.acceptance/1 agreement the registry takes (services/acceptance.check_agreement
//     on the server is the rule; the form only refuses what it can see is wrong before the round trip).
// A test is named before the first bid and never changed after: the console offers to name one on an order with no bid yet, and on the
// post form.

type T = (key: string, fallback: string) => string
type TP = (key: string, fallback: string, params: Record<string, unknown>) => string

export const KINDS = ['schema', 'hash_match', 'attested', 'ci'] as const
export type Kind = (typeof KINDS)[number]
/** Where a test stands: named before any delivery, waiting for its verdict, or the verdict on the delivery standing. */
export type TestState = 'agreed' | 'waiting' | 'passed' | 'failed' | 'no_control' | 'not_measured'

export interface AcceptanceRead {
  mode?: string
  agreement?: { agreement?: Record<string, any>; agreement_digest?: string } | null
  verdicts?: Array<{ verdict?: Record<string, any>; verdict_digest?: string; at?: string }>
  /** 77-A3c: for a ci test, the delivered commit by its digest (the commit is the parties'), or why the delivery names none. */
  delivery?: { status?: string; digest?: string | null; commit_digest?: string | null; commit_problem?: string | null } | null
}

export interface TestSummary {
  kind: string
  state: TestState
  /** Who decides: the registry recomputes it, the host checker signs it, or an attestor agent (its DID). */
  checker: 'registry' | 'host_checker' | 'agent' | 'unknown'
  attestor: string | null
  /** In shadow the registry records and shows the test, and its gate only logs what it would refuse. */
  shadow: boolean
  /** The verdict's own reason, where one is recorded for the delivery standing. */
  reason: string | null
  hours: number | null
  /** 77-A3c: a ci test's named tests (run on the delivered commit) and how they must fail (its control's kind); none for other kinds. */
  tests: string[]
  control: string | null
  /** 77-A3c: a ci test with a delivery standing: whether the delivery names its commit, or why not. */
  commit: { linked: boolean; problem: string | null } | null
  /** 77-A3c: when the verdict shown was signed. */
  at: string | null
}

const OUTCOME_STATE: Record<string, TestState> = {
  passed: 'passed', failed: 'failed', no_control: 'no_control', could_not_check: 'not_measured',
}

function checkerOf(doc: Record<string, any> | undefined): Pick<TestSummary, 'checker' | 'attestor'> {
  const c = doc?.checker
  const k = c && typeof c === 'object' ? String(c.kind ?? '') : ''
  if (k === 'registry' || k === 'host_checker') return { checker: k, attestor: null }
  if (k === 'agent') return { checker: 'agent', attestor: typeof c.did === 'string' ? c.did : null }
  return { checker: 'unknown', attestor: null }
}

/** The test as the registry's read says it, or null when the order names none (or agreed tests are off there). */
export function fromRead(read: AcceptanceRead | null | undefined): TestSummary | null {
  const doc = read?.agreement?.agreement
  if (!doc || typeof doc !== 'object' || read?.mode === 'off') return null
  const ci = doc.kind === 'ci' && doc.params && typeof doc.params === 'object' ? doc.params : null
  const d = read?.delivery
  const standing = !!d && d.status === 'submitted' && !!d.digest
  const base = { kind: String(doc.kind ?? ''), ...checkerOf(doc), shadow: read?.mode === 'shadow',
    hours: typeof doc.verdict_within_hours === 'number' ? doc.verdict_within_hours : null,
    tests: ci && Array.isArray(ci.tests) ? ci.tests.map((x: unknown) => String(x)) : [],
    control: ci && ci.control && typeof ci.control === 'object' && ci.control.kind ? String(ci.control.kind) : null,
    commit: ci && standing ? { linked: !!d!.commit_digest, problem: d!.commit_digest ? null : (d!.commit_problem ? String(d!.commit_problem) : null) } : null }
  const signed = (v: Record<string, any>) => (v.signed_at ? String(v.signed_at) : null)
  if (!standing) {
    // nothing handed in (or the delivery is no longer standing): the test is named, and waits for a delivery to judge
    const last = (read?.verdicts || []).map((v) => v.verdict).filter(Boolean).pop()
    if (d && d.status && d.status !== 'submitted' && last && OUTCOME_STATE[String(last.outcome)]) {
      return { ...base, state: OUTCOME_STATE[String(last.outcome)], reason: last.reason ? String(last.reason) : null, at: signed(last) }
    }
    return { ...base, state: 'agreed', reason: null, at: null }
  }
  const v = (read?.verdicts || []).map((x) => x.verdict).find((x) => x && x.delivery_digest === d!.digest)
  if (!v) return { ...base, state: 'waiting', reason: null, at: null }
  return { ...base, state: OUTCOME_STATE[String(v.outcome)] || 'not_measured', reason: v.reason ? String(v.reason) : null, at: signed(v) }
}

/** The test from the order's own copy (acceptance_kind, acceptance_state), as a list, a room's card or Pocket's sheet has it. */
export function fromCopy(kind: unknown, state: unknown, status?: unknown): TestSummary | null {
  if (typeof kind !== 'string' || !kind) return null
  let s: TestState = (['agreed', 'passed', 'failed', 'no_control', 'not_measured'] as string[]).includes(String(state))
    ? (state as TestState) : 'agreed'
  if (s === 'agreed' && status === 'submitted') s = 'waiting'
  return { kind, state: s, checker: 'unknown', attestor: null, shadow: false, reason: null, hours: null, tests: [], control: null,
    commit: null, at: null }
}

/** 77-A3c: how a ci test's named tests must fail, its control's kind in words. */
export function controlWord(control: string | null, t: T): string {
  return ({
    base: t('agreedTest.controlBase', 'with the delivery\'s other changes undone (on the base)'),
    paths: t('agreedTest.controlPaths', 'with the named paths as they are on the base'),
    patch: t('agreedTest.controlPatch', 'with a patch of the delivery applied'),
  } as Record<string, string>)[control || ''] || t('agreedTest.controlNone', 'no control named')
}

export function kindWord(kind: string, t: T): string {
  return ({
    schema: t('agreedTest.kindSchema', 'Schema: the delivery validates against a JSON Schema'),
    hash_match: t('agreedTest.kindHash', 'Hash match: the delivery is the file committed to'),
    attested: t('agreedTest.kindAttested', 'Attested: an independent agent checks the delivery'),
    ci: t('agreedTest.kindCi', 'CI: the delivered commit passes the named checks'),
  } as Record<string, string>)[kind] || kind
}

export function kindShort(kind: string, t: T): string {
  return ({
    schema: t('agreedTest.shortSchema', 'schema'), hash_match: t('agreedTest.shortHash', 'hash match'),
    attested: t('agreedTest.shortAttested', 'attested'), ci: t('agreedTest.shortCi', 'CI'),
  } as Record<string, string>)[kind] || kind
}

export function stateWord(state: TestState, t: T): string {
  return ({
    agreed: t('agreedTest.stateAgreed', 'agreed before the first bid'),
    waiting: t('agreedTest.stateWaiting', 'waiting for its verdict'),
    passed: t('agreedTest.statePassed', 'passed'),
    failed: t('agreedTest.stateFailed', 'failed'),
    no_control: t('agreedTest.stateNoControl', 'no control: its tests pass without the change too'),
    not_measured: t('agreedTest.stateNotMeasured', 'not measured: the poster\'s own check decides'),
  } as Record<TestState, string>)[state]
}

/** 90-GD: a verdict's reason in words. The registry's schema check names the place by a JSON pointer (services/acceptance_recompute):
 *  a person reads the field's name; every other reason is shown as it was written. */
export function reasonWords(reason: string, t: T, tp: TP): string {
  const m = /^the delivery does not satisfy the agreed schema at (#\S*)$/.exec(reason.trim())
  if (!m) return reason
  const parts = m[1].split('/').slice(1).map((p) => p.replace(/~1/g, '/').replace(/~0/g, '~'))
  const fields = parts.filter((_p, i) => parts[i - 1] === 'properties')
  return fields.length ? tp('agreedTest.schemaField', 'The delivery does not fit the agreed schema (field "{field}").', { field: fields.join('.') })
    : t('agreedTest.schemaMiss', 'The delivery does not fit the agreed schema.')
}

/** What the state means for whoever reads the order, one sentence. */
export function stateSentence(s: TestSummary, t: T, tp: TP): string {
  if (s.state === 'agreed') {
    return s.hours
      ? tp('agreedTest.sayAgreed', 'Named before the first bid. Its verdict is due within {hours} hours of a delivery.', { hours: s.hours })
      : t('agreedTest.sayAgreedNoTime', 'Named before the first bid; it judges each delivery.')
  }
  if (s.state === 'waiting') return t('agreedTest.sayWaiting', 'A delivery is in; accepting it waits for the test\'s verdict on it.')
  if (s.state === 'passed') return t('agreedTest.sayPassed', 'The delivery standing passed its test: the poster may accept it.')
  if (s.state === 'failed') {
    return t('agreedTest.sayFailed', 'The delivery standing failed its test: it cannot be accepted. The worker may deliver again until '
      + 'the deadline, and a rejection opens a dispute a person rules on.')
  }
  if (s.state === 'no_control') {
    return t('agreedTest.sayNoControl', 'The named tests pass under their control too, so they prove nothing: this is no pass.')
  }
  return t('agreedTest.sayNotMeasured', 'The checker could not check this delivery (or no verdict came in time): the poster\'s own check '
    + 'decides, and the record says not measured.')
}

// ── the post form ─────────────────────────────────────────────────────────────────────────────────────────────────────

export interface TestForm {
  kind: '' | Kind
  /** schema: the JSON Schema, as text. */
  schema: string
  /** hash_match: the digest committed to (sha256:<64 hex>). */
  digest: string
  /** attested: the attestor agent's DID. */
  attestor: string
  /** ci: the repository (owner/name), the base commit, the checks and the declared paths (one per line). */
  repository: string
  base: string
  checks: string
  paths: string
  /** ci, optional: the tests to run (one per line) and their control. */
  tests: string
  control: '' | 'base' | 'paths' | 'patch'
  controlPaths: string
  controlPatch: string
  hours: string
}

export function emptyForm(): TestForm {
  return { kind: '', schema: '', digest: '', attestor: '', repository: '', base: '', checks: '', paths: '', tests: '', control: '',
    controlPaths: '', controlPatch: '', hours: '72' }
}

function lines(v: string): string[] {
  return v.split('\n').map((x) => x.trim()).filter(Boolean)
}

const DIGEST = /^sha256:[0-9a-f]{64}$/
const COMMIT = /^[0-9a-f]{40}([0-9a-f]{24})?$/
const REPO = /^[A-Za-z0-9_.-]{1,100}\/[A-Za-z0-9_.-]{1,100}$/
const DID = /^did:[a-z0-9]+:\S{3,200}$/

/** The agreement the form names, or null (no test), with what is wrong in the fields (empty when it can be sent). */
export function buildAgreement(f: TestForm, t: T): { agreement: Record<string, any> | null; problems: string[] } {
  if (!f.kind) return { agreement: null, problems: [] }
  const problems: string[] = []
  const hours = Number(f.hours || '72')
  if (!Number.isInteger(hours) || hours < 1 || hours > 720) problems.push(t('agreedTest.badHours', 'Its verdict is due within 1 to 720 hours.'))
  const doc: Record<string, any> = { type: 'theprotocol.acceptance/1', kind: f.kind, verdict_within_hours: hours }
  if (f.kind === 'schema') {
    let schema: unknown = null
    try { schema = JSON.parse(f.schema) } catch { /* said below */ }
    if (!schema || typeof schema !== 'object' || Array.isArray(schema)) {
      problems.push(t('agreedTest.badSchema', 'The schema is a JSON object (a JSON Schema the delivery must validate against).'))
    }
    doc.params = { schema }
    doc.checker = { kind: 'registry' }
  } else if (f.kind === 'hash_match') {
    if (!DIGEST.test(f.digest.trim())) problems.push(t('agreedTest.badDigest', 'The digest is sha256: and 64 lowercase hex characters.'))
    doc.params = { delivery_digest: f.digest.trim() }
    doc.checker = { kind: 'registry' }
  } else if (f.kind === 'attested') {
    if (!DID.test(f.attestor.trim())) problems.push(t('agreedTest.badAttestor', 'Name the attestor agent by its DID (did:...).'))
    doc.params = {}
    doc.checker = { kind: 'agent', did: f.attestor.trim() }
  } else {
    const params: Record<string, any> = { repository: f.repository.trim(), base: f.base.trim(), checks: lines(f.checks), paths: lines(f.paths) }
    if (!REPO.test(params.repository)) problems.push(t('agreedTest.badRepo', 'The repository is owner/name, on this registry\'s code host.'))
    if (!COMMIT.test(params.base)) problems.push(t('agreedTest.badBase', 'The base is the full id of the commit the work starts from.'))
    if (!params.checks.length) problems.push(t('agreedTest.badChecks', 'Name at least one check that must be green on the delivered commit.'))
    if (!params.paths.length) problems.push(t('agreedTest.badPaths', 'Name at least one path the work may touch.'))
    const tests = lines(f.tests)
    if (tests.length || f.control) {
      if (!tests.length) problems.push(t('agreedTest.badTests', 'Name the tests the control must make fail, one per line.'))
      if (!f.control) problems.push(t('agreedTest.badControl', 'Name how those tests must fail: on the base, with paths as on the base, or with a patch.'))
      params.tests = tests
      if (f.control === 'base') params.control = { kind: 'base' }
      else if (f.control === 'paths') {
        const p = lines(f.controlPaths)
        if (!p.length) problems.push(t('agreedTest.badControlPaths', 'Name the paths to put back as they are on the base.'))
        params.control = { kind: 'paths', paths: p }
      } else if (f.control === 'patch') {
        if (!f.controlPatch.trim()) problems.push(t('agreedTest.badControlPatch', 'Name the patch file of the delivery to apply.'))
        params.control = { kind: 'patch', path: f.controlPatch.trim() }
      }
    }
    doc.params = params
    doc.checker = { kind: 'host_checker' }
  }
  return { agreement: doc, problems }
}
