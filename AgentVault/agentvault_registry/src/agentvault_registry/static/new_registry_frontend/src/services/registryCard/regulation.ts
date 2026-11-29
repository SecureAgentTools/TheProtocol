/**
 * V0679 79-JP: everything that can be regulated on a registry, each with this registry's state, read from its card.
 *
 * The protocol's closed vocabulary of regulated acts is the server's REG_ACTIONS (services/regulatory_auth.py); a regulator's claim and a
 * certificate name a domain from DOMAINS (services/regulator_role.py), and only ACTING_DOMAINS are read by a rail. V0679 79-JS: the registry
 * publishes them (`regulation_catalogue` in /api/v1/public/registry-config), and this module reads that catalogue; the lists below are only the
 * fallback for a registry that publishes none (a release before V0679). An action a card names that the catalogue does not know is listed after
 * the known ones, never dropped. A card 0.8 says beside its certificates, per regulator, its name, its demonstration mark and its console
 * address (`compliance.regulators`), so a reader whose own registry does not know the regulator still reads them.
 *
 * A line's state:
 *   held                live certificate(s) permit it, at least one from an authority that is not a demonstration;
 *   held_demonstration  only demonstration authorities' certificates permit it: a demonstration, which authorizes nothing (REGAUTH never takes a
 *                       demonstration certificate as cover outside a sandbox, services/regulatory_auth.py);
 *   recorded            no certificate, but the operator recorded an authorization reference (the operator's own attestation, verified by nobody);
 *   none                nothing holds it here.
 * The authority's name is the one a certificate that verified in this browser earned (services/registryCard/plate.ts); unverified, its trust
 * domain stands in, as the certificate names it.
 */
import type { CardCertificate } from '@/services/regulatory'
import type { RegulatedPlate } from './plate'

export interface RegulatedAction { action: string; label: string; displayOnly: boolean; i18nKey?: string }

export const REGULATED_ACTIONS: readonly RegulatedAction[] = [
  { action: 'exchange.listing', label: 'Approving an AGORA listing', displayOnly: false, i18nKey: 'registryRegulation.action.exchangeListing' },
  { action: 'exchange.ipo', label: 'Opening an AGORA launch', displayOnly: false, i18nKey: 'registryRegulation.action.exchangeIpo' },
  { action: 'fiat.lane', label: 'The fiat purchase lane', displayOnly: false, i18nKey: 'registryRegulation.action.fiatLane' },
  // declared, recorded and published, never gated: gating the registry's own operation would freeze the registry that declares it
  { action: 'registry.operation', label: 'Operating this registry', displayOnly: true, i18nKey: 'registryRegulation.action.registryOperation' },
]

export interface RegulatorDomain { domain: string; label: string; acting: boolean; i18nKey: string }

export const REGULATOR_DOMAINS: readonly RegulatorDomain[] = [
  { domain: 'financial', label: 'Financial', acting: true, i18nKey: 'registryRegulation.domain.financial' },
  { domain: 'data_protection', label: 'Data protection', acting: false, i18nKey: 'registryRegulation.domain.dataProtection' },
  { domain: 'ai_act', label: 'AI Act', acting: false, i18nKey: 'registryRegulation.domain.aiAct' },
]

/** The registry's own catalogue (registry-config `regulation_catalogue`, V0679 79-JS); absent on an older registry. */
export interface RegulationCatalogue {
  actions: { action: string; display_only: boolean; default_scope?: string }[]
  domains: { domain: string; acting: boolean }[]
}

function catalogueOk(c: unknown): c is RegulationCatalogue {
  const x = c as any
  return !!x && Array.isArray(x.actions) && x.actions.length > 0 && x.actions.every((a: any) => typeof a?.action === 'string')
    && Array.isArray(x.domains) && x.domains.every((d: any) => typeof d?.domain === 'string')
}

/** The acts, in the registry's order: its catalogue's when it publishes one, the labels and keys from the list above where they are known;
 *  else the list above. */
export function regulatedActions(catalogue?: unknown): RegulatedAction[] {
  if (!catalogueOk(catalogue)) return [...REGULATED_ACTIONS]
  return catalogue.actions.map((a) => {
    const known = REGULATED_ACTIONS.find((k) => k.action === a.action)
    return { action: a.action, label: known?.label || a.action, displayOnly: a.display_only === true, i18nKey: known?.i18nKey }
  })
}

/** The domains a regulator's claim can name, from the registry's catalogue when it publishes one, else the list above. */
export function regulatorDomains(catalogue?: unknown): RegulatorDomain[] {
  if (!catalogueOk(catalogue)) return [...REGULATOR_DOMAINS]
  return catalogue.domains.map((d) => {
    const known = REGULATOR_DOMAINS.find((k) => k.domain === d.domain)
    return { domain: d.domain, label: known?.label || d.domain, acting: d.acting === true, i18nKey: known?.i18nKey || '' }
  })
}

/** A card 0.8's `compliance.regulators` entry: what the card's own registry read about a regulator when it took its certificates. */
export interface CardRegulator { trustDomain: string; regulator: string | null; demonstration: boolean; consoleUrl: string | null }

/** `compliance.regulators` of a card (0.8), read; a card without it (0.6, 0.7, an older registry) has none. */
export function cardRegulators(card: unknown): CardRegulator[] {
  const list = (card as any)?.compliance?.regulators
  if (!Array.isArray(list)) return []
  return list.filter((r: any) => r && typeof r.trust_domain === 'string' && r.trust_domain.trim()).map((r: any) => ({
    trustDomain: normTd(r.trust_domain),
    regulator: str(r.regulator),
    demonstration: r.demonstration === true,
    consoleUrl: typeof r.console_url === 'string' && /^https:\/\/[^/\s]+/.test(r.console_url) ? r.console_url.replace(/\/+$/, '') : null,
  }))
}

export type LineState = 'held' | 'held_demonstration' | 'recorded' | 'none'

export interface Holding {
  authority: string
  regulatorTrustDomain: string
  jurisdiction: string | null
  domain: string | null
  expiresAt: string | null
  demonstration: boolean
  /** the authority's name came from a certificate that verified in this browser */
  verified: boolean
  /** the authority's own public Regulator page, or null when its trust domain is not a host name */
  page: string | null
}

export interface Declared { authority: string | null; mode: string; scope: string | null; authorityFrame: string | null }

export interface RegulationLine {
  action: string
  label: string
  /** the label's en.json key (an action this console does not know has none: its code is its label) */
  i18nKey: string | null
  displayOnly: boolean
  declared: Declared | null
  holdings: Holding[]
  recorded: any[]
  state: LineState
}

const HOST = /^(?=.{4,253}$)[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$/
const normTd = (v: unknown): string => String(v ?? '').trim().toLowerCase().replace(/^spiffe:\/\//, '').replace(/\/+$/, '')
const str = (v: unknown): string | null => (typeof v === 'string' && v.trim() ? v.trim() : null)

/** The authority's own public Regulator page: the console address its card's registry knows for it (card 0.8), else its registry's
 *  console at the trust domain the certificate names (a regulator frame serves it). */
export function regulatorPage(trustDomain: unknown, consoleUrl?: string | null): string | null {
  if (consoleUrl && /^https:\/\/[^/\s]+/.test(consoleUrl)) return `${consoleUrl.replace(/\/+$/, '')}/#/regulator`
  const td = normTd(trustDomain)
  return HOST.test(td) ? `https://${td}/ui/#/regulator` : null
}

function plateFor(c: CardCertificate, plates: RegulatedPlate[]): RegulatedPlate | null {
  return plates.find((p) => normTd(p.regulatorTrustDomain) === normTd(c.regulatorTrustDomain)
    && (p.jurisdiction || null) === (c.jurisdiction || null) && (p.domain || null) === (c.domain || null)
    && (p.expiresAt || null) === (c.expiresAt || null)) || null
}

/** Every action that can be regulated, the known ones first in their order, then any the card names that this list does not know. */
export function regulationLines(card: unknown, certificates: CardCertificate[], plates: RegulatedPlate[], now: number = Date.now(),
                                catalogue?: unknown): RegulationLine[] {
  const compliance = (card as any)?.compliance || {}
  const declaredMap: Record<string, any> = compliance?.jurisdiction_profile?.regulated_actions && typeof compliance.jurisdiction_profile.regulated_actions === 'object'
    ? compliance.jurisdiction_profile.regulated_actions : {}
  const auths: any[] = Array.isArray(compliance?.regulatory_authorizations) ? compliance.regulatory_authorizations : []
  const live = certificates.filter((c) => {
    const end = Date.parse(c.expiresAt || '')
    return Number.isFinite(end) && end > now
  })

  const regulators = cardRegulators(card)
  const order: RegulatedAction[] = regulatedActions(catalogue)
  const known = new Set(order.map((a) => a.action))
  const extra = (a: unknown) => {
    const s = str(a)
    if (s && !known.has(s)) { known.add(s); order.push({ action: s, label: s, displayOnly: false }) }
  }
  Object.keys(declaredMap).sort().forEach(extra)
  live.forEach((c) => c.permittedActions.forEach(extra))
  auths.forEach((a) => extra(a?.action))

  return order.map((a) => {
    const d = declaredMap[a.action]
    const declared: Declared | null = d && typeof d === 'object'
      ? { authority: str(d.authority), mode: str(d.mode) || 'shadow', scope: str(d.scope), authorityFrame: str(d.authority_frame) }
      : null
    const holdings: Holding[] = live.filter((c) => c.permittedActions.includes(a.action)).map((c) => {
      const p = plateFor(c, plates)
      const said = regulators.find((r) => r.trustDomain === normTd(c.regulatorTrustDomain))
      return {
        // the name a verified certificate earned first, then what the card's registry says (0.8), then the certificate's own
        authority: (p && str(p.authority)) || said?.regulator || c.regulator || c.regulatorTrustDomain || '',
        regulatorTrustDomain: c.regulatorTrustDomain || '',
        jurisdiction: c.jurisdiction, domain: c.domain, expiresAt: c.expiresAt,
        // any of the three says demonstration: the frame is drawn (a mark is never taken away)
        demonstration: c.demonstration || !!p?.demonstration || !!said?.demonstration,
        verified: !!p,
        page: regulatorPage(c.regulatorTrustDomain, said?.consoleUrl),
      }
    })
    const recorded = auths.filter((x) => x && x.action === a.action)
    const state: LineState = holdings.some((x) => !x.demonstration) ? 'held'
      : holdings.length ? 'held_demonstration'
      : recorded.length ? 'recorded' : 'none'
    return { action: a.action, label: a.label, i18nKey: a.i18nKey || null, displayOnly: a.displayOnly, declared, holdings, recorded, state }
  })
}
