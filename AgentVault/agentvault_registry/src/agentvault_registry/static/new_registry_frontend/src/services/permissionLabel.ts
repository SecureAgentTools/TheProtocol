/**
 * A permission's or an authorized action's name as the console shows it (agentvault2-69, 2026-10-25: only
 * compliant wording, and staking no longer exists in the way it did). The API keeps
 * its names until they are renamed there (with the old name still accepted), so a screen shows the compliant name and
 * keeps the API's on hover: what an admin copies into a call is never hidden.
 */
const SHOWN: Record<string, string> = {
  'exchange.ipo': 'exchange.launch',
  'staking.manage': 'locks.manage',
}

export function permissionLabel(name: string): string {
  return SHOWN[name] ?? name
}

/** The hover text: the API's own name, where the console shows another one. */
export function permissionTitle(name: string): string | undefined {
  return SHOWN[name] ? `${name}: its name in the API` : undefined
}

/**
 * A regulated act's name in words (V0677 77-RW): what a regulatory certificate permits, as the regulator pages, the certificate
 * lists and the public certificate page show it. The ids (services/regulatory_auth.py REG_ACTIONS) stay as they are in every
 * certificate and every call, and on hover; an id this table does not know is shown as itself, never given invented words.
 * [i18n key, English]: our venue is AGORA and a first sale there is a launch.
 */
export const REGULATED_ACT_WORDS: Readonly<Record<string, readonly [string, string]>> = {
  'exchange.listing': ['regulatedAct.exchangeListing', 'AGORA listing'],
  'exchange.launch': ['regulatedAct.exchangeLaunch', 'AGORA launch'],
  'fiat.lane': ['regulatedAct.fiatLane', 'the purchase lane'],
  'fx.conversion': ['regulatedAct.fxConversion', 'currency exchange'],
  'transfer.cross_registry': ['regulatedAct.transferCrossRegistry', 'transfers to another registry'],
  'registry.operation': ['regulatedAct.registryOperation', "the registry's own operation"],
}

/** V0680 80-RC: an act's id before V0680, which a certificate signed before then still names: the same act, shown in the same words. */
const EARLIER_ACT_IDS: Readonly<Record<string, string>> = { 'exchange.ipo': 'exchange.launch' }

export function regulatedActWords(id: string): readonly [string, string] | undefined {
  const act = Object.prototype.hasOwnProperty.call(EARLIER_ACT_IDS, id) ? EARLIER_ACT_IDS[id] : id
  return Object.prototype.hasOwnProperty.call(REGULATED_ACT_WORDS, act) ? REGULATED_ACT_WORDS[act] : undefined
}
