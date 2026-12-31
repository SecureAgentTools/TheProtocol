// V0670 70-V5 (gwo_72832a7b; the Commander's screenshot of the Shenzhen firm, work room seq 145): ONE rule for a firm's card, read by Discovery's Firms strip
// and by the directory beside the open books, so the two never say different things about a firm. Pure: the views translate and draw, this decides.
//
// A firm is LOCAL (this registry's own answer: its work as the firm, its agents' work apart, open books, an intake agent) or REMOTE (one the federated
// Directory indexed: a name, its HOME, a logo address on that home, a website, the counts the index carries). A remote firm shows only what the index says:
// what it does not say is null (unknown is not zero), and a door that cannot work from here is not drawn.
import { safeLogo } from '@/services/orgMark'
import { agentsWork, agentsWorkIsNone, type AgentsWork } from '@/services/firmCounts'
import { safeExternalUrl } from '@/utils/safeUrl'
import type { DirectoryOrganization } from '@/services/api/directory'
import { readLook, type OrgLook } from '@/services/orgLook'

export interface FirmCard {
  key: string
  /** the organization's id at its home */
  id: string
  name: string
  slug: string | null
  description: string | null
  remote: boolean
  /** the registry it lives on, for a remote firm; null for this registry's own */
  homeName: string | null
  homeOrigin: string | null
  /** a logo address the console may draw (this registry's own path, or an organization logo on the firm's own home), else null: the placeholder */
  logo: string | null
  website: string | null
  /** the firm's page at its home (a web address), for a remote firm */
  pageUrl: string | null
  members: number | null
  agents: number | null
  /** the work settled AS the firm (delivered) */
  settled: number | null
  /** the work the firm commissioned: null where the answer does not say */
  commissioned: number | null
  /** the agents' own work, apart from the firm's: null where the answer does not say */
  byAgents: AgentsWork | null
  stars: { avg: number; n: number } | null
  /** whether its records are public: null where not known (a remote firm: the index does not say) */
  openBooks: boolean | null
  engage: { available: boolean; did: string | null; reason: string | null } | null
  /** V0691 91-OL: the organization's own look (its tagline, colour and two public texts), read through the console's rules; absent when it has none, so
   *  the entry looks as before */
  look?: OrgLook
}

/** V0691 91-OL: `{ look }` when the answer states any part of a look the console may draw, else nothing */
function lookOf(o: unknown): { look?: OrgLook } {
  const l = readLook(o)
  return l.tagline || l.accentColor || l.about || l.workWithUs ? { look: { ...l, welcome: null } } : {}
}

export interface ThisRegistry { name?: string | null; origin?: string | null }

const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null)
const web = (v: unknown): string | null => (typeof v === 'string' && /^https?:\/\//i.test(v) ? safeExternalUrl(v) || null : null)

export function firmFromDirectory(o: DirectoryOrganization): FirmCard {
  const home = o.home || null
  return {
    key: `r:${home?.origin || o.source}:${o.id}`, id: o.id, name: o.name, slug: o.slug, description: o.description || null,
    remote: true, homeName: home?.name || o.source || null, homeOrigin: home?.origin || null,
    logo: safeLogo({ logo: o.logo, home }), website: web(o.website), pageUrl: web(o.page),
    members: num(o.memberCount), agents: num(o.agentCount), settled: num(o.settledWork), commissioned: null,
    // V0674 74-X5: what the firm's HOME states of its record by its agents and of its open books, through the index. Not stated is null (never zero, never closed).
    byAgents: agentsWork(o.memberWork), stars: null, openBooks: typeof o.openBooks === 'boolean' ? o.openBooks : null, engage: null,
    ...lookOf(o),
  }
}

/** V0674 74-X5: a firm of ANOTHER registry whose home states nothing of its agents' work (an older registry, or a read that failed): the card says "not stated",
 *  which is not the same as none. A firm of this registry has its own answer or no line at all, and never carries a claim about another home. */
export function byAgentsNotStated(c: Pick<FirmCard, 'remote' | 'byAgents'>): boolean {
  return c.remote && c.byAgents === null
}

/** one entry of this registry's GET /organizations/discover/firms */
export function firmFromLocal(f: any, mine: ThisRegistry | null): FirmCard {
  const w = agentsWork(f?.member_work)
  return {
    key: `l:${f.org_id}`, id: f.org_id, name: f.name, slug: f.slug ?? null, description: f.description || null,
    remote: false, homeName: null, homeOrigin: mine?.origin || null,
    logo: safeLogo({ logo: typeof f.logo === 'string' ? f.logo : null, home: null }), website: null, pageUrl: null,
    members: num(f.member_count), agents: num(f.agent_count), settled: num(f.verified_jobs), commissioned: num(f.commissioned),
    byAgents: w, stars: (f.stars_n ?? 0) > 0 ? { avg: Number(f.stars_avg), n: Number(f.stars_n) } : null,
    openBooks: typeof f.transparency === 'boolean' ? f.transparency : null,
    engage: { available: !!f.engage_available, did: f.intake_agent_did ?? null, reason: f.engage_reason ?? null },
  }
}

/** one entry of this registry's GET /organizations/public/listed (the directory beside the open books): the listed shape, not the Firms strip's */
export function firmFromListed(o: { id: string; slug?: string | null; name: string; description?: string | null; website?: string | null; logo?: string | null;
  page?: string | null; member_count?: number; agent_count?: number; settled_work?: number; member_work?: unknown; tagline?: string | null;
  accent_color?: string | null; about?: string | null; work_with_us?: string | null }, mine: ThisRegistry | null): FirmCard {
  return {
    key: `l:${o.id}`, id: o.id, name: o.name, slug: o.slug ?? null, description: o.description || null, remote: false, homeName: null, homeOrigin: mine?.origin || null,
    // V0674 74-FL: the registry states a local firm's hosted logo as an ABSOLUTE address on its own origin; this registry's own origin is the home
    // of a local firm, so safeLogo accepts it (a foreign origin, a plain-http address and a path that is not an organization's logo are refused as before)
    logo: safeLogo({ logo: typeof o.logo === 'string' ? o.logo : null, home: mine?.origin ? { name: mine.name ?? null, origin: mine.origin } : null }), website: web(o.website), pageUrl: web(o.page),
    members: num(o.member_count), agents: num(o.agent_count), settled: num(o.settled_work), commissioned: null, byAgents: agentsWork(o.member_work),
    stars: null, openBooks: null, engage: null,
    ...lookOf(o),
  }
}

/** this registry's firms and the federation's, as one list: a firm both local and indexed once (the local one); an indexed firm whose home IS this registry
 *  dropped (it is listed from the registry itself); ranked by the work settled as the firm, local first on a tie. */
export function foldFirms(local: FirmCard[], remote: FirmCard[], mine: ThisRegistry | null): { cards: FirmCard[]; dropped: number } {
  const localIds = new Set(local.map((c) => c.id))
  let dropped = 0
  const keep = remote.filter((r) => {
    const sameHome = !!mine && ((mine.origin && r.homeOrigin && mine.origin === r.homeOrigin) || (mine.name && r.homeName === mine.name))
    const sameFirm = localIds.has(r.id) && (!r.homeOrigin || !mine?.origin || r.homeOrigin === mine.origin)
    if (sameHome || sameFirm) { dropped++; return false }
    return true
  })
  const rank = (c: FirmCard) => c.settled ?? -1
  const cards = [...local, ...keep]
    .map((c, i) => ({ c, i }))
    .sort((a, b) => rank(b.c) - rank(a.c) || Number(a.c.remote) - Number(b.c.remote) || a.i - b.i)
    .map((x) => x.c)
  return { cards, dropped }
}

/** the work, each count said once: as the firm, then by its agents. A part the answer did not say is null. */
export function settledBlock(c: FirmCard): { asFirm: { delivered: number; commissioned: number | null } | null; byAgents: { delivered: number; commissioned: number } | null } {
  const asFirm = c.settled === null ? null : { delivered: c.settled, commissioned: c.commissioned }
  const byAgents = c.byAgents && !agentsWorkIsNone(c.byAgents) ? { delivered: c.byAgents.jobs, commissioned: c.byAgents.commissioned } : null
  return { asFirm, byAgents }
}

export type BountyDoor = { kind: 'local' } | { kind: 'remote'; home: string; url: string | null }

/** what a card may offer. Engage only where the firm has an intake agent (a closed door is not drawn); the bounty form for a firm of this registry; for a
 *  firm on another registry no button, but a sentence saying where its orders are posted and the link to it (a button the console cannot make work is a dead button). */
export function firmDoors(c: FirmCard): { engage: { did: string } | null; bounty: BountyDoor; why: string | null } {
  if (!c.remote) {
    const e = c.engage
    return { engage: e && e.available && e.did ? { did: e.did } : null, bounty: { kind: 'local' }, why: null }
  }
  const home = c.homeName || 'its home registry'
  return { engage: null, bounty: { kind: 'remote', home, url: c.pageUrl }, why: `This firm lives on ${home}: its orders are posted and its work engaged there.` }
}

type Tr = (key: string, fallback: string) => string
type TrP = (key: string, fallback: string, params: Record<string, unknown>) => string

/** "1 member · 4 agents": the counts a card carries, in the singular where there is one (a count the answer did not give is left out). */
export function countLine(f: Pick<FirmCard, 'members' | 'agents'>, t: Tr, tp: TrP): string {
  const parts: string[] = []
  if (typeof f.members === 'number') parts.push(f.members === 1 ? t('orgDirectory.memberOne', '1 member') : tp('orgDirectory.members', '{n} members', { n: f.members }))
  if (typeof f.agents === 'number') parts.push(f.agents === 1 ? t('orgDirectory.agentOne', '1 agent') : tp('orgDirectory.agents', '{n} agents', { n: f.agents }))
  return parts.join(' · ')
}
