/**
 * V0674 74-W29: the words the Audit access and Compliance panels printed raw, mapped to keys so they read in the person's language.
 *
 *   a grant's state    live | revoked | expired                       (services/audit_grants.state_of)
 *   a hold's kind      payment | contract | treasury_draw             (services/pack_rules HOLD_FIELD)
 *   a rule's values    regions, audit_log_days, chat_message_days,
 *                      payment_amount, contract_amount, interval_days,
 *                      label                                         (services/compliance_packs, the closed set a pack may say)
 *
 * Each is a CLOSED set on the server. A value outside it falls back to what the server sent (never a blank, never a guess), so a rule the console does not know yet is
 * shown as it is. Text a person wrote (a pack's label) is shown as written. `0` as a threshold is the checker's own "every one needs approval".
 * Pure: the translators are handed in, so the same code is held to both bundles by its test.
 */
export type Tr = (key: string, fallback: string) => string
export type TrP = (key: string, fallback: string, params: Record<string, unknown>) => string

/** A grant's state as a word: live, revoked, expired; anything else as the server sent it. */
export function grantStateLabel(state: unknown, t: Tr): string {
  const s = String(state ?? '')
  switch (s) {
    case 'live': return t('auditAccess.state.live', 'live')
    case 'revoked': return t('auditAccess.state.revoked', 'revoked')
    case 'expired': return t('auditAccess.state.expired', 'expired')
    default: return s
  }
}

/** What a hold was about: a payment, a contract, a draw on the treasury; anything else in its own words. */
export function holdKindLabel(kind: unknown, t: Tr): string {
  const k = String(kind ?? '')
  switch (k) {
    case 'payment': return t('orgCompliance.actKind.payment', 'payment')
    case 'contract': return t('orgCompliance.actKind.contract', 'contract')
    case 'treasury_draw': return t('orgCompliance.actKind.treasury_draw', 'treasury draw')
    default: return k.replace(/_/g, ' ')
  }
}

const num = (v: unknown, locale: string): string => {
  const n = typeof v === 'number' ? v : Number(v)
  return Number.isFinite(n) ? n.toLocaleString(locale, { maximumFractionDigits: 6 }) : String(v)
}

/** One rule's values as readable phrases, joined by " · ". */
export function ruleValuesText(values: Record<string, unknown>, t: Tr, tp: TrP, locale: string): string {
  const days = (v: unknown, many: [string, string], one: [string, string]): string =>
    Number(v) === 1 ? t(one[0], one[1]) : tp(many[0], many[1], { n: num(v, locale) })
  return Object.entries(values || {}).map(([k, v]) => {
    switch (k) {
      case 'payment_amount':
        return Number(v) === 0 ? t('orgCompliance.value.payment_all', 'every payment needs approval')
          : tp('orgCompliance.value.payment_amount', 'payments above {n} need approval', { n: num(v, locale) })
      case 'contract_amount':
        return Number(v) === 0 ? t('orgCompliance.value.contract_all', 'every contract needs approval')
          : tp('orgCompliance.value.contract_amount', 'contracts above {n} need approval', { n: num(v, locale) })
      case 'interval_days':
        return days(v, ['orgCompliance.value.interval_days', 'report every {n} days'], ['orgCompliance.value.interval_daysOne', 'report every day'])
      case 'audit_log_days':
        return days(v, ['orgCompliance.value.audit_log_days', 'audit log kept {n} days'], ['orgCompliance.value.audit_log_daysOne', 'audit log kept 1 day'])
      case 'chat_message_days':
        return days(v, ['orgCompliance.value.chat_message_days', 'chat messages kept {n} days'], ['orgCompliance.value.chat_message_daysOne', 'chat messages kept 1 day'])
      case 'regions': {
        const list = (Array.isArray(v) ? v : [v]).map((r) => String(r).toUpperCase()).join(', ')
        return tp('orgCompliance.value.regions', 'regions: {list}', { list })
      }
      case 'label':
        return tp('orgCompliance.value.label', 'label: {text}', { text: String(v) })
      default:
        return `${k}: ${Array.isArray(v) ? v.join(', ') : String(v)}`
    }
  }).join(' · ')
}
