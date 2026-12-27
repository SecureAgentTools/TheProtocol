/**
 * V0689 89-OC: the cards the registry sends beside a page or a live line: the card a step's line answers, posted long before the lines
 * that are loaded. They are not lines of the page: paging, the NEW line and the catch-up look at the page's own lines only. The thread
 * draws such a card where its step is (./threads.ts).
 */
import { isStepLine, type ThreadMsg } from './threads'

const rev = (m: any) => Number(m?.card_rev) || 0

/** The held cards and the ones that came in, by id; of two copies the later card_rev stays. The held array when nothing changed. */
export function takeBeside(held: any[], incoming: any[] | null | undefined): any[] {
  let out = held
  for (const c of incoming || []) {
    if (!c?.id) continue
    const i = out.findIndex((x) => x.id === c.id)
    if (i >= 0 && rev(out[i]) >= rev(c)) continue
    if (out === held) out = [...held]
    if (i >= 0) out[i] = c
    else out.push(c)
  }
  return out
}

/** The lines to draw: the page's, and the cards beside it that the page does not hold itself, each marked `aside`. */
export function withBeside(page: any[], beside: any[], messages: any[]): any[] {
  if (!beside.length) return page
  const held = new Set(messages.map((m) => m.id))
  const extra = beside.filter((c) => !held.has(c.id)).map((c) => ({ ...c, aside: true }))
  return extra.length ? [...extra, ...page].sort((a, b) => Number(a.seq) - Number(b.seq)) : page
}

/** A step's line whose card is nowhere here (the long poll carries none): a catch-up read brings it. */
export function lacksCard(m: ThreadMsg, messages: any[], beside: any[]): boolean {
  return isStepLine(m) && !messages.some((x) => x.id === m.reply_to) && !beside.some((x) => x.id === m.reply_to)
}

/** A step's line is not drawn: what looks for its seq (a jump, a mention in view) looks for its card's. */
export function cardSeqs(messages: any[], drawn: any[]): Map<number, number> {
  const byId = new Map(drawn.map((m) => [m.id, m]))
  const out = new Map<number, number>()
  for (const m of messages) {
    const card = isStepLine(m) ? byId.get(m.reply_to) : undefined
    if (card?.card) out.set(Number(m.seq), Number(card.seq))
  }
  return out
}
