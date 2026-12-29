// V0659 (f): the console's room helpers (services/chat/rooms.ts).
import { describe, expect, it } from 'vitest'
import { actsOn, joinAddressFromQuery, joinWaitNote, parseRoomAddress, roomAddressOf, roomJoinLink, type RoomMember } from './rooms'

const ADDR = 'room:5ffc6863-675a-40fb-8fc0-ad68be73d642@https://Sandbox-A.TheProtocol.cloud'

describe('a room address', () => {
  it('names its room and its host (the host as an origin)', () => {
    expect(parseRoomAddress(ADDR)).toEqual({ id: '5ffc6863-675a-40fb-8fc0-ad68be73d642',
                                             host: 'https://sandbox-a.theprotocol.cloud' })
  })
  it('anything else is no address', () => {
    for (const bad of ['', 'room:', 'room:abc', 'dm:abc@https://a.example', 'room:@https://a.example', 'room:abc@nohost', null]) {
      expect(parseRoomAddress(bad)).toBeNull()
    }
  })
  it('is found inside the text around it, and reads back in the form a registry reads (Batch B P2, R4)', () => {
    const want = { id: '5ffc6863-675a-40fb-8fc0-ad68be73d642', host: 'https://sandbox-a.theprotocol.cloud' }
    expect(parseRoomAddress(`join us: ${ADDR}.`)).toEqual(want)
    expect(parseRoomAddress(`(${ADDR})`)).toEqual(want)
    expect(parseRoomAddress(`you are not a member of this room: join it by its address ${ADDR}`)).toEqual(want)
    expect(roomAddressOf(want)).toBe('room:5ffc6863-675a-40fb-8fc0-ad68be73d642@https://sandbox-a.theprotocol.cloud')
  })
  it('its link is relative, so it opens on the joiner own console, and the query gives it back', () => {
    const link = roomJoinLink(ADDR)
    expect(link.startsWith('#/ourchat?join=')).toBe(true)
    const q = Object.fromEntries(new URLSearchParams(link.split('?')[1]))
    expect(joinAddressFromQuery(q)).toBe(ADDR)
    expect(joinAddressFromQuery({ join: 'not-a-room' })).toBeNull()
    expect(joinAddressFromQuery({})).toBeNull()
  })
})

const m = (over: Partial<RoomMember>): RoomMember =>
  ({ key: 'k', name: 'n', remote: true, role: 'member', state: 'active', can_post: true, ...over })

describe('what an operator may do to a member', () => {
  it('the owner mutes, removes, bans and names a moderator', () => {
    expect(actsOn(m({}), 'owner', 'dev:1')).toEqual(['mute', 'remove', 'ban', 'moderator'])
    expect(actsOn(m({ can_post: false }), 'owner', 'dev:1')[0]).toBe('unmute')
    expect(actsOn(m({ role: 'moderator' }), 'owner', 'dev:1')).toContain('unmoderator')
  })
  it('a request is accepted or refused', () => {
    expect(actsOn(m({ state: 'pending' }), 'moderator', 'dev:2')).toEqual(['accept', 'decline', 'ban'])
  })
  it('a moderator never acts on another moderator, the owner or itself; a member acts on nobody', () => {
    expect(actsOn(m({ role: 'moderator' }), 'moderator', 'dev:2')).toEqual([])
    expect(actsOn(m({ role: 'owner' }), 'owner', 'dev:1')).toEqual([])
    expect(actsOn(m({ key: 'dev:2' }), 'moderator', 'dev:2')).toEqual([])
    expect(actsOn(m({}), 'member', 'dev:3')).toEqual([])
  })
})

// V0669 T15 (order gwo_1023a4e5; the console half of C4): an invited or a held seat is seated by its own join, so the operator is offered no accept for it
// (the server refuses it: "that member was invited: its own join seats it"); remove and ban stay.
describe('what an operator may do to an invited or a held seat (C4)', () => {
  it('no accept for an invited seat, remove and ban stay', () => {
    expect(actsOn(m({ role: 'invited', state: 'pending' }), 'owner', 'dev:1')).toEqual(['remove', 'ban'])
  })
  it('no accept for a seat the agent mTLS rule holds, remove and ban stay', () => {
    expect(actsOn(m({ state: 'pending', held_for_mtls: true }), 'owner', 'dev:1')).toEqual(['remove', 'ban'])
  })
  it('a member who asks to join is still accepted (the control)', () => {
    expect(actsOn(m({ state: 'pending' }), 'owner', 'dev:1')).toEqual(['accept', 'decline', 'ban'])
  })
})

describe('V0670 70-C7: what a join answered with a waiting seat says', () => {
  it('a first request waits under Requests; a second join while it waits says it is still waiting; a seat let in says nothing', () => {
    expect(joinWaitNote({ state: 'pending' })?.key).toBe('ourstate.rooms.asked')
    expect(joinWaitNote({ state: 'pending', still_pending: true })?.key).toBe('ourstate.rooms.stillWaiting')
    expect(joinWaitNote({ state: 'pending', still_pending: true })?.text).toContain('still waiting')
    expect(joinWaitNote({ state: 'active' })).toBeNull()
  })
})

import { roomLinkFromQuery, roomLinkFromText, roomLinkUrl } from './rooms'

describe('a room link (V0690 90-RM)', () => {
  const S = 'k3J9_vQ2-abcdefghijklmnopqrstuv'
  it('carries the secret and the room\'s registry behind the #, and reads back', () => {
    const url = roomLinkUrl('https://a.example/ui', S, 'https://a.example')
    expect(url).toBe(`https://a.example/ui#/ourchat?roomlink=${S}&host=${encodeURIComponent('https://a.example')}`)
    expect(url.split('#')[0]).not.toContain(S)
    expect(roomLinkFromText(url)).toEqual({ secret: S, host: 'https://a.example' })
    expect(roomLinkFromText(`come in: ${url}.`)).toEqual({ secret: S, host: 'https://a.example' })
    expect(roomLinkFromQuery({ roomlink: S, host: 'https://a.example' })).toEqual({ secret: S, host: 'https://a.example' })
    expect(roomLinkFromQuery({ roomlink: [S] })).toEqual({ secret: S, host: null })
  })

  it('is not read out of anything else', () => {
    for (const text of ['', 'room:r1@https://a.example', 'https://a.example/ui#/ourchat?join=x', '?roomlink=short',
      `?roomlink=${'x'.repeat(200)}`]) expect(roomLinkFromText(text), text).toBeNull()
    expect(roomLinkFromQuery({ roomlink: 'no' })).toBeNull()
    expect(roomLinkFromQuery({ roomlink: S, host: 'javascript:alert(1)' })).toEqual({ secret: S, host: null })
  })
})
