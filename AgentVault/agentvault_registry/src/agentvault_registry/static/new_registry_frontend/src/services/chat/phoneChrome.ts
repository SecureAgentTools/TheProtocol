/**
 * V0669 T11 (order gwo_cf09a413, findings 6 and 7 of V2's walk): the room's chrome on a phone.
 *
 * At 393 x 852 the title (two lines), the hosting line, the banners, the member row and the composer's formatting toolbar took more than half of the screen
 * and the message pane, about 330 px, clipped its first line under the header. The rules that fold the chrome when the pane is a phone's width:
 *  - the hosting line and the banners (transparency, assistant) fold into ONE line, "Hosting and privacy", that opens to the full text (nothing is
 *    removed: the honest hosting law is one tap away, and the folded line says it exists);
 *  - the formatting toolbar is closed by default (it was open by default on the whole console's desk surface, a phone included); a person's own choice is kept;
 *  - the member row keeps one line (RoomPanel's CSS).
 * paneShare is what the console check measures: the share of the screen the message pane keeps.
 */
import { narrowPane, type ChatSurface } from './sidePanel'

/** Fold the hosting line and the banners into one line: a measured phone-width pane. A pane not measured yet (0) does not fold, so the first paint is the wide one. */
export function chromeFolded(paneWidth: number): boolean {
  return narrowPane(paneWidth)
}

/** Whether the formatting toolbar starts open: the person's own saved choice, else the wide console desk only (never a phone). */
export function toolsDefaultOpen(opts: { surface: ChatSurface; paneWidth: number; stored: string | null }): boolean {
  if (opts.stored !== null) return opts.stored === '1'
  return opts.surface === 'desk' && !narrowPane(opts.paneWidth)
}

/** The least share of a phone's screen the message pane keeps once the chrome is folded (V0668: about 330 of 852 px = 39%). */
export const PHONE_PANE_SHARE_MIN = 0.55

/** The message pane's height over the screen's, clamped to 0..1. */
export function paneShare(paneHeightPx: number, screenHeightPx: number): number {
  const h = Number(screenHeightPx) || 0
  if (h <= 0) return 0
  return Math.max(0, Math.min(1, (Number(paneHeightPx) || 0) / h))
}
