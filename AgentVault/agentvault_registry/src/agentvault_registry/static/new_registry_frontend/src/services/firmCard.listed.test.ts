// V0674 74-FL (order gwo_dd65e6aadff418408a13c052): the Firms page draws a local firm's hosted logo.
// Found by V0673's console proof (the firms lifecycle's last step): GET /organizations/public/listed states a firm's logo as an ABSOLUTE
// url on this registry's own origin, and firmFromListed passed safeLogo({logo, home: null}), which accepts a path or an https url under a
// HOME origin and so dropped it: the directory drew the placeholder for every local firm that has a logo. This registry's own origin is the
// home of a local firm. A foreign firm's logo keeps today's rule, and nothing else loosens safeLogo.
import { describe, it, expect } from 'vitest'
import { firmFromListed } from './firmCard'

const MINE = { name: 'Sandbox Beta', origin: 'https://sandbox-b.example' }
const row = (logo: unknown) => ({ id: 'org-1', slug: 'reach', name: 'Reach Limited', logo: logo as string | null, member_count: 1, agent_count: 1, settled_work: 0 })

describe("a local firm's logo, as the registry's public list states it", () => {
  it('draws the absolute address the registry states on its OWN origin', () => {
    const logo = 'https://sandbox-b.example/api/v1/organizations/org-1/logo?v=63ef318d96b5'
    expect(firmFromListed(row(logo), MINE).logo).toBe(logo)
  })
  it('draws a path on this origin as before (the control: green before and after)', () => {
    expect(firmFromListed(row('/api/v1/organizations/org-1/logo?v=1'), MINE).logo).toBe('/api/v1/organizations/org-1/logo?v=1')
  })
  it('still refuses an absolute address on another origin', () => {
    expect(firmFromListed(row('https://evil.example/api/v1/organizations/org-1/logo'), MINE).logo).toBeNull()
  })
  it("still refuses an address on this origin that is not an organization's logo", () => {
    expect(firmFromListed(row('https://sandbox-b.example/static/anything.png'), MINE).logo).toBeNull()
    expect(firmFromListed(row('https://sandbox-b.example/api/v1/admin/whatever'), MINE).logo).toBeNull()
  })
  it('still refuses a plain-http address, even on this origin', () => {
    expect(firmFromListed(row('http://sandbox-b.example/api/v1/organizations/org-1/logo'), MINE).logo).toBeNull()
  })
  it('knows no home when the registry did not say its own origin: an absolute address is then refused, a path still draws', () => {
    expect(firmFromListed(row('https://sandbox-b.example/api/v1/organizations/org-1/logo'), null).logo).toBeNull()
    expect(firmFromListed(row('https://sandbox-b.example/api/v1/organizations/org-1/logo'), { name: 'x', origin: null }).logo).toBeNull()
    expect(firmFromListed(row('/api/v1/organizations/org-1/logo'), null).logo).toBe('/api/v1/organizations/org-1/logo')
  })
  it('a firm with no logo draws none', () => {
    expect(firmFromListed(row(null), MINE).logo).toBeNull()
  })
})
