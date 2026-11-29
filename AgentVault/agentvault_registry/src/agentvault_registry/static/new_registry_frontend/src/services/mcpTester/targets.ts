// V0677 77-RT: which target the MCP tester's run goes to, for the suite chosen. The server decides (POST /run refuses a misfit with the
// reason); this only picks what the page shows: the target already chosen if it fits the suite, else the configured one if it fits, else
// the first that fits, else the configured one (so the page can say why it is not offered).
import type { McpTesterTarget, McpTesterTargets } from '@/services/api/mcpTester'

export interface Offer { fits: boolean; why: string }

export function offerFor(target: McpTesterTarget | undefined, flow: string): Offer {
  if (!target) return { fits: false, why: '' }
  return target.offers?.[flow] ?? { fits: false, why: target.sandbox ? '' : target.sandbox_why }
}

export function pickTarget(answer: McpTesterTargets | null, flow: string, current: string): string {
  const list = answer?.targets ?? []
  const fits = (k: string) => offerFor(list.find((t) => t.key === k), flow).fits
  if (current && fits(current)) return current
  const dflt = answer?.default_target ?? ''
  if (dflt && fits(dflt)) return dflt
  const first = list.find((t) => offerFor(t, flow).fits)
  if (first) return first.key
  return current || dflt || (list[0]?.key ?? '')
}

/** The targets that do not fit the suite, each with its reason (the page lists them under the picker). */
export function notOffered(answer: McpTesterTargets | null, flow: string): { key: string; name: string; why: string }[] {
  return (answer?.targets ?? [])
    .map((t) => ({ key: t.key, name: t.name || t.key, offer: offerFor(t, flow) }))
    .filter((x) => !x.offer.fits)
    .map((x) => ({ key: x.key, name: x.name, why: x.offer.why }))
}

/** A refusal POST /run answers with names its code first ("target_does_not_fit: ..."); the page shows the sentence after it. */
export function refusalSentence(detail: unknown): string | null {
  const s = typeof detail === 'string' ? detail : ''
  const m = /^(target_does_not_fit|unknown_target|no_target): (.*)$/s.exec(s)
  return m ? m[2] : null
}
