/**
 * V0681 80-RT (his test on EU, work room 2026-11-30): the regulator officials' tour ran on EU, which is not a regulator, over a page
 * reading "This registry is not a regulator". A tour that walks the regulator role is offered only where the frame's public config
 * states `regulator_role_enabled: true`; the hub greys it and the store refuses it elsewhere, by this one rule.
 * RED before: frameLock.ts did not exist, and the officials' tour named no frame role.
 */
import { describe, expect, it } from 'vitest'
import { NOT_A_REGULATOR, frameLockReason } from './frameLock'
import { regulatorOfficialsTour, regulatorVisitorTour } from './tours/regulator.tour'
import { guildTour } from './tours/guild.tour'

describe('a tour that walks the regulator role is offered only on a regulator frame (80-RT)', () => {
  it('the officials\' tour names the role', () => {
    expect(regulatorOfficialsTour.requiresRegulatorFrame).toBe(true)
  })

  it('so does the visitor\'s tour of the public regulator page: its words describe a regulator frame too', () => {
    expect(regulatorVisitorTour.requiresRegulatorFrame).toBe(true)
    expect(frameLockReason(regulatorVisitorTour, { regulator_role_enabled: false })).toBe(NOT_A_REGULATOR)
    expect(frameLockReason(regulatorVisitorTour, { regulator_role_enabled: true })).toBe('')
  })

  it('a frame that states the role offers it', () => {
    expect(frameLockReason(regulatorOfficialsTour, { regulator_role_enabled: true })).toBe('')
  })

  it('a frame that states it is not a regulator greys it, with the reason', () => {
    expect(frameLockReason(regulatorOfficialsTour, { regulator_role_enabled: false })).toBe(NOT_A_REGULATOR)
    expect(NOT_A_REGULATOR).toBe('This frame is not a regulator')
  })

  it('a config that states nothing (not read yet, or an older registry) does not offer it', () => {
    expect(frameLockReason(regulatorOfficialsTour, {})).toBe(NOT_A_REGULATOR)
    expect(frameLockReason(regulatorOfficialsTour, null)).toBe(NOT_A_REGULATOR)
  })

  it('a tour that names no frame role is never locked by it', () => {
    expect(frameLockReason(guildTour, { regulator_role_enabled: false })).toBe('')
    expect(frameLockReason({}, null)).toBe('')
  })
})
