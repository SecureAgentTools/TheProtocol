import { describe, it, expect } from 'vitest'
import { REGULATED_ACTIONS } from './regulation'
import { regulatedActWords } from '../permissionLabel'

/** V0680 79-RB: the two acts a regulator can now certify are named on the card's regulation list and in the certificate's words. */
describe('V0680 79-RB: currency exchange and transfers to another registry', () => {
  it('lists both acts with English labels, acting (not display-only)', () => {
    const by = Object.fromEntries(REGULATED_ACTIONS.map((a) => [a.action, a]))
    expect(by['fx.conversion']).toMatchObject({ label: 'Exchanging currency', displayOnly: false, i18nKey: 'registryRegulation.action.fxConversion' })
    expect(by['transfer.cross_registry']).toMatchObject({ label: 'Transfers to another registry', displayOnly: false,
      i18nKey: 'registryRegulation.action.transferCrossRegistry' })
  })
  it('gives both their words where a certificate lists what it permits', () => {
    expect(regulatedActWords('fx.conversion')).toEqual(['regulatedAct.fxConversion', 'currency exchange'])
    expect(regulatedActWords('transfer.cross_registry')).toEqual(['regulatedAct.transferCrossRegistry', 'transfers to another registry'])
  })
})
