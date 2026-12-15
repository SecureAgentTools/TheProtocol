/**
 * V0677 77-KH: what each topology row says about a registry, from that registry's own signed card (the registry's
 * services/topology_facts.py): its display name, its unit, its software version (V0685 85-LA3) and the regulatory certificates
 * its card states. Kept by trust
 * domain and by name, like the plates (usePlate.ts), so the shared hover card finds them whichever view drew the node.
 */
export interface StatedRegulation {
  regulator: string
  regulatorTrustDomain: string
  jurisdiction: string | null
  domain: string | null
  expiresAt: string | null
  demonstration: boolean
  /** this registry holds a passing verdict about the regulator's licence (null: it does not know that regulator) */
  regulatorLicencePassing: boolean | null
}

export interface TopologyFacts {
  displayName: string | null
  unit: string | null
  /** V0685 85-LA3: what the registry's own signed card publishes as its software version, so a hover shows it without a click */
  softwareVersion: string | null
  regulatedBy: StatedRegulation[]
}

const facts = new Map<string, TopologyFacts>()
const norm = (v: unknown): string => String(v ?? '').trim().toLowerCase().replace(/^spiffe:\/\//, '').replace(/\/+$/, '')
const word = (v: unknown): string | null => (typeof v === 'string' && v.trim() ? v.trim() : null)

function fromRow(r: any): TopologyFacts | null {
  if (!r || typeof r !== 'object' || !('display_name' in r || 'unit' in r || 'regulated_by' in r || 'software_version' in r)) return null
  const regs = Array.isArray(r.regulated_by) ? r.regulated_by : []
  return {
    displayName: word(r.display_name),
    unit: word(r.unit),
    softwareVersion: word(r.software_version),
    regulatedBy: regs.filter((g: any) => g && word(g.regulator_trust_domain)).map((g: any) => ({
      regulator: word(g.regulator) || word(g.regulator_trust_domain) || '',
      regulatorTrustDomain: norm(g.regulator_trust_domain),
      jurisdiction: word(g.jurisdiction),
      domain: word(g.domain),
      expiresAt: word(g.expires_at),
      demonstration: g.demonstration === true,
      regulatorLicencePassing: typeof g.regulator_licence_passing === 'boolean' ? g.regulator_licence_passing : null,
    })),
  }
}

/** Keep what the rows of a /public/topology answer say (the flat list and the tier buckets). */
export function rememberTopologyFacts(rows: any[]): void {
  for (const r of rows || []) {
    const f = fromRow(r)
    if (!f) continue
    for (const k of [norm(r.trust_domain), norm(r.name)]) if (k) facts.set(k, f)
  }
}

/** The facts for a hovered registry, by its name first (an operator shares its frame's trust domain), else its trust domain. */
export function topologyFacts(o: { name?: string | null, trustDomain?: string | null } | null | undefined): TopologyFacts | null {
  if (!o) return null
  return facts.get(norm(o.name)) ?? facts.get(norm(o.trustDomain)) ?? null
}

export function clearTopologyFacts(): void { facts.clear() }
