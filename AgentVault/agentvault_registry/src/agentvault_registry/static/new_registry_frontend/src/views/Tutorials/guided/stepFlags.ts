/**
 * V0681 80-F1: a tour step can live behind a registry switch, as a whole tour can (TutorialHub's requiresRegistryFlag). The token
 * economics tour named the fiat on-ramp on every frame, Gallery included, where it is off. A step that names a switched-off surface
 * is skipped by the tour store (tourStore._enterStep), read against the frame's own public registry-config. A switch the config does
 * not state keeps its default, the same reading the hub, the nav and the router use (the euro lane is off unless said on).
 */
export const STEP_FLAG_DEFAULT_ON = { fiat_onramp_enabled: false } as const
export type StepFlag = keyof typeof STEP_FLAG_DEFAULT_ON

/** Does this frame offer the step? A step that names no switch always does. */
export function stepOffered(step: { requiresRegistryFlag?: StepFlag }, cfg: Record<string, unknown> | null | undefined): boolean {
  const flag = step.requiresRegistryFlag
  if (!flag) return true
  const v = cfg?.[flag]
  return v === undefined ? STEP_FLAG_DEFAULT_ON[flag] : v === true
}
