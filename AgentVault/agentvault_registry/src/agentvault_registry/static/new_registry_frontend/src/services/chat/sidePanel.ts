/**
 * V0652 (ad) (order gwo_e5e9ad061d6e5be9605a3067): an organization room's side panel on a wide screen, pure. It shows
 * on the console's chat (the /ourchat mount; Pocket keeps its own layout) in an organization's room, once the thread
 * pane is wide enough for the panel AND a column no narrower than V0651's (760 px): the width is measured from the pane
 * itself, never guessed from the window, because the console's sidebar and the conversation list take their own share.
 * Each section's fold is kept per person on this device.
 */
export type SideSection = 'approvals' | 'sessions' | 'board' | 'live' | 'present' | 'agentstatus' | 'mentions' | 'room'
export const SIDE_SECTIONS: readonly SideSection[] = ['approvals', 'sessions', 'board', 'live', 'present', 'agentstatus', 'mentions', 'room']   // V0662: agentstatus: agent status in a room, the session board (operators); V0692: sessions: the viewer's own agents'

/** V0651's message column: the panel never makes the column narrower than it was. */
export const COLUMN_KEEP_PX = 760
/** The panel's own width, and the space between the column and the panel. */
export const SIDE_PANEL_PX = 300
export const SIDE_GUTTER_PX = 24
/** The thread pane's width from which the side panel shows. */
export const SIDE_PANEL_MIN_PX = COLUMN_KEEP_PX + SIDE_PANEL_PX + SIDE_GUTTER_PX

export type ChatSurface = 'desk' | 'pocket'
/** Which mount the thread is on: the console's /ourchat, or Pocket's /pocket/ourchat (same rule as useOurChatBase). */
export function chatSurfaceFor(base: string): ChatSurface {
  return String(base || '').startsWith('/pocket') ? 'pocket' : 'desk'
}

export function showSidePanel(paneWidth: number, kind: string | null | undefined, orgId: string | null | undefined,
                              surface: ChatSurface, ownSessionsDm = false): boolean {
  // V0670 70-C6 (his report, the work room 2026-11-21): a cross-frame room has the panel too, hosted here or a copy
  // V0692 92-SP3: a direct message with an agent of one's own that reports sessions has it, with that section only
  return surface === 'desk' && ((kind === 'org' && !!orgId) || kind === 'room' || (kind === 'dm' && ownSessionsDm))
    && Number(paneWidth) >= SIDE_PANEL_MIN_PX
}

/** V0652 (aj): under this width (a phone) the composer's speaker chip drops its "as" and tightens, so the message field
 *  keeps room for its one-line placeholder (at 393 px the chip took 85 px and the placeholder wrapped). */
export const NARROW_PANE_PX = 480
/** A pane measured (0 = not yet) and narrower than NARROW_PANE_PX. */
export function narrowPane(paneWidth: number): boolean {
  const w = Number(paneWidth) || 0
  return w > 0 && w < NARROW_PANE_PX
}

const KEY_V1 = (viewer: string) => `ourchat.side.v1.${viewer || 'anon'}`
const KEY = (viewer: string) => `ourchat.side.v2.${viewer || 'anon'}`

function readJson(key: string): Record<string, unknown> | null {
  try {
    const raw = JSON.parse(localStorage.getItem(key) || 'null')
    return raw && typeof raw === 'object' ? raw : null
  } catch { return null }   /* a value nobody can read is no state */
}

/**
 * The sections' fold state for this person: every section open until they fold it, except the status board.
 * V0657 (h) (the Commander, seq 1439: on a desktop a board with text pushed the sessions off the side panel): the board
 * starts folded to its first line and opens on demand; opened, it stays open for that person. The v1 state (every
 * section open by default) carries the other sections over; the board's fold is read from v2 alone, so everyone starts
 * with it folded once.
 */
export function sidePanelOpen(viewer: string): Record<SideSection, boolean> {
  const out = Object.fromEntries(SIDE_SECTIONS.map((s) => [s, s !== 'board'])) as Record<SideSection, boolean>
  const v2 = readJson(KEY(viewer))
  const raw = v2 || readJson(KEY_V1(viewer))
  if (raw) for (const s of SIDE_SECTIONS) if (s !== 'board') out[s] = raw[s] !== false
  out.board = v2?.board === true
  return out
}

export function saveSidePanelOpen(viewer: string, state: Partial<Record<SideSection, boolean>>): void {
  const out: Record<string, boolean> = {}
  for (const s of SIDE_SECTIONS) out[s] = s === 'board' ? state[s] === true : state[s] !== false
  try { localStorage.setItem(KEY(viewer), JSON.stringify(out)) } catch { /* full or blocked */ }
}

/* The whole side folded to its edge (one icon per section), per person on this device. It is open until that person folds it,
   also after the update that brought the edge. As the conversation list's fold (listFold.ts) it is read and kept for a KNOWN
   viewer only, so another person's choice never moves this one's thread while the viewer is still loading. */
const KEY_FOLDED = (viewer: string) => `ourchat.side.folded.v1.${viewer}`
export function sidePanelFolded(viewer: string): boolean {
  if (!viewer) return false
  try { return localStorage.getItem(KEY_FOLDED(viewer)) === '1' } catch { return false }
}
export function saveSidePanelFolded(viewer: string, folded: boolean): void {
  if (!viewer) return
  try { localStorage.setItem(KEY_FOLDED(viewer), folded ? '1' : '0') } catch { /* full or blocked */ }
}

/** The board's first line as plain text (no heading, list, emphasis or link syntax): what a folded board shows. */
export function boardFirstLine(text: string | null | undefined): string {
  const plain = (l: string) => l.replace(/^\s*(?:#{1,6}|>|[-*+]|\d+\.)\s+/, '').replace(/\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/[*_`~]+/g, '').trim()
  return String(text || '').split('\n').map(plain).find(Boolean) || ''
}
