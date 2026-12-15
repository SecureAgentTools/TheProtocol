/**
 * V0677 77-KP: what the shared registry hover card says (DESIGN_2026-11-25_REGISTRY_CARD.md, Console, "The hover card").
 *
 * Display name, mark, unit, role, software version, a measured status and the regulated-by summary. Nothing is invented: an
 * agent count nobody measured reads "unknown" (the card used to print a literal 100% and 0), a health nobody measured is null and
 * the card draws no health row at all (V0685 85-LA3: nothing measures a percentage for a registry, and "Health unknown" beside
 * a green ACTIVE read as a fault; a measured number still reads as one), a status the row
 * does not carry reads unknown (it used to read ACTIVE), and the regulated-by summary comes only from a plate that verified
 * in this browser (services/registryCard/plate.ts). Role and software version are fields of the wider topology slice the
 * design names; a row that does not carry them shows no such line.
 */
import type { RegulatedPlate, RegulatorFramePlate } from './plate'
import type { StatedRegulation } from './topologyFacts'

export interface HoverInput {
  name: string
  displayName?: string | null
  status?: string | null
  /** V0685 85-LA3: set only when `status` was probed; `at` is the probe's time in ms, null when the console does not have it */
  statusProbe?: { at?: number | null } | null
  health?: number | null
  agentCount?: number | null
  role?: string | null
  softwareVersion?: string | null
  unit?: string | null
}

export interface HoverFacts {
  title: string
  status: string
  statusKnown: boolean
  /** the state was probed (not the card's lifecycle state read as if it were measured) */
  probed: boolean
  /** when it was probed, in ms; null when the console has no time */
  probedAt: number | null
  /** "98%" when a number was measured, else null: no row, never the word "unknown" */
  health: string | null
  agents: string
  role: string | null
  softwareVersion: string | null
  unit: string | null
  regulatedBy: string | null
  /** V0677 77-KH: the regulated-by line is what the registry's own signed card states, not a plate verified here */
  regulatedByStated: boolean
  demonstration: boolean
}

const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null)
const word = (v: unknown): string | null => (typeof v === 'string' && v.trim() ? v.trim() : null)

export function hoverFacts(
  r: HoverInput,
  opts: { unknown?: string, plates?: RegulatedPlate[] | null, frame?: RegulatorFramePlate | null, stated?: StatedRegulation[] | null } = {},
): HoverFacts {
  const unknown = opts.unknown ?? 'unknown'
  const health = num(r.health)
  const agents = num(r.agentCount)
  const status = word(r.status)
  const plate = (opts.plates || [])[0] || null
  // a plate verified in this browser first; then a regulator frame's own; then (V0677 77-KH) what the card states
  const stated = !plate && !opts.frame ? (opts.stated || [])[0] || null : null
  const regulatedBy = plate
    ? [plate.authority, plate.jurisdiction, plate.domain].filter(Boolean).join(' · ')
    : opts.frame ? ['Regulator frame', opts.frame.jurisdictions.join(', '), opts.frame.domains.join(', ')].filter(Boolean).join(' · ')
      : stated ? [stated.regulator, stated.jurisdiction, stated.domain].filter(Boolean).join(' · ') : null
  return {
    title: word(r.displayName) || word(r.name) || unknown,
    status: status ? status.toUpperCase() : unknown.toUpperCase(),
    statusKnown: !!status,
    probed: !!(status && r.statusProbe),
    probedAt: status && r.statusProbe && typeof r.statusProbe.at === 'number' && Number.isFinite(r.statusProbe.at) && r.statusProbe.at > 0 ? r.statusProbe.at : null,
    health: health === null ? null : `${Math.round(health)}%`,
    agents: agents === null ? unknown : String(Math.round(agents)),
    role: word(r.role),
    softwareVersion: word(r.softwareVersion),
    unit: word(r.unit),
    regulatedBy: regulatedBy || null,
    regulatedByStated: !!stated,
    demonstration: !!(plate?.demonstration || (!plate && opts.frame?.demonstration) || stated?.demonstration),
  }
}

/** The clock time of a probe, 24-hour in the reader's locale ("22:44"); the same digits in every locale's order. */
export function probeClock(ms: number, locale?: string): string {
  return new Intl.DateTimeFormat(locale || undefined, { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(new Date(ms))
}
