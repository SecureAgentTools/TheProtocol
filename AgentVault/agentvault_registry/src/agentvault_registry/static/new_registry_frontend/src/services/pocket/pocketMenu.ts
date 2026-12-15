// V0685 85-PM: Pocket's menu, Basic and Custom (design: sessionlogs2026/handins_v0684/84-PM_POCKET_MENU_DESIGN.md, sections 4 to 7).
//
// ONE list of modules drives the tab bar, the Menu's "Go to" list, the search and the editor, so a capability cannot end up with two
// homes or none. Home is always first, Needs you second and Menu last; between them are two places the person chooses (Basic puts Chat
// in the first and leaves the second empty). A module on the bar leaves "Go to" and returns to it when it leaves the bar.
//
// The saved choice stores the PLACES themselves ({ v: 1, places: [...] }), not a preset's name, so a later change to a preset never
// moves someone's tabs. Nothing here is authority: the choice decides what a person sees first, never what anything may do.

export const MENU_PREF_KEY = 'pocket.menu' as const
/** The format number the saved choice carries. A choice of any other number is not read (it falls back to Basic, and the app says so once). */
export const MENU_FORMAT = 1

export type PlaceId = 'chat' | 'market' | 'work' | 'agents' | 'orgs' | 'governance' | 'desk'
export type ModuleId = 'home' | 'needs' | PlaceId | 'menu'

export interface PocketModule {
  id: ModuleId
  /** where the tab or the row opens */
  path: string
  icon: string
  /** the word on the tab, the page title and the Menu row: one word, the same in all three */
  labelKey: string
  label: string
  /** the Menu's row and the editor's list say it in full where the bar's one short word is not enough (Orgs on the bar, Organizations in the Menu) */
  menuLabelKey?: string
  menuLabel?: string
  /** the Menu row's second line */
  detailKey?: string
  detail?: string
  /** home, needs and menu never move; the rest may sit on the bar */
  place: boolean
  /** shown only where the registry offers it (the desk) */
  offeredBy?: 'desk'
}

export const MODULES: readonly PocketModule[] = [
  { id: 'home', path: '/pocket/home', icon: 'mdi:home', labelKey: 'pocket.tabs.home', label: 'Home', place: false },
  { id: 'needs', path: '/pocket/needs-you', icon: 'mdi:clipboard-check-multiple-outline', labelKey: 'pocket.tabs.needsYou', label: 'Needs you', place: false },
  { id: 'chat', path: '/pocket/ourchat', icon: 'mdi:chat', labelKey: 'pocket.tabs.chat', label: 'Chat', detailKey: 'pocket.menu.chatDetail', detail: 'threads, rooms, requests', place: true },
  { id: 'market', path: '/pocket/trade', icon: 'mdi:chart-line', labelKey: 'pocket.tabs.market', label: 'Market', detailKey: 'pocket.menu.marketDetail', detail: 'tickers, watchlist', place: true },
  { id: 'work', path: '/pocket/payments', icon: 'mdi:briefcase', labelKey: 'pocket.tabs.work', label: 'Work', detailKey: 'pocket.menu.workDetail', detail: 'find work, your work', place: true },
  { id: 'agents', path: '/pocket/agents', icon: 'mdi:robot', labelKey: 'pocket.tabs.agents', label: 'Agents', detailKey: 'pocket.menu.agentsDetail', detail: 'yours, discover', place: true },
  { id: 'orgs', path: '/pocket/orgs', icon: 'mdi:office-building', labelKey: 'pocket.tabs.orgs', label: 'Orgs', menuLabelKey: 'pocket.orgs.title', menuLabel: 'Organizations', detailKey: 'pocket.menu.orgsDetail', detail: 'room, treasury', place: true },
  { id: 'governance', path: '/pocket/governance', icon: 'mdi:gavel', labelKey: 'pocket.tabs.governance', label: 'Governance', detailKey: 'pocket.menu.governanceDetail', detail: 'proposals, voting', place: true },
  { id: 'desk', path: '/desk', icon: 'mdi:view-dashboard-variant-outline', labelKey: 'pocket.tabs.desk', label: 'Desk', detailKey: 'pocket.menu.deskDetail', detail: 'your panes', place: true, offeredBy: 'desk' },
  { id: 'menu', path: '/pocket/menu', icon: 'mdi:menu', labelKey: 'pocket.tabs.menu', label: 'Menu', place: false },
]

const BY_ID: Record<string, PocketModule> = Object.fromEntries(MODULES.map((m) => [m.id, m]))
export function moduleOf(id: string): PocketModule | undefined { return BY_ID[id] }

/** What the registry offers: the desk only where it serves one. */
export interface Offered { desk: boolean }
export const OFFERED_ALL: Offered = { desk: true }

export function isOffered(m: PocketModule, offered: Offered): boolean {
  return m.offeredBy ? !!offered[m.offeredBy] : true
}

export type Places = readonly [PlaceId | null, PlaceId | null]

export interface MenuChoice { v: typeof MENU_FORMAT; places: Places }

export type PresetId = 'basic' | 'trading' | 'guild' | 'agents' | 'org'

export const PRESETS: Readonly<Record<PresetId, { labelKey: string; label: string; forKey: string; for: string; places: Places }>> = {
  basic: { labelKey: 'pocket.menu.presetBasic', label: 'Basic', forKey: 'pocket.menu.presetBasicFor', for: 'deciding and paying', places: ['chat', null] },
  trading: { labelKey: 'pocket.menu.presetTrading', label: 'Trading', forKey: 'pocket.menu.presetTradingFor', for: 'trading', places: ['market', 'chat'] },
  guild: { labelKey: 'pocket.menu.presetGuild', label: 'Guild work', forKey: 'pocket.menu.presetGuildFor', for: 'finding and handing in paid work', places: ['work', 'chat'] },
  agents: { labelKey: 'pocket.menu.presetAgents', label: 'Running agents', forKey: 'pocket.menu.presetAgentsFor', for: 'several agents to watch and steer', places: ['agents', 'chat'] },
  org: { labelKey: 'pocket.menu.presetOrg', label: 'Organization', forKey: 'pocket.menu.presetOrgFor', for: "an organization's room, treasury and members", places: ['orgs', 'chat'] },
}
export const PRESET_IDS = Object.keys(PRESETS) as PresetId[]

export const BASIC_CHOICE: MenuChoice = { v: MENU_FORMAT, places: PRESETS.basic.places }

export function choiceOfPreset(id: PresetId): MenuChoice { return { v: MENU_FORMAT, places: [...PRESETS[id].places] as unknown as Places } }

/** The preset the places equal, or null for a choice of the person's own. */
export function presetOf(places: Places): PresetId | null {
  for (const id of PRESET_IDS) {
    const p = PRESETS[id].places
    if (p[0] === places[0] && p[1] === places[1]) return id
  }
  return null
}

export function isBasic(choice: MenuChoice): boolean { return choice.places[0] === BASIC_CHOICE.places[0] && choice.places[1] === BASIC_CHOICE.places[1] }

const PLACE_IDS: readonly string[] = MODULES.filter((m) => m.place).map((m) => m.id)
const isPlaceId = (x: unknown): x is PlaceId => typeof x === 'string' && PLACE_IDS.includes(x)

export type ReadVerdict =
  | { kind: 'basic' }                                // nothing saved: Basic, and nothing to say
  | { kind: 'ok'; choice: MenuChoice }
  | { kind: 'repaired'; choice: MenuChoice; what: 'format' | 'place' }   // a saved choice the app could not use as it was: said once

/**
 * Read a saved value. Unset (null/undefined) is Basic and silent. A format number this app does not know falls back to Basic as a whole;
 * a place naming a module this registry does not offer (or one that is not a module at all, or one already taken) falls back to what Basic
 * has in that place. Never throws.
 */
export function readChoice(raw: unknown, offered: Offered = OFFERED_ALL): ReadVerdict {
  if (raw === null || raw === undefined) return { kind: 'basic' }
  if (typeof raw !== 'object' || Array.isArray(raw)) return { kind: 'repaired', choice: BASIC_CHOICE, what: 'format' }
  const o = raw as Record<string, unknown>
  if (o.v !== MENU_FORMAT || !Array.isArray(o.places) || o.places.length !== 2) return { kind: 'repaired', choice: BASIC_CHOICE, what: 'format' }
  const out: (PlaceId | null)[] = [null, null]
  let repaired = false
  for (let i = 0; i < 2; i++) {
    const v = o.places[i]
    if (v === null) { out[i] = null; continue }
    const m = isPlaceId(v) ? BY_ID[v] : undefined
    if (!m || !isOffered(m, offered) || out.includes(v as PlaceId)) {
      repaired = true
      const fallback = BASIC_CHOICE.places[i]
      out[i] = fallback !== null && !out.includes(fallback) && o.places[1 - i] !== fallback ? fallback : null
      continue
    }
    out[i] = v as PlaceId
  }
  const choice: MenuChoice = { v: MENU_FORMAT, places: [out[0], out[1]] }
  return repaired ? { kind: 'repaired', choice, what: 'place' } : { kind: 'ok', choice }
}

/** The tab bar, left to right: Home, Needs you, the places that are filled, Menu. */
export function barOf(choice: MenuChoice, offered: Offered = OFFERED_ALL): PocketModule[] {
  const placed = choice.places.filter((p): p is PlaceId => p !== null).map((p) => BY_ID[p]).filter((m) => m && isOffered(m, offered))
  return [BY_ID.home, BY_ID.needs, ...placed, BY_ID.menu]
}

/** The Menu's "Go to" list: every place that is offered and not on the bar, in the list's own order. */
export function goToOf(choice: MenuChoice, offered: Offered = OFFERED_ALL): PocketModule[] {
  return MODULES.filter((m) => m.place && isOffered(m, offered) && !choice.places.includes(m.id as PlaceId))
}

/** The places a person may still add: offered, not on the bar. */
export function addableOf(choice: MenuChoice, offered: Offered = OFFERED_ALL): PocketModule[] { return goToOf(choice, offered) }

export const isFull = (choice: MenuChoice): boolean => choice.places[0] !== null && choice.places[1] !== null

/** Add a place into the first empty spot. A full bar, a place already on it or one not offered changes nothing. */
export function addPlace(choice: MenuChoice, id: PlaceId, offered: Offered = OFFERED_ALL): MenuChoice {
  const m = BY_ID[id]
  if (!m || !m.place || !isOffered(m, offered) || choice.places.includes(id) || isFull(choice)) return choice
  const places: [PlaceId | null, PlaceId | null] = [choice.places[0], choice.places[1]]
  places[places[0] === null ? 0 : 1] = id
  return { v: MENU_FORMAT, places }
}

/** Take a place off the bar; the other keeps its tab and, with one place left, that place is the first. */
export function removePlace(choice: MenuChoice, index: 0 | 1): MenuChoice {
  const keep = choice.places[index === 0 ? 1 : 0]
  return { v: MENU_FORMAT, places: [keep, null] }
}

/** Swap the two places (the editor's up and down). */
export function swapPlaces(choice: MenuChoice): MenuChoice {
  return { v: MENU_FORMAT, places: [choice.places[1], choice.places[0]] }
}

/** The shape written to the account: the places, never the preset's name. */
export function toSaved(choice: MenuChoice): { v: number; places: (PlaceId | null)[] } {
  return { v: MENU_FORMAT, places: [choice.places[0], choice.places[1]] }
}

export function sameChoice(a: MenuChoice, b: MenuChoice): boolean { return a.places[0] === b.places[0] && a.places[1] === b.places[1] }

/**
 * Every module has exactly one home in a choice: Home, Needs you and Menu on the bar; each place on the bar or in "Go to", never both,
 * never neither. Returns the problems (empty when it holds).
 */
export function oneHomeProblems(choice: MenuChoice, offered: Offered = OFFERED_ALL): string[] {
  const bar = barOf(choice, offered).map((m) => m.id)
  const goTo = goToOf(choice, offered).map((m) => m.id)
  const problems: string[] = []
  for (const m of MODULES) {
    if (!isOffered(m, offered)) {
      if (bar.includes(m.id) || goTo.includes(m.id)) problems.push(`${m.id} is not offered but has a home`)
      continue
    }
    const n = bar.filter((x) => x === m.id).length + goTo.filter((x) => x === m.id).length
    if (n !== 1) problems.push(`${m.id} has ${n} homes`)
    if (!m.place && goTo.includes(m.id)) problems.push(`${m.id} is fixed and sits in Go to`)
  }
  if (bar[0] !== 'home' || bar[1] !== 'needs' || bar[bar.length - 1] !== 'menu') problems.push('the core moved')
  return problems
}
