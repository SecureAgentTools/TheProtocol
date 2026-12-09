/**
 * V0681 80-RT: a tour that walks a frame's role is offered only where the frame states that role.
 *
 * The regulator officials' tour describes the certificates a regulator frame issues, delivers and withdraws. It ran on EU, which is not
 * a regulator, over a page reading "This registry is not a regulator". The frame states its role in its public registry-config
 * (`regulator_role_enabled`, the field the regulator pages already read). Where it does not state true, the hub greys the tour with this
 * reason and the tour store refuses to start it: one rule, read in both places. A config not read yet states nothing, so the tour waits
 * for it (the store reads it before judging; the hub's card opens once it arrives).
 */
export const NOT_A_REGULATOR = 'This frame is not a regulator'

export interface FrameRoleTour { requiresRegulatorFrame?: boolean }
export interface FrameRoleConfig { regulator_role_enabled?: boolean }

/** Why this frame does not offer the tour, or '' when it does. */
export function frameLockReason(tour: FrameRoleTour, cfg: FrameRoleConfig | null | undefined): string {
  if (tour.requiresRegulatorFrame && cfg?.regulator_role_enabled !== true) return NOT_A_REGULATOR
  return ''
}
