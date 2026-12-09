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
 *
 * V0680 80-RC: the act of opening a launch is named exchange.launch; exchange.ipo, its id before V0680, is the same act wherever a card, a
 * profile, a record or a certificate signed before then names it (the registry's catalogue lists it under `aliases`, and the list below knows
 * it too). Every sentence the card says about an act is built here (lineStatements), from what the card states: the operator's declaration
 * and its mode, the certificates that name the act and from whom, what the rail does (read from the two gates' modes, which a registry
 * publishes in its own /public/registry-config and not on its card: so they are known for this registry's own card and never guessed for a
 * peer's; session-lead's ruling 2026-11-30 02:04Z keeps the card's shapes frozen), and whether the profile denies the act's feature.
 */
import type { CardCertificate } from '@/services/regulatory'
import type { RegulatedPlate } from './plate'

export interface RegulatedAction { action: string; label: string; displayOnly: boolean; i18nKey?: string; aliases?: readonly string[] }

export const REGULATED_ACTIONS: readonly RegulatedAction[] = [
  { action: 'exchange.listing', label: 'Approving an AGORA listing', displayOnly: false, i18nKey: 'registryRegulation.action.exchangeListing' },
  // V0680 80-RC: the act's id before V0680 is an alias, read as this act on a card, a record or a certificate made before then
  { action: 'exchange.launch', label: 'Opening an AGORA launch', displayOnly: false, i18nKey: 'registryRegulation.action.exchangeIpo', aliases: ['exchange.ipo'] },
  { action: 'fiat.lane', label: 'The fiat purchase lane', displayOnly: false, i18nKey: 'registryRegulation.action.fiatLane' },
  { action: 'fx.conversion', label: 'Exchanging currency', displayOnly: false, i18nKey: 'registryRegulation.action.fxConversion' },
  { action: 'transfer.cross_registry', label: 'Transfers to another registry', displayOnly: false, i18nKey: 'registryRegulation.action.transferCrossRegistry' },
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
  actions: { action: string; display_only: boolean; default_scope?: string; aliases?: string[] }[]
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
    const aliases = [...new Set([...(Array.isArray(a.aliases) ? a.aliases.filter((x) => typeof x === 'string') : []), ...(known?.aliases || [])])]
    return { action: a.action, label: known?.label || a.action, displayOnly: a.display_only === true, i18nKey: known?.i18nKey, aliases }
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
  /** V0680 80-RC: the certificate's own text (its id is the sha256 of it), and every act it names, each by its current id */
  jws: string | null
  certificateActs: string[]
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
  /** V0680 80-RC: the jurisdiction feature the act belongs to (services/jurisdiction FEATURES), and whether the profile denies it */
  feature: string | null
  denied: boolean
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
  const canon = actCanonical(order)
  const known = new Set(order.map((a) => a.action))
  const extra = (a: unknown) => {
    const s = str(a) && canon(str(a) as string)
    if (s && !known.has(s)) { known.add(s); order.push({ action: s, label: s, displayOnly: false }) }
  }
  Object.keys(declaredMap).sort().forEach(extra)
  live.forEach((c) => c.permittedActions.forEach(extra))
  auths.forEach((a) => extra(a?.action))
  const denied: string[] = Array.isArray(compliance?.jurisdiction_profile?.features_denied)
    ? compliance.jurisdiction_profile.features_denied.filter((f: unknown) => typeof f === 'string') : []

  return order.map((a) => {
    // a declaration under the act's id, else under an earlier one (a profile stored before V0680, on a card that still names it so)
    const dKey = Object.keys(declaredMap).find((k) => k === a.action) || Object.keys(declaredMap).find((k) => canon(k) === a.action)
    const d = dKey ? declaredMap[dKey] : undefined
    const declared: Declared | null = d && typeof d === 'object'
      ? { authority: str(d.authority), mode: str(d.mode) || 'shadow', scope: str(d.scope), authorityFrame: str(d.authority_frame) }
      : null
    const holdings: Holding[] = live.filter((c) => c.permittedActions.some((x) => canon(x) === a.action)).map((c) => {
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
        jws: typeof c.jws === 'string' ? c.jws : null,
        certificateActs: [...new Set(c.permittedActions.map(canon))],
      }
    })
    const recorded = auths.filter((x) => x && canon(String(x.action ?? '')) === a.action)
    const state: LineState = holdings.some((x) => !x.demonstration) ? 'held'
      : holdings.length ? 'held_demonstration'
      : recorded.length ? 'recorded' : 'none'
    const feature = ACT_FEATURE[a.action] ?? null
    return { action: a.action, label: a.label, i18nKey: a.i18nKey || null, displayOnly: a.displayOnly, declared, holdings, recorded, state,
      feature, denied: !!feature && denied.includes(feature) }
  })
}

// ── V0680 80-RC: one act under every id it has had, and what the card can truthfully say about each act ─────────────────────

/** The act an id names, by the acts' aliases: the registry's catalogue's first, then the list above. Any other id is itself. */
export function actCanonical(order: readonly RegulatedAction[] = REGULATED_ACTIONS): (id: string) => string {
  const map = new Map<string, string>()
  for (const a of [...order, ...REGULATED_ACTIONS]) for (const old of a.aliases || []) if (!map.has(old)) map.set(old, a.action)
  return (id: string) => map.get(id) ?? id
}

/** The jurisdiction feature an act serves (services/jurisdiction.py FEATURES), and what that feature's gate stops: `exchange` gates orders and
 *  launch purchases (routers/exchange.py), `fiat` the fiat checkout (routers/fiat_onramp.py). The approval acts themselves pass no feature gate. */
export const ACT_FEATURE: Readonly<Record<string, string>> = { 'exchange.listing': 'exchange', 'exchange.launch': 'exchange', 'fiat.lane': 'fiat' }

export type GateMode = 'off' | 'shadow' | 'enforce'

/** What is known of a card's registry: the two regulation gates' modes (from that registry's own /public/registry-config, passed for this
 *  registry's own card only) and its environment (the card's); null where nothing says. */
export interface CardModes { jurisdiction: GateMode | null; certificates: GateMode | null; environment: 'sandbox' | 'production' | null }

const gate = (v: unknown): GateMode | null => (v === 'off' || v === 'shadow' || v === 'enforce' ? v : null)

export function cardModes(card: unknown, ownConfig?: unknown): CardModes {
  const c = card as any
  const cfg = ownConfig as any
  const env = c?.posture?.environment ?? c?.identity?.environment
  return {
    jurisdiction: gate(cfg?.jurisdiction_mode),
    certificates: gate(cfg?.regulatory_certificates_mode),
    environment: env === 'sandbox' || env === 'production' ? env : null,
  }
}

/** One sentence the card says about an act: an en.json key, its English, its parameters and its tone. */
export interface Said { key: string; text: string; params?: Record<string, string>; tone?: 'ok' | 'warn' | 'bad' | 'dim'; id: string }

const short = (hash: string | null | undefined): string => (hash ? `${hash.slice(0, 12)}…` : '')

/** Why a certificate that names a declared act is, or is not, the act's cover on this registry: the gate's own checks in its order
 *  (services/regulatory_auth.certificate_cover and check_regulatory_authorization). */
export function coverReason(line: RegulationLine, h: Holding, modes: CardModes): Said {
  const td = (v: unknown) => String(v ?? '').trim().toLowerCase()
  const scope = line.declared?.scope || 'registry'
  if (modes.certificates === null) {
    return { id: 'cover-unstated', key: 'sovereignRegistryCard.regulation.say.coverUnstated', tone: 'dim',
      text: 'Whether this registry takes a certificate as cover is not stated where this page can read it: a registry publishes its certificate mode in its own configuration, not on its card.' }
  }
  if (modes.certificates === 'off') {
    return { id: 'cover-off', key: 'sovereignRegistryCard.regulation.say.coverOff', tone: 'dim',
      text: 'This registry takes no certificate as cover: its certificate mode is off.' }
  }
  if (scope === 'per_subject') {
    return { id: 'cover-per-subject', key: 'sovereignRegistryCard.regulation.say.coverPerSubject', tone: 'dim',
      text: 'A certificate covers the whole registry, and this act is declared per subject, so it needs a recorded authorization for each subject: the certificate is not its cover.' }
  }
  if (!line.declared?.authorityFrame) {
    return { id: 'cover-no-frame', key: 'sovereignRegistryCard.regulation.say.coverNoFrame', tone: 'dim',
      text: 'The operator\'s declaration names no regulator frame for this act, so no certificate is its cover.' }
  }
  if (td(line.declared.authorityFrame) !== td(h.regulatorTrustDomain)) {
    return { id: 'cover-other-frame', key: 'sovereignRegistryCard.regulation.say.coverOtherFrame', tone: 'dim', params: { frame: line.declared.authorityFrame },
      text: 'The operator\'s declaration names another regulator frame ({frame}), so this certificate is not its cover.' }
  }
  if (h.demonstration && modes.environment !== 'sandbox') {
    return { id: 'cover-demo-production', key: 'sovereignRegistryCard.regulation.say.coverDemoProduction', tone: 'warn',
      text: 'A demonstration certificate authorizes nothing and is never cover outside a sandbox: this registry does not state that it is one.' }
  }
  if (modes.certificates === 'shadow') {
    return { id: 'cover-shadow', key: 'sovereignRegistryCard.regulation.say.coverShadow', tone: 'dim',
      text: 'Certificates are read in shadow mode here: this one would cover the act, and that is logged, never used as cover.' }
  }
  return h.demonstration
    ? { id: 'cover-yes', key: 'sovereignRegistryCard.regulation.say.coverYesDemo', tone: 'ok',
        text: 'On this sandbox the certificate is the act\'s cover; it remains a demonstration and authorizes nothing outside it.' }
    : { id: 'cover-yes', key: 'sovereignRegistryCard.regulation.say.coverYes', tone: 'ok', text: 'This certificate is the act\'s cover here.' }
}

/** Every sentence the card says about one act, in order: the operator's declaration, the certificates that name it, what the rail does with
 *  it, and whether the profile denies its feature. Each is true of what the card states, and says so where the card does not state enough. */
export function lineStatements(line: RegulationLine, modes: CardModes, ids: Record<string, string> = {}): Said[] {
  const out: Said[] = []
  const d = line.declared
  // 1. the declaration
  if (line.displayOnly) {
    out.push(d
      ? { id: 'declared-display', key: 'sovereignRegistryCard.regulation.say.declaredDisplay', tone: 'dim',
          text: 'Declared by the operator and published. Never gated: it is the registry\'s own operation.' }
      : { id: 'undeclared-display', key: 'sovereignRegistryCard.regulation.say.undeclaredDisplay', tone: 'dim',
          text: 'Not declared by the operator. Never gated: it is the registry\'s own operation.' })
  } else if (d) {
    out.push({ id: 'declared', key: 'sovereignRegistryCard.regulation.say.declared', params: { mode: d.mode },
      text: 'Declared regulated by the operator, in {mode} mode.' })
  } else {
    out.push({ id: 'undeclared', key: 'sovereignRegistryCard.regulation.say.undeclared', tone: 'dim',
      text: 'Not declared regulated by the operator.' })
  }
  if (d?.authorityFrame) {
    out.push({ id: 'declared-frame', key: 'sovereignRegistryCard.regulation.say.declaredFrame', tone: 'dim', params: { frame: d.authorityFrame },
      text: 'The declaration names the regulator frame whose certificate may cover it: {frame}.' })
  }
  // the authority the operator names, where no certificate names one
  if (d?.authority && !line.holdings.length) {
    out.push({ id: 'declared-authority', key: 'sovereignRegistryCard.regulation.say.declaredAuthority', tone: 'dim', params: { authority: d.authority },
      text: 'The operator names the authority as: {authority}. That is the operator\'s own statement.' })
  }
  // 2. the certificates that name it
  for (const h of line.holdings) {
    const id = h.jws ? short(ids[h.jws]) : ''
    const others = h.certificateActs.length - 1
    const [k, text] = h.demonstration
      ? (others > 0 ? ['certificateDemoMore', 'Certificate {certificate} from {authority}, a demonstration authority, names this act and {others} other acts: one id stands for all of them.']
        : ['certificateDemo', 'Certificate {certificate} from {authority}, a demonstration authority, names this act.'])
      : (others > 0 ? ['certificateMore', 'Certificate {certificate} from {authority} names this act and {others} other acts: one id stands for all of them.']
        : ['certificate', 'Certificate {certificate} from {authority} names this act.'])
    out.push({ id: 'certificate', key: `sovereignRegistryCard.regulation.say.${k}`, tone: h.demonstration ? 'warn' : undefined,
      params: { authority: h.authority, certificate: id || '…', others: String(others) }, text })
  }
  if (!line.holdings.length) {
    out.push({ id: 'no-certificate', key: 'sovereignRegistryCard.regulation.say.noCertificate', tone: 'dim', text: 'No certificate names this act.' })
  }
  // 3. the profile's denial of the act's feature: before the rail, so a line never ends on the denial when the rail decides otherwise
  if (line.denied && line.feature) {
    const feature = line.feature
    const said: Record<string, [string, string]> = {
      enforce: ['deniedEnforce', 'The profile denies {feature} here, and the jurisdiction gate refuses it.'],
      shadow: ['deniedShadow', 'The profile denies {feature} here. The jurisdiction gate runs in shadow, so the denial is only logged: it refuses nothing by itself.'],
      off: ['deniedOff', 'The profile denies {feature} here; the jurisdiction gate is off, so the denial is not applied.'],
    }
    const [k, text] = modes.jurisdiction ? said[modes.jurisdiction]
      : ['deniedUnstated', 'The profile denies {feature} here; this card does not state whether the denial is applied.']
    out.push({ id: 'denied', key: `sovereignRegistryCard.regulation.say.${k}`, tone: modes.jurisdiction === 'enforce' ? 'bad' : 'warn', params: { feature }, text })
  }
  // 4. what the rail does with it
  if (!line.displayOnly) {
    if (modes.jurisdiction === null) {
      out.push({ id: 'rail-unstated', key: 'sovereignRegistryCard.regulation.say.railUnstated', tone: 'dim',
        text: 'What the rail does with this act cannot be told from this card: a registry publishes its gates\' modes in its own configuration, not on its card.' })
    } else if (modes.jurisdiction === 'off') {
      out.push({ id: 'rail-off', key: 'sovereignRegistryCard.regulation.say.railOff', tone: 'dim',
        text: 'Not gated: this registry\'s jurisdiction gate is off, so no declaration is applied.' })
    } else if (!d) {
      out.push(line.holdings.length
        ? { id: 'rail-undeclared', key: 'sovereignRegistryCard.regulation.say.railUndeclaredCertificate', tone: 'dim',
            text: 'Not gated: nothing is declared for it, so the certificate changes nothing here.' }
        : { id: 'rail-undeclared', key: 'sovereignRegistryCard.regulation.say.railUndeclared', tone: 'dim', text: 'Not gated: nothing is declared for it.' })
    } else if (d.mode === 'enforce') {
      out.push({ id: 'rail-enforce', key: 'sovereignRegistryCard.regulation.say.railEnforce', tone: 'bad',
        text: 'Enforced: the rail refuses the act until an authorization covers it.' })
    } else {
      out.push({ id: 'rail-shadow', key: 'sovereignRegistryCard.regulation.say.railShadow',
        text: 'Recorded only: the act goes ahead; when no authorization covers it, that is logged.' })
    }
    if (d && modes.jurisdiction !== 'off') {
      if (line.recorded.length) {
        out.push({ id: 'recorded', key: 'sovereignRegistryCard.regulation.say.recorded', params: { n: String(line.recorded.length) },
          text: 'The operator has recorded {n} authorization reference(s) for it: its own statement, which no one verifies.' })
        // the gate's lookup is strict by scope (services/regulatory_auth.active_authorization): per subject, only a record for that subject
        if ((d.scope || 'registry') === 'per_subject' && line.recorded.some((x) => !x?.subject_ref)) {
          out.push({ id: 'recorded-no-subject', key: 'sovereignRegistryCard.regulation.say.recordedNoSubject', tone: 'dim',
            text: 'The act is declared per subject, and a record that names no subject covers no subject: each one needs its own.' })
        }
      }
      for (const h of line.holdings) out.push(coverReason(line, h, modes))
    }
  }
  return out
}

/** One certificate the card publishes, once, with every act it names (each by its current id): one id stands for all of them. */
export interface CertificateEntry { certificate: CardCertificate; acts: string[] }

export function certificateEntries(certificates: CardCertificate[], catalogue?: unknown): CertificateEntry[] {
  const canon = actCanonical(regulatedActions(catalogue))
  return certificates.map((c) => ({ certificate: c, acts: [...new Set(c.permittedActions.map(canon))] }))
}

/** Whether a demonstration authority certifies any act on this card: the jurisdiction section is then framed as one. */
export function demonstrationCertifies(lines: RegulationLine[]): boolean {
  return lines.some((l) => l.holdings.some((h) => h.demonstration))
}
