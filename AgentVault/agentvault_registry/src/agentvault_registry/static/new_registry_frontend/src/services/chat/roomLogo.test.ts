/** V0670 70-C6: the logo a room shows is loaded only from where a registry serves logos (hosted like an organization's). */
import { describe, expect, it } from 'vitest'
import { safeRoomLogo } from './roomLogo'

describe('safeRoomLogo', () => {
  it("takes a path on this registry: a room's own logo or its organization's", () => {
    expect(safeRoomLogo('/api/v1/chat/rooms/r1/logo?v=abcdef012345')).toBe('/api/v1/chat/rooms/r1/logo?v=abcdef012345')
    expect(safeRoomLogo('/api/v1/organizations/o1/logo?v=1')).toBe('/api/v1/organizations/o1/logo?v=1')
  })
  it("takes a copy's https address from the room's host under the same two places", () => {
    expect(safeRoomLogo('https://eu.theprotocol.cloud/api/v1/chat/rooms/r1/logo?v=1'))
      .toBe('https://eu.theprotocol.cloud/api/v1/chat/rooms/r1/logo?v=1')
  })
  it('refuses anything else: another path, another scheme, a protocol-relative address, credentials, nothing', () => {
    for (const v of ['/assets/proto-mark.png', '//tracker.example/api/v1/chat/rooms/x', 'http://eu.example/api/v1/chat/rooms/r1/logo',
                     'https://tracker.example/pixel.png', 'javascript:alert(1)', 'https://u:p@eu.example/api/v1/chat/rooms/r1/logo',
                     '', null, undefined]) {
      expect(safeRoomLogo(v as any)).toBeNull()
    }
  })
})
