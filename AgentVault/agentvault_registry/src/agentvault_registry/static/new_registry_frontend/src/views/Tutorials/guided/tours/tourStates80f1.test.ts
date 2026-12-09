/**
 * V0681 80-F1: the tours' steps cover the states the screenshot run met (80-SR's fix list, Gallery on v0680/cut2).
 * RED before: each item below read as the fix list found it.
 */
import { describe, expect, it } from 'vitest'
import { firstStepsTour } from './firstSteps.tour'
import { discoveryTour } from './discovery.tour'
import { tokenEconomicsTour } from './tokenEconomics.tour'
import { smartContractsTour } from './smartContracts.tour'

const step = (t: { steps: { id: string }[] }, id: string) => t.steps.find((s) => s.id === id) as any
const at = (t: { steps: { id: string }[] }, id: string) => t.steps.findIndex((s) => s.id === id)

describe('the tours cover the states the screenshot run met (80-F1)', () => {
  it('first-steps 3: the fleet step holds with no agents and with agents', () => {
    const b = step(firstStepsTour, 'fleet').body as string
    expect(b).not.toMatch(/Right now it's empty/)
    expect(b).toMatch(/no agents yet/)
    expect(b).toMatch(/With agents already/)
  })

  it('discovery 5: the featured step holds where nothing is featured', () => {
    const s = step(discoveryTour, 'featured')
    expect(s.body).toMatch(/Where none does yet, the row is absent/)
    expect(s.anchor.split(',')).toEqual(['dsc-featured', 'dsc-hero'])     // the heading holds the step when the row is absent
  })

  it('token-economics 9: the fiat on-ramp is named only in a step behind its switch', () => {
    const fund = step(tokenEconomicsTour, 'fund')
    expect(fund.body).not.toMatch(/fiat/i)
    const fiat = step(tokenEconomicsTour, 'fiat')
    expect(fiat.requiresRegistryFlag).toBe('fiat_onramp_enabled')
    expect(fiat.body).toMatch(/fiat on-ramp/)
    expect(at(tokenEconomicsTour, 'fiat')).toBe(at(tokenEconomicsTour, 'fund') + 1)
    for (const s of tokenEconomicsTour.steps) if (s.id !== 'fiat') expect(`${s.title} ${s.body}`, s.id).not.toMatch(/fiat/i)
  })

  it('token-economics 10: every unit, never every cent', () => {
    expect(step(tokenEconomicsTour, 'outro').body).toMatch(/Every unit rides one escrow mover/)
    for (const s of tokenEconomicsTour.steps) expect(s.body, s.id).not.toMatch(/\bcents?\b/i)
  })

  it('smart-contracts 5-6: a row is opened by its own press before the pane is described, and nothing describes a closed pane', () => {
    const open = step(smartContractsTour, 'open')
    expect(open.cta).toEqual({ label: 'Open this row →', do: 'click-anchor' })
    expect(open.anchor).toBe('wd-row')
    expect(open.optional).toBe(true)
    expect(at(smartContractsTour, 'open')).toBe(at(smartContractsTour, 'pane') - 1)
    for (const id of ['pane', 'milestones']) {
      const s = step(smartContractsTour, id)
      expect(s.optional, id).toBe(true)                                              // no contract to open: skipped, never dangling
      expect(s.anchor.split(','), id).not.toContain('wd-rows')                       // never spotlit on the list while it speaks of the pane
      expect(s.anchor.split(','), id).not.toContain('wd-tabs')
    }
  })
})
