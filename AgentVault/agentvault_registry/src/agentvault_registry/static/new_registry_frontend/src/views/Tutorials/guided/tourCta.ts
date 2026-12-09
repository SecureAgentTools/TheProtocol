/**
 * V0681 80-F1: the label of a step's call to action. The wallet step (token economics, agora, staking, governance, disputes,
 * attestations) read "Create my wallet agent" while the person already acted as one; its press already continued in that case
 * (GuidedTour.onCta). Now the button says so: "You act as <name>". Every other call to action keeps its own label.
 */
type Tp = (key: string, fallback: string, params: Record<string, unknown>) => string

export function ctaLabel(cta: { label: string; do: string } | undefined | null, actingName: string, tp: Tp): string {
  if (!cta) return ''
  if (cta.do === 'create-wallet' && actingName) return tp('tour.actingAs', 'You act as {name}', { name: actingName })
  return cta.label
}

/** The name the coach card gives the acting agent: its name, else its DID; '' when no agent acts (an agent needs its token). */
export function actingAgentName(activeAgent: { name?: string | null; did?: string } | null | undefined, agentToken: string | null | undefined): string {
  if (!activeAgent || !agentToken) return ''
  return (activeAgent.name || activeAgent.did || '').trim()
}
