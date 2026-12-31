/** V0691 90-SM C16: a saved table keeps text as text (the registry's core/csv_text.py has the same rule). */
import { describe, expect, it } from 'vitest'
import { buildCsv, textCell } from './csvExport'

const DID = 'did:theprotocol:agent-0123456789abcdef'

describe('textCell', () => {
  it.each(['=1+1', '@x', '+49 170 1', '-5.25 AGT', '\tx', '\rx', '-', '=', '+1+1', '-5.25\n=1'])(
    'keeps %j as text', given => expect(textCell(given)).toBe(`'${given}`))
  it.each(['-5.25', '+5', '-.5', '-1e-8', '0', DID, 'a=b', ' =1', '', 'Rent - May'])(
    'leaves %j as it is', given => expect(textCell(given)).toBe(given))
})

describe('buildCsv', () => {
  it('guards a title and a name, keeps amounts and a DID, quotes as before', () => {
    const rows = [{ title: '=1+1', name: '@x', amount: -5.25, fee: '-0.5', did: DID, note: '=a,"b"' }]
    const columns = (['title', 'name', 'amount', 'fee', 'did', 'note'] as const).map(k => ({ label: k, value: (r: typeof rows[0]) => r[k] }))
    expect(buildCsv(rows, columns)).toBe(`\uFEFFtitle,name,amount,fee,did,note\r\n'=1+1,'@x,-5.25,-0.5,${DID},"'=a,""b"""\r\n`)
  })
})
