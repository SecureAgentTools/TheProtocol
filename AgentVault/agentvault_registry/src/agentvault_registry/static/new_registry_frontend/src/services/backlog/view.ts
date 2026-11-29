// V0677 77-B3: the Backlog tab's pure rules (sessionlogs2026/DESIGN_2026-11-25_BACKLOG_TAB.md, design 4). The registry decides every act again (part B1's rail):
// these say what the page offers, never what is allowed.
import type { BacklogFilters, BacklogItem, ProposeBody } from '@/services/api/backlog'
import type { RepoAccountStatus } from '@/services/api/repoAccount'

export const STATES = ['proposed', 'accepted', 'scheduled', 'in_work', 'done', 'dropped'] as const
export const KINDS = ['code', 'test', 'docs', 'design', 'ops', 'research'] as const
export const SIZES = ['S', 'M', 'L'] as const
const HAND_STATES = ['proposed', 'accepted', 'scheduled']                 // a hand is raised on an item still to be taken
const CLOSED = ['done', 'dropped']
const TEMPLATE_VERSION = /^ctpv_[0-9A-Za-z_-]{4,43}$/
export const MAX_PATHS = 50

/** The fourth tab: a linked, active account, on a registry whose backlog answers (null: not read yet, so no tab that may lead nowhere). */
export function tabVisible(repo: Pick<RepoAccountStatus, 'linked' | 'state'> | null | undefined, enabled: boolean | null): boolean {
  return enabled === true && !!repo && repo.linked === true && repo.state === 'active'
}

/** V0678 (Group B): what the Backlog page is BEFORE it asks the backlog, from the person's link alone. The registry's rule (77-B1, the design's):
 *  no link and a closed account answer 403 with the sentence, a paused one reads and does not act, an active one reads and acts. So with no
 *  link, or a closed one, the page is the sentence and the link control as its state, and the backlog read is never asked: a refusal on a
 *  page is not a failed read. null: the backlog is read (an active or a paused account, a state not known here, or a link that could not be
 *  read, where the registry's own answer decides as before). */
export interface LinkGate { code: 'repo_account_required' | 'repo_account_closed'; notOpen: boolean }
export function linkGate(repo: Pick<RepoAccountStatus, 'enabled' | 'linked' | 'state'> | null | undefined): LinkGate | null {
  if (!repo) return null
  if (!repo.linked) return { code: 'repo_account_required', notOpen: !repo.enabled }
  if (repo.state === 'closed') return { code: 'repo_account_closed', notOpen: false }
  return null
}

export function canRaiseHand(it: Pick<BacklogItem, 'state' | 'my_hand'>, canAct: boolean): boolean {
  return canAct && HAND_STATES.includes(it.state) && !it.my_hand
}

/** A decider's acts on this item now: accept a proposed item, drop before it is scheduled, record the release that carried it, mark it security-sensitive. */
export function decisions(it: Pick<BacklogItem, 'state' | 'you_decide' | 'security_sensitive'>): { accept: boolean; drop: boolean; ship: boolean; mark: boolean } {
  const d = it.you_decide === true
  const open = !CLOSED.includes(it.state)
  return { accept: d && it.state === 'proposed', drop: d && (it.state === 'proposed' || it.state === 'accepted'), ship: d && open, mark: d && open && !it.security_sensitive }
}

/** The scope switch: 'all' (the protocol's and the person's organizations'), 'protocol', or an organization's id. */
export function scopeQuery(scope: string): BacklogFilters {
  if (!scope || scope === 'all') return {}
  if (scope === 'protocol') return { scope: 'protocol' }
  return { scope: 'organization', organization_id: scope }
}

/** The roadmap's list: never a security-sensitive item (even for a decider reading it there), never a dropped one. */
export function roadmapItems<T extends Pick<BacklogItem, 'security_sensitive' | 'state'>>(items: T[]): T[] {
  return items.filter((i) => !i.security_sensitive && i.state !== 'dropped')
}

export function pathsFromText(text: string): string[] {
  const out: string[] = []
  for (const p of String(text || '').split(/[\n,]/).map((x) => x.trim()).filter(Boolean)) if (!out.includes(p)) out.push(p)
  return out.slice(0, MAX_PATHS)
}

export interface ProposeForm {
  scope: 'protocol' | 'organization'; organization_id: string; code_distribution: string; title: string; problem: string; proof: string; paths: string
  kind: string; size: string; suggested_bounty: string; security_sensitive: boolean; template_version_id: string
}
export type ProposeCheck = { ok: true; body: ProposeBody } | { ok: false; field: keyof ProposeForm }

/** The form as the rail takes it: only what was filled, the organization only for its scope, the bounty a plain number (nothing is locked by it). */
export function proposalBody(f: ProposeForm): ProposeCheck {
  for (const k of ['title', 'problem', 'proof'] as const) if (!String(f[k] || '').trim()) return { ok: false, field: k }
  if (f.scope === 'organization' && !String(f.organization_id || '').trim()) return { ok: false, field: 'organization_id' }
  const body: ProposeBody = { scope: f.scope, title: f.title.trim(), problem: f.problem.trim(), proof: f.proof.trim(), paths: pathsFromText(f.paths),
    kind: f.kind, size: f.size }
  if (f.scope === 'organization') {
    body.organization_id = f.organization_id.trim()
    if (String(f.code_distribution || '').trim()) body.code_distribution = f.code_distribution.trim()
  }
  const b = String(f.suggested_bounty ?? '').trim()
  if (b) {
    const n = Number(b)
    if (!Number.isFinite(n) || n < 0) return { ok: false, field: 'suggested_bounty' }
    body.suggested_bounty = n
  }
  if (f.security_sensitive) body.security_sensitive = true
  const tv = String(f.template_version_id || '').trim()
  if (tv) {
    if (!TEMPLATE_VERSION.test(tv)) return { ok: false, field: 'template_version_id' }
    body.proof_test = { template_version_id: tv }
  }
  if (!body.paths?.length) delete body.paths
  return { ok: true, body }
}
