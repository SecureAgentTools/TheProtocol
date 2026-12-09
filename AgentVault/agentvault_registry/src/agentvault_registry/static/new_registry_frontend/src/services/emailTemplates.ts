/**
 * The template the email studio opens on (V0681 80-F5): a welcoming mail, never the first name in the list (that was "account anonymized").
 * The address check a new member receives first, else an invitation, else the first template that is not a partial, else the first.
 */
const WELCOMING = ['verification', 'beta_invite', 'org_invitation', 'fiat_anonymous_welcome']

export function firstEmailTemplate(names: string[]): string {
  const list = Array.isArray(names) ? names : []
  return WELCOMING.find((n) => list.includes(n)) || list.find((n) => !n.startsWith('_')) || list[0] || ''
}
