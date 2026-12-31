// V0667 D5 (order gwo_d238dcda72add8e05b6d657b): the fast lane in words, pure. The registry decides every step; this words its record and builds the proposal from the form.
import { CONTENT_KINDS, type ContentKind, type ContentProposal, type ContentRecord } from '@/services/api/contentChanges'

type Tr = (key: string, fallback: string, params?: Record<string, unknown>) => string

export const CONTENT_STATES = ['balloting', 'applied', 'undone', 'failed', 'apply_failed', 'withdrawn'] as const

export function kindWord(kind: string, tr: Tr): string {
  switch (kind) {
    case 'kit': return tr('contentChanges.kind.kit', 'Migration kit')
    case 'proxy_spec': return tr('contentChanges.kind.proxy_spec', 'Proxy spec')
    case 'policy_value': return tr('contentChanges.kind.policy_value', 'Policy value')
    case 'console_text': return tr('contentChanges.kind.console_text', 'Console text')
    case 'branding': return tr('contentChanges.kind.branding', 'Branding')
    case 'compliance_pack': return tr('contentChanges.kind.compliance_pack', 'Compliance pack')
    default: return kind
  }
}

export function stateWord(state: string, tr: Tr): string {
  switch (state) {
    case 'balloting': return tr('contentChanges.state.balloting', 'In its ballot')
    case 'applied': return tr('contentChanges.state.applied', 'Applied')
    case 'undone': return tr('contentChanges.state.undone', 'Undone')
    case 'failed': return tr('contentChanges.state.failed', 'Not passed')
    case 'apply_failed': return tr('contentChanges.state.apply_failed', 'Passed, not applied')
    case 'withdrawn': return tr('contentChanges.state.withdrawn', 'Withdrawn')
    default: return state
  }
}

/** Our checker's record in a sentence. */
export function checkerLine(c: ContentRecord, tr: Tr): string {
  const k = c.checker as { ok?: boolean; rules?: string[]; bytes?: number } | null | undefined
  if (!k || k.ok !== true) return tr('contentChanges.checker.none', 'Not checked.')
  return tr('contentChanges.checker.ok', 'Our checker passed it: {rules} ({bytes} bytes).', { rules: (k.rules || []).join(', ') || '-', bytes: k.bytes ?? 0 })
}

/** The ballot in a sentence: the result once closed, else how many of the deciders voted and when it ends. */
export function ballotLine(c: ContentRecord, tr: Tr): string {
  const b = c.ballot as { result?: any; ends?: string | null; deciders?: number; cast?: number } | undefined
  if (!b) return ''
  if (b.result && typeof b.result === 'object') {
    const word = b.result.status === 'PASSED' ? tr('contentChanges.ballot.passed', 'Passed') : tr('contentChanges.ballot.failed', 'Not passed')
    return b.result.sentence ? `${word}: ${b.result.sentence}` : word
  }
  const base = tr('contentChanges.ballot.open', '{cast} of {deciders} deciders have voted', { cast: b.cast ?? 0, deciders: b.deciders ?? 0 })
  return b.ends ? `${base} · ${tr('contentChanges.ballot.ends', 'closes {when} or when all have voted', { when: b.ends.slice(0, 16).replace('T', ' ') + ' UTC' })}` : base
}

/** What the change says it puts into the organization's space, short. */
export function contentSummary(c: ContentRecord, tr: Tr): string {
  const content = (c.content || {}) as Record<string, any>
  switch (c.kind) {
    case 'kit': return tr('contentChanges.summary.kit', 'A new version of {target} with {n} files', { target: String(c.target), n: Object.keys(content.files || {}).length })
    case 'proxy_spec': return tr('contentChanges.summary.proxy', 'A new proxy.yaml for {target} ({n} lines)', { target: String(c.target), n: String(content.proxy_yaml || '').split('\n').length })
    case 'policy_value': return tr('contentChanges.summary.policy', '{key} set to {value}', { key: String(c.target), value: JSON.stringify(content.value) })
    case 'console_text': return tr('contentChanges.summary.text', 'The console text {key}: {text}', { key: String(c.target), text: String(content.text || '') })
    case 'branding': return tr('contentChanges.summary.branding', 'Branding: {fields}', { fields: Object.keys(content).join(', ') })
    case 'compliance_pack': return tr('contentChanges.summary.pack', 'The compliance pack {name}: {rules}', { name: String(c.target), rules: Object.keys(content.rules || {}).join(', ') })
    default: return String(c.target)
  }
}

/** The applied record's before and after, as the two texts the page shows side by side (a kit shows its version numbers, a setting its values). */
export function appliedDiff(c: ContentRecord): { before: string; after: string } | null {
  if (c.state !== 'applied' && c.state !== 'undone') return null
  const before = c.before as Record<string, any> | null
  const after = c.after as Record<string, any> | null
  if (!before || !after) return null
  const show = (v: unknown) => (typeof v === 'string' ? v : v === null || v === undefined ? '' : JSON.stringify(v))
  if (c.kind === 'kit' || c.kind === 'proxy_spec') return { before: `v${show(before.latest_version)}`, after: `v${show(after.version)}` }
  return { before: show(before.value), after: show(after.value) }
}

// ── V0691 91-OL, decisions 6 and 9: a look change's places and an administrator's undo ─────────────────────────────────────────────────────────────

/** the two kinds that change how an organization looks (services/content_changes.LOOK_KINDS) */
export const LOOK_KINDS = ['branding', 'console_text'] as const
export function isLookKind(kind: unknown): boolean { return typeof kind === 'string' && (LOOK_KINDS as readonly string[]).includes(kind) }

/** one place where a look change is shown (services/org_look.places): the head of the organization's page, its entry in the list, its page in Pocket */
export function shownPlaceWord(place: string, tr: Tr): string {
  switch (place) {
    case 'page': return tr('contentChanges.shown.page', 'the organization’s page')
    case 'list': return tr('contentChanges.shown.list', 'the list of organizations')
    case 'pocket': return tr('contentChanges.shown.pocket', 'Pocket')
    default: return place
  }
}

/** how a day is written for the reader (the console's date helper, `formatDate` of '@/i18n'); without one, as the registry writes it (YYYY-MM-DD) */
export type DayFormat = (iso: string) => string
// the registry's day (UTC) at noon, so no reader's time zone moves it to the day before or after
const day = (v: unknown, fmt?: DayFormat) => {
  const d = typeof v === 'string' && /^\d{4}-\d{2}-\d{2}/.test(v) ? v.slice(0, 10) : ''
  return d && fmt ? fmt(`${d}T12:00:00Z`) : d
}

/** where an applied look change is shown and since when; once it was undone, until when. '' for any other change. */
export function shownLine(c: ContentRecord, tr: Tr, fmt?: DayFormat): string {
  const s = c.shown as { places?: unknown; since?: unknown; until?: unknown } | null | undefined
  if (!s || !Array.isArray(s.places) || !s.places.length || !day(s.since)) return ''
  const places = s.places.map((p) => shownPlaceWord(String(p), tr)).join(', ')
  return day(s.until)
    ? tr('contentChanges.shown.was', 'Shown on {places} from {since} to {until}.', { places, since: day(s.since, fmt), until: day(s.until, fmt) })
    : tr('contentChanges.shown.now', 'Shown on {places} since {since}.', { places, since: day(s.since, fmt) })
}

/** 91-OL3: the parts of a look change (the registry's `parts`): what a branding change set, or a text change's text */
export const LOOK_PARTS = ['logo', 'tagline', 'accent_color', 'text'] as const
export function partWord(part: string, tr: Tr): string {
  switch (part) {
    case 'logo': return tr('contentChanges.part.logo', 'Logo')
    case 'tagline': return tr('contentChanges.part.tagline', 'Tagline')
    case 'accent_color': return tr('contentChanges.part.accent_color', 'Colour')
    case 'text': return tr('contentChanges.part.text', 'Text')
    default: return part
  }
}

/** the registry's own sentence when it took back a part of a look (91-OL3), or the whole change (`part` empty), with the day and the reason the
 *  organization reads; '' without a day or a reason. `t` is one take of the record's `taken_back`, or the `taken_back` of a refused proposal. */
export function takenBackLine(t: unknown, tr: Tr, fmt?: DayFormat, part?: string): string {
  const u = t as { at?: unknown; reason?: unknown; part?: unknown } | null | undefined
  if (!u || typeof u !== 'object' || !day(u.at) || typeof u.reason !== 'string' || !u.reason.trim()) return ''
  const p = { day: day(u.at, fmt), reason: u.reason.trim() }
  switch (part ?? (typeof u.part === 'string' ? u.part : '')) {
    case 'logo': return tr('contentChanges.takenBackPart.logo', 'The registry took the logo back on {day}. Reason: {reason}', p)
    case 'tagline': return tr('contentChanges.takenBackPart.tagline', 'The registry took the tagline back on {day}. Reason: {reason}', p)
    case 'accent_color': return tr('contentChanges.takenBackPart.accent_color', 'The registry took the colour back on {day}. Reason: {reason}', p)
    case 'text': return tr('contentChanges.takenBackPart.text', 'The registry took the text back on {day}. Reason: {reason}', p)
    default: return tr('contentChanges.takenBack', 'The registry took this back on {day}. Reason: {reason}', p)
  }
}
/** what the registry took back of a change, one sentence per take: "this" when one take took every part, else one sentence per part */
export function takenBackLines(c: ContentRecord, tr: Tr, fmt?: DayFormat): string[] {
  const tb = c.taken_back as { takes?: unknown } | null | undefined
  const every = Array.isArray(c.parts) ? c.parts.map(String) : []
  const takes = tb && Array.isArray(tb.takes) ? tb.takes : []
  return takes.flatMap((t: any) => {
    const parts = Array.isArray(t?.parts) ? t.parts.map(String) : []
    if (!parts.length || (every.length && every.every((p: string) => parts.includes(p)))) return [takenBackLine(t, tr, fmt, '')]
    return parts.map((p: string) => takenBackLine(t, tr, fmt, p))
  }).filter(Boolean)
}
/** the parts the registry may still take back: those the change set and no take took yet */
export function partsLeft(c: ContentRecord): string[] {
  const gone = new Set<string>(Array.isArray(c.taken_back?.parts) ? c.taken_back.parts.map(String) : [])
  return (Array.isArray(c.parts) ? c.parts.map(String) : []).filter((p: string) => !gone.has(p))
}

// ── the proposal form ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

export interface ContentDraft {
  line: string; kind: ContentKind; target: string; title: string; problem: string
  filesJson: string; proxyYaml: string; valueJson: string; text: string; tagline: string; accent: string; logo: string; rulesJson: string
  /** V0691 91-OL: the logo itself, as base64 (read from the file field), instead of a logo address; '' when none */
  logoFile?: string
  /** V0691 91-OL2: the organization a look change goes to without a release line ('' for a change into a line) */
  org?: string
}
export function emptyDraft(line = '', title = '', org = ''): ContentDraft {
  return { line, kind: 'console_text', target: '', title, problem: '', filesJson: '', proxyYaml: '', valueJson: '', text: '', tagline: '', accent: '', logo: '', rulesJson: '', logoFile: '', org }
}

/** V0691 91-OL (decision 4): an organization's texts have three places, no free keys: the welcome (its members read it at the head of its page), who it is
 *  and how to work with it (public, in the list of organizations) */
export const TEXT_PLACES = ['welcome', 'about', 'work_with_us'] as const
export function placeWord(place: string, tr: Tr): string {
  switch (place) {
    case 'welcome': return tr('contentChanges.form.place.welcome', 'Welcome: the members read it at the head of the organization’s page')
    case 'about': return tr('contentChanges.form.place.about', 'Who we are: public, in the list of organizations')
    case 'work_with_us': return tr('contentChanges.form.place.workWithUs', 'Work with us: public, beside it')
    default: return place
  }
}
/** the largest logo the registry takes (services/org_logo.py, MAX_BYTES), as base64 characters */
export const LOGO_FILE_MAX_BYTES = 256 * 1024

/** The target a kind takes as its own label: a template id, a settings key, a console text key, or the fixed word. */
export function targetLabel(kind: ContentKind, tr: Tr): string {
  switch (kind) {
    case 'kit': case 'proxy_spec': return tr('contentChanges.form.targetTemplate', 'Template id (one of the organization’s own)')
    case 'policy_value': return tr('contentChanges.form.targetPolicy', 'Setting key (e.g. liability.mode)')
    case 'console_text': return tr('contentChanges.form.textPlace', 'Where the text stands')
    case 'compliance_pack': return tr('contentChanges.form.targetPack', 'Pack name (e.g. eu-retention)')
    default: return tr('contentChanges.form.targetBranding', 'Target')
  }
}

export function contentOf(d: ContentDraft): { ok: true; content: Record<string, unknown> } | { ok: false; field: string } {
  switch (d.kind) {
    case 'kit': {
      try { const files = JSON.parse(d.filesJson); return files && typeof files === 'object' && !Array.isArray(files) ? { ok: true, content: { files } } : { ok: false, field: 'files' } } catch { return { ok: false, field: 'files' } }
    }
    case 'proxy_spec': return d.proxyYaml.trim() ? { ok: true, content: { proxy_yaml: d.proxyYaml } } : { ok: false, field: 'proxy_yaml' }
    case 'policy_value': {
      try { return { ok: true, content: { value: JSON.parse(d.valueJson) } } } catch { return { ok: false, field: 'value' } }
    }
    case 'console_text': return d.text.trim() ? { ok: true, content: { text: d.text } } : { ok: false, field: 'text' }
    case 'compliance_pack': {
      try { const rules = JSON.parse(d.rulesJson); return rules && typeof rules === 'object' && !Array.isArray(rules) ? { ok: true, content: { rules } } : { ok: false, field: 'rules' } } catch { return { ok: false, field: 'rules' } }
    }
    default: {
      const content: Record<string, unknown> = {}
      if (d.tagline.trim()) content.tagline = d.tagline.trim()
      if (d.accent.trim()) content.accent_color = d.accent.trim()
      if (d.logo.trim() && d.logoFile) return { ok: false, field: 'logo_twice' }
      if (d.logo.trim()) content.logo_url = d.logo.trim()
      if (d.logoFile) content.logo_file = d.logoFile
      return Object.keys(content).length ? { ok: true, content } : { ok: false, field: 'branding' }
    }
  }
}

export interface Problem { field: string; sentence: string }
function contentFieldProblem(field: string, tr: Tr): string {
  switch (field) {
    case 'files': return tr('contentChanges.problem.files', 'The files are a JSON object of path to text.')
    case 'value': return tr('contentChanges.problem.value', 'The value is JSON (a number, text in quotes, true or false).')
    case 'branding': return tr('contentChanges.problem.branding', 'Give a tagline, an accent colour or a logo.')
    case 'proxy_yaml': return tr('contentChanges.problem.proxyYaml', 'Give the new proxy.yaml.')
    case 'rules': return tr('contentChanges.problem.rules', 'The rules are a JSON object: data_residency, retention, approval_thresholds, reporting.')
    case 'logo_twice': return tr('contentChanges.problem.logoTwice', 'Give a logo address or a logo file, not both.')
    default: return tr('contentChanges.problem.text', 'Fill in the text.')
  }
}
export function contentProblems(d: ContentDraft, tr: Tr): Problem[] {
  const out: Problem[] = []
  if (d.org) {          // 91-OL2: the organization's own look, without a line: only the two look kinds
    if (!isLookKind(d.kind)) out.push({ field: 'kind', sentence: tr('contentChanges.look.onlyLook', 'Here the organization changes its look only: its logo, tagline and colour, or a text.') })
  } else if (!d.line.trim()) out.push({ field: 'line', sentence: tr('contentChanges.problem.line', 'Choose the release line.') })
  if (!d.title.trim() || d.title.length > 160) out.push({ field: 'title', sentence: tr('contentChanges.problem.title', 'A title of 1 to 160 characters.') })
  if (!d.problem.trim() || d.problem.length > 6000) out.push({ field: 'problem', sentence: tr('contentChanges.problem.problem', 'Say why, in 1 to 6000 characters.') })
  const target = d.kind === 'branding' ? 'branding' : d.target.trim()
  if (!target || target.length > 200) out.push({ field: 'target', sentence: tr('contentChanges.problem.target', 'Name the target.') })
  else if (d.kind === 'console_text' && !(TEXT_PLACES as readonly string[]).includes(target)) out.push({ field: 'target', sentence: tr('contentChanges.problem.place', 'Choose where the text stands.') })
  const c = contentOf(d)
  if (!c.ok) out.push({ field: c.field, sentence: contentFieldProblem(c.field, tr) })
  return out
}

export function proposalOf(d: ContentDraft): ContentProposal | null {
  const c = contentOf(d)
  if (!c.ok || contentProblems(d, (_k, f) => f).length) return null
  const rest = { kind: d.kind, target: d.kind === 'branding' ? 'branding' : d.target.trim(), title: d.title.trim(), problem: d.problem.trim(), content: c.content }
  return d.org ? { organization_id: d.org, ...rest } : { code_distribution: d.line, ...rest }
}

export function isKind(v: unknown): v is ContentKind { return typeof v === 'string' && (CONTENT_KINDS as readonly string[]).includes(v) }

/** 91-OL2: the places of an organization's look, as its page shows them: the logo with its colour, the tagline, and the three texts */
export const LOOK_PLACES = ['mark', 'tagline', 'welcome', 'about', 'work_with_us'] as const
export type LookPlace = (typeof LOOK_PLACES)[number]
export function lookPlaceWord(place: string, tr: Tr): string {
  switch (place) {
    case 'mark': return tr('contentChanges.look.mark', 'Logo and colour')
    case 'tagline': return tr('contentChanges.part.tagline', 'Tagline')
    case 'welcome': return tr('contentChanges.look.welcome', 'Welcome (members)')
    case 'about': return tr('contentChanges.look.about', 'Who we are')
    case 'work_with_us': return tr('contentChanges.look.workWithUs', 'Work with us')
    default: return place
  }
}
/** the change that put up what a place shows now: the newest applied look change that set it and whose part the registry did not take back; null when none
 *  (the place may still show a value set before, or a logo uploaded by hand). `items` newest first, as the registry lists them. */
export function shownBy(items: ContentRecord[], place: LookPlace): ContentRecord | null {
  const parts = place === 'mark' ? ['logo', 'accent_color'] : [place === 'tagline' ? 'tagline' : 'text']
  for (const c of items) {
    if (c.state !== 'applied') continue
    const gone = new Set<string>(Array.isArray(c.taken_back?.parts) ? c.taken_back.parts.map(String) : [])
    const set = (Array.isArray(c.parts) ? c.parts.map(String) : []).filter((p: string) => parts.includes(p) && !gone.has(p))
    if (!set.length) continue
    if (place === 'mark' || place === 'tagline' ? c.kind === 'branding' : c.kind === 'console_text' && c.target === place) return c
  }
  return null
}
/** a look change's place in the part "Look": on the vote (open), or past */
export const isOpenChange = (c: ContentRecord) => c.state === 'balloting'
