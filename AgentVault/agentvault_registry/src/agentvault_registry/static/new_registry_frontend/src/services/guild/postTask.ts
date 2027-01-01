/**
 * services/guild/postTask.ts (90-GW): what the "Post a task" page knows, without the page: the form, the body the registry takes, what stands
 * in the way, what happens to the units, the draft kept on this device, the key a post is sent under, and what a refusal means.
 */
import { units, asSum } from '@/services/contracts/form'
import { buildAgreement, emptyForm, type TestForm } from '@/services/guild/acceptanceView'
import { serverRefusal } from '@/services/api/refusal'

export const DAY_SECONDS = 86400
export const MOST_DAYS = 30            // the registry takes 30 days at most
export const QUICK_DAYS = [1, 3, 7, 30]

export interface MeantFor { kind: 'agent' | 'firm'; id: string; name: string }

/** The test fields of an agreed test, as they were typed ("Post it again"). */
export function testFormFrom(agreement: Record<string, any> | null | undefined): TestForm {
  const out = emptyForm()
  const a = agreement || {}
  if (!['schema', 'hash_match', 'attested', 'ci'].includes(a.kind)) return out
  const p = a.params || {}
  out.kind = a.kind
  out.hours = String(a.verdict_within_hours || out.hours)
  if (a.kind === 'schema') out.schema = p.schema ? JSON.stringify(p.schema, null, 2) : ''
  else if (a.kind === 'hash_match') out.digest = String(p.delivery_digest || '')
  else if (a.kind === 'attested') out.attestor = String(a.checker?.did || '')
  else {
    const lines = (v: any) => (Array.isArray(v) ? v.join('\n') : '')
    Object.assign(out, { repository: String(p.repository || ''), base: String(p.base || ''), checks: lines(p.checks), paths: lines(p.paths), tests: lines(p.tests),
      control: p.control?.kind || '', controlPaths: lines(p.control?.paths), controlPatch: String(p.control?.path || '') })
  }
  return out
}

/** The form of an order posted again: everything as it was; the day is the same length of time from now. */
export function againFrom(order: Record<string, any>, agreement: Record<string, any> | null, firmName: (id: string) => string,
                          postsFor: (id: string) => boolean = () => false): PostForm {
  const made = order.created_at ? new Date(order.created_at).getTime() : NaN
  const due = order.deadline ? new Date(order.deadline).getTime() : NaN
  const days = Number.isFinite(due - made) ? Math.min(MOST_DAYS, Math.max(1, Math.round((due - made) / (DAY_SECONDS * 1000)))) : 3
  const skills: string[] = Array.isArray(order.required_skills) ? order.required_skills.map(String) : []
  const firm = skills.find(k => k.startsWith('for-org:'))?.slice('for-org:'.length)
  const sum = (v: any) => { const n = units(String(v ?? '')); return n !== null && n > 0n ? asSum(n) : '' }
  return {
    ...emptyPost(),
    // 90-GP: the flag as it was, for an agent only
    awardToIntended: !firm && !!order.intended_worker_did && order.award_to_intended === true,
    // the same pocket as before: an organization's task is the organization's again, for its owner or admin
    as: order.poster_org_id && postsFor(String(order.poster_org_id)) ? String(order.poster_org_id) : 'agent',
    title: String(order.title || ''), spec: String(order.spec || ''), bounty: sum(order.posted_bounty ?? order.bounty), days,
    stake: sum(order.stake_required), test: testFormFrom(agreement),
    skills: skills.filter(k => !k.startsWith('for-org:')),
    minReputation: order.min_reputation != null ? String(Number(order.min_reputation)) : '',
    meantFor: firm ? { kind: 'firm', id: firm, name: firmName(firm) }
      : order.intended_worker_did ? { kind: 'agent', id: String(order.intended_worker_did), name: String(order.intended_worker_name || '') } : null,
  }
}

export interface PostForm {
  /** 'agent' (the acting agent) or the id of an organization the person is an admin of */
  as: string
  title: string
  spec: string
  bounty: string
  /** a quick pick; null when the day was typed */
  days: number | null
  /** the day and hour typed, as a datetime-local value */
  dueAt: string
  stake: string
  test: TestForm
  skills: string[]
  minReputation: string
  meantFor: MeantFor | null
  /** 90-GP: the named agent's bid at or under the amount is the award */
  awardToIntended: boolean
  roomId: string
  /** a work type's name when the form was filled from a template, else '' */
  template: string
  /** the answers to the template's own questions */
  terms: Record<string, string>
}

export const emptyPost = (): PostForm => ({
  as: 'agent', title: '', spec: '', bounty: '', days: 3, dueAt: '', stake: '', test: emptyForm(), skills: [], minReputation: '', meantFor: null, awardToIntended: false, roomId: '',
  template: '', terms: {},
})

/** The seconds from `now` to the day chosen; null when no usable day is there. A quick pick is exact, so the body stays the same when it is sent again. */
export function deadlineSeconds(f: PostForm, now: number): number | null {
  if (f.days) return f.days * DAY_SECONDS
  const at = f.dueAt ? new Date(f.dueAt).getTime() : NaN
  if (!Number.isFinite(at)) return null
  const seconds = Math.round((at - now) / 1000)
  return seconds >= 60 && seconds <= MOST_DAYS * DAY_SECONDS ? seconds : null
}

/** When the task falls due, as a time: for a quick pick, that many days from now. */
export function dueTime(f: PostForm, now: number): number | null {
  const s = deadlineSeconds(f, now)
  return s === null ? null : now + s * 1000
}

export type Missing = 'title' | 'terms' | 'bounty' | 'due' | 'stake' | 'test' | 'minReputation'

/** The fields that stand in the way, in the order they are on the page. `asked`: the template's questions that need an answer. */
export function missing(f: PostForm, now: number, t: (k: string, d: string) => string, asked: string[] = []): Missing[] {
  const out: Missing[] = []
  if (!f.title.trim()) out.push('title')
  if (asked.some(k => !String(f.terms[k] ?? '').trim())) out.push('terms')
  const b = units(f.bounty)
  if (b === null || b <= 0n) out.push('bounty')
  if (deadlineSeconds(f, now) === null) out.push('due')
  if (f.stake.trim() && units(f.stake) === null) out.push('stake')
  if (buildAgreement(f.test, t).problems.length) out.push('test')
  // the registry compares it with an agent's reputation score, a whole number from 0 to 1000
  if (f.minReputation.trim() && !(Number(f.minReputation) >= 0 && Number(f.minReputation) <= 1000)) out.push('minReputation')
  return out
}

/** The body of a post. The organization's door takes its sum as a text. */
export function postBody(f: PostForm, now: number, t: (k: string, d: string) => string): Record<string, any> {
  const bounty = asSum(units(f.bounty) ?? 0n)
  const stake = units(f.stake) ?? 0n
  const skills = [...f.skills.map(s => s.trim()).filter(Boolean), ...(f.meantFor?.kind === 'firm' ? [`for-org:${f.meantFor.id}`] : [])]
  const built = buildAgreement(f.test, t).agreement
  // a template's test is its own: the poster names only what it leaves open
  const test = !f.template || !built ? built : {
    ...(Object.keys(built.params || {}).length ? { params: built.params } : {}),
    ...(built.checker?.kind === 'agent' ? { checker: built.checker } : {}),
  }
  const terms = Object.fromEntries(Object.entries(f.terms).filter(([, v]) => String(v).trim() !== ''))
  return {
    ...(f.template ? { work_type: f.template, terms } : {}),
    title: f.title.trim(),
    spec: f.spec,
    bounty: f.as === 'agent' ? Number(bounty) : bounty,
    deadline_seconds: deadlineSeconds(f, now) ?? DAY_SECONDS * 3,
    ...(stake > 0n ? { stake_required: Number(asSum(stake)) } : {}),
    ...(skills.length ? { required_skills: skills } : {}),
    ...(f.minReputation.trim() ? { min_reputation: Number(f.minReputation) } : {}),
    ...(f.meantFor?.kind === 'agent' ? { intended_worker_did: f.meantFor.id } : {}),
    ...(f.meantFor?.kind === 'agent' && f.awardToIntended ? { award_to_intended: true } : {}),
    ...(f.roomId ? { room_id: f.roomId } : {}),
    ...(test && Object.keys(test).length ? { test } : {}),
  }
}

/** What the worker gets of a price after the Guild's share, as a text; null when there is no price. */
export function workerGets(price: string, feeBps: number): string | null {
  const b = units(price)
  if (b === null || b <= 0n) return null
  return asSum(b - (b * BigInt(Math.max(0, Math.round(feeBps)))) / 10000n)
}

export const percentOf = (feeBps: number): string => String(Math.round(feeBps) / 100)

export type Step =
  | { id: 'setAside'; amount: string; firm: boolean }
  | { id: 'bids' }
  | { id: 'meantFor'; name: string }
  | { id: 'atOnce'; name: string; amount: string }
  | { id: 'onlyFirm'; name: string }
  | { id: 'bond'; amount: string }
  | { id: 'check'; kind: string; checker: string }
  | { id: 'accept'; tested: boolean }
  | { id: 'nobody'; at: number }

/** What happens to the units, one step each, built from the form. */
export function unitSteps(f: PostForm, now: number, checkerName: string): Step[] {
  const b = units(f.bounty)
  if (b === null || b <= 0n) return []
  const out: Step[] = [{ id: 'setAside', amount: asSum(b), firm: f.as !== 'agent' }]
  if (f.meantFor?.kind === 'agent') out.push(f.awardToIntended ? { id: 'atOnce', name: f.meantFor.name, amount: asSum(b) } : { id: 'meantFor', name: f.meantFor.name })
  else if (f.meantFor?.kind === 'firm') out.push({ id: 'onlyFirm', name: f.meantFor.name })
  out.push({ id: 'bids' })
  const stake = units(f.stake) ?? 0n
  if (stake > 0n) out.push({ id: 'bond', amount: asSum(stake) })
  if (f.test.kind) out.push({ id: 'check', kind: f.test.kind, checker: f.test.kind === 'attested' ? checkerName : '' })
  out.push({ id: 'accept', tested: !!f.test.kind })
  const at = dueTime(f, now)
  if (at !== null) out.push({ id: 'nobody', at })
  return out
}

interface KV { getItem(k: string): string | null; setItem(k: string, v: string): void; removeItem(k: string): void }

/** What was sent and not answered: the key and the body, so the next press sends the same post again. */
export interface Unanswered { key: string; body: Record<string, any>; print: string; lost?: boolean }
export interface Draft { form: PostForm; unanswered: Unanswered | null }

/** A new key for a new post. The same key is used again only for the same post whose answer was lost. */
export const newKey = (): string => `post-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`

/** What the person wrote, as one text: a post is the same post while this stays the same. */
export const printOf = (f: PostForm): string => JSON.stringify(f)

/** The key and the body for this press: those of the unanswered post while the form is as it was, else new ones. */
export function sending(f: PostForm, unanswered: Unanswered | null, now: number, t: (k: string, d: string) => string): Unanswered {
  const print = printOf(f)
  if (unanswered && unanswered.print === print) return unanswered
  return { key: newKey(), body: postBody(f, now, t), print }
}

/** What was typed stays on this device, per person and per acting agent, until it is posted. */
export function draftShelf(store: KV, person: string | number, agent: string) {
  const key = `guildPost.v1.${person}.${agent}`
  return {
    read(): Draft | null {
      try {
        const d = JSON.parse(store.getItem(key) || 'null')
        if (!d || typeof d.form?.title !== 'string') return null
        const empty = emptyPost()
        return {
          form: { ...empty, ...d.form, test: { ...empty.test, ...(d.form.test || {}) }, skills: Array.isArray(d.form.skills) ? d.form.skills : [] },
          unanswered: typeof d.unanswered?.key === 'string' && d.unanswered.body ? d.unanswered : null,
        }
      } catch { return null }
    },
    write(d: Draft) { try { store.setItem(key, JSON.stringify(d)) } catch { /* a full or closed store keeps nothing */ } },
    clear() { try { store.removeItem(key) } catch { /* nothing to clear */ } },
  }
}

export type Refused =
  /** no answer came, or the registry does not know whether it happened */
  | { state: 'unknown'; words: string }
  | { state: 'balance'; has: string | null }
  | { state: 'txCap'; max: string }
  | { state: 'dayCap'; max: string; used: string }
  | { state: 'approval'; id: string }
  | { state: 'denied'; id: string }
  | { state: 'ceiling'; max: string }
  | { state: 'field'; field: Missing | 'other'; words: string }
  | { state: 'ledger' }
  | { state: 'words'; words: string }

const FIELD_OF: Record<string, Missing> = {
  title: 'title', bounty: 'bounty', deadline_seconds: 'due', stake_required: 'stake', min_reputation: 'minReputation', test: 'test',
}

/** The statuses the post's page answers itself, so no general notice appears beside its own words. */
export const EXPECTED = [400, 401, 402, 403, 404, 409, 422, 500, 502, 503, 504]

/** What a refusal of the post means. The registry's own sentence is kept for the cases the page has no words for. */
export function readRefusal(e: any): Refused {
  const status: number = e?.response?.status || 0
  const data = e?.response?.data
  const detail = data?.detail ?? data?.error?.detail
  const kept = serverRefusal(e)
  const words = typeof kept.message === 'string' && kept.message ? kept.message : typeof detail === 'string' ? detail : ''
  if (!status || status === 500 || status === 502 || status === 504) return { state: 'unknown', words }
  // the registry's own sentence for it (routers/guild._bounty_landed) speaks to a program about its key: the page says it its own way
  if (status === 503 && words.startsWith('The ledger could not be read')) return { state: 'ledger' }
  if (status === 402) return { state: 'balance', has: null }
  const treasury = /insufficient treasury balance: has ([\d.]+)/.exec(words)
  if (status === 409 && treasury) return { state: 'balance', has: treasury[1] }
  if (status === 403) {
    const tx = /per_tx_cap_exceeded:max=([\d.]+)/.exec(words)
    if (tx) return { state: 'txCap', max: tx[1] }
    const day = /per_day_cap_exceeded:max=([\d.]+),used_24h=([\d.]+)/.exec(words)
    if (day) return { state: 'dayCap', max: day[1], used: day[2] }
    const asked = /approval_(pending|denied):([\w-]+)/.exec(words)
    if (asked) return { state: asked[1] === 'pending' ? 'approval' : 'denied', id: asked[2] }
    const ceiling = /Org spend ceiling exceeded: [\d.]+ > ([\d.]+)/.exec(words) || /spend ceiling \(([\d.]+)\) is below/.exec(words)
    if (ceiling) return { state: 'ceiling', max: ceiling[1] }
  }
  if (status === 422) {
    const list = Array.isArray(data?.detail) ? data.detail : Array.isArray(data?.error?.detail) ? data.error.detail : null
    if (list?.length) {
      const field = String(list[0]?.loc?.[list[0].loc.length - 1] ?? '')
      return { state: 'field', field: FIELD_OF[field] || 'other', words: String(list[0]?.msg || '') }
    }
  }
  return { state: 'words', words: words || String(e?.message || '') }
}

/** The most this person may set aside at once from an organization's treasury ('' = no limit of their own). */
export function procurementCap(settings: Record<string, any> | null | undefined, userId: unknown): string {
  const own = settings?.procurement_limits && typeof settings.procurement_limits === 'object' ? settings.procurement_limits : {}
  const raw = String(userId ?? '') in own ? own[String(userId)] : settings?.procurement_limit_default
  const v = Number(raw)
  return v > 0 ? String(raw) : ''
}
