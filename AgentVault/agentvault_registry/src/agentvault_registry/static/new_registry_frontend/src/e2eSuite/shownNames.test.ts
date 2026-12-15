import { describe, expect, it } from 'vitest'
import { nameShownAsWritten } from '../../e2e/suite/support/shownNames'

// The IRONHAND monitor shows an identity named by its DID under the DID's host part (IronhandMonitor.vue agentName), so a row's pick that
// takes the first name of the read names text the page does not carry; sandbox-b's first enrolled identity was named by its DID on 2026-12-14.
describe('nameShownAsWritten', () => {
  const did = 'did:theprotocol:sandbox-b.theprotocol.cloud:62a26ccc-287c-4dfc-b7e9-358f5becc4b3'

  it('takes the first ordinary name of the first list that has one', () => {
    expect(nameShownAsWritten([{ name: 'alpha' }, { name: 'beta' }], [{ name: 'gamma' }])).toBe('alpha')
  })

  it('skips an identity named by its DID: the page shows it by the DID\'s host part', () => {
    expect(nameShownAsWritten([{ name: did }, { name: 'fedsuite-g1-with-23901cbc' }], [])).toBe('fedsuite-g1-with-23901cbc')
  })

  it('goes on to the next list when the first holds only DID-named identities', () => {
    expect(nameShownAsWritten([{ name: did }], [{ name: 'revoked-one' }])).toBe('revoked-one')
  })

  it('names nothing when every name is a DID, empty or missing (the step is then not measured)', () => {
    expect(nameShownAsWritten([{ name: did }, { name: '' }, {}, null, { name: 5 }], [])).toBeUndefined()
    expect(nameShownAsWritten([], [])).toBeUndefined()
  })

  it('trims the name, as the row\'s own pick is trimmed', () => {
    expect(nameShownAsWritten([{ name: '  spaced  ' }])).toBe('spaced')
  })
})
