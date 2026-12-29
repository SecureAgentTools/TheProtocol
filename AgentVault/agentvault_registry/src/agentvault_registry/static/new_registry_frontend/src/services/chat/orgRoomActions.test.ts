// §OURSTATE-2 — the room-operator brain, asserted deep (the guildActions way).
import { describe, it, expect } from 'vitest'
import {
  canActOn, composerCan, hasOrgRails, roomOps, memberOps, systemRowText, isOperator,
  type RoomCtx, type RoomMemberView,
} from './orgRoomActions'

const ctx = (over: Partial<RoomCtx> = {}): RoomCtx => ({
  myOrgRole: 'member', myCanPost: true, mode: 'open', myState: 'active', ...over,
})
const member = (over: Partial<RoomMemberView> = {}): RoomMemberView => ({
  ptype: 'developer', id: '7', name: 'Dana', orgRole: 'member', canPost: true, isMe: false, ...over,
})

describe('canActOn (mirror of the server rule)', () => {
  it('acts strictly downward', () => {
    expect(canActOn('owner', 'admin')).toBe(true)
    expect(canActOn('admin', 'member')).toBe(true)
    expect(canActOn('admin', 'guest')).toBe(true)
  })
  it('never upward or lateral', () => {
    expect(canActOn('admin', 'owner')).toBe(false)
    expect(canActOn('admin', 'admin')).toBe(false)
    expect(canActOn('owner', 'owner')).toBe(false)
  })
  it('non-operators act on nobody; role-less targets are actionable', () => {
    expect(canActOn('member', 'guest')).toBe(false)
    expect(canActOn(null, 'member')).toBe(false)
    expect(canActOn('owner', null)).toBe(true)
    expect(canActOn('admin', null)).toBe(true)
  })
})

describe('composerCan (blocked surfaces say why)', () => {
  it('open room, active, unmuted: post', () => {
    expect(composerCan(ctx())).toEqual({ canPost: true, note: '', noteKey: '' })
  })
  it('muted row reads but does not post — and says so', () => {
    const r = composerCan(ctx({ myCanPost: false }))
    expect(r.canPost).toBe(false)
    expect(r.noteKey).toBe('muted')
  })
  it('announce mode blocks members and names the mode', () => {
    const r = composerCan(ctx({ mode: 'announce' }))
    expect(r.canPost).toBe(false)
    expect(r.noteKey).toBe('announceOnly')
  })
  it('announce mode admits operators', () => {
    expect(composerCan(ctx({ mode: 'announce', myOrgRole: 'admin' })).canPost).toBe(true)
    expect(composerCan(ctx({ mode: 'announce', myOrgRole: 'owner' })).canPost).toBe(true)
  })
  it('left/pending rows are not members', () => {
    expect(composerCan(ctx({ myState: 'left' })).noteKey).toBe('notMember')
  })
  it('mute outranks announce in the reason (most personal first)', () => {
    const r = composerCan(ctx({ mode: 'announce', myOrgRole: 'admin', myCanPost: false }))
    expect(r.noteKey).toBe('muted')
  })
})

describe('roomOps', () => {
  it('members get nothing', () => {
    expect(roomOps(ctx())).toEqual([])
    expect(roomOps(ctx({ myOrgRole: 'guest' }))).toEqual([])
    expect(roomOps(ctx({ myOrgRole: null }))).toEqual([])
  })
  it('operators get topic/motd/mode; mode is destructive and flips', () => {
    const ops = roomOps(ctx({ myOrgRole: 'admin' }))
    expect(ops.map(o => o.key)).toEqual(['topic', 'motd', 'mode'])
    const mode = ops.find(o => o.key === 'mode')!
    expect(mode.destructive).toBe(true)
    expect(mode.value).toBe('announce')
    const back = roomOps(ctx({ myOrgRole: 'admin', mode: 'announce' })).find(o => o.key === 'mode')!
    expect(back.value).toBe('open')
  })
})

describe('memberOps', () => {
  it('never on yourself', () => {
    expect(memberOps(ctx({ myOrgRole: 'owner' }), member({ isMe: true }))).toEqual([])
  })
  it('rank rule gates the whole set', () => {
    expect(memberOps(ctx({ myOrgRole: 'admin' }), member({ orgRole: 'owner' }))).toEqual([])
    expect(memberOps(ctx({ myOrgRole: 'admin' }), member({ orgRole: 'admin' }))).toEqual([])
    expect(memberOps(ctx({ myOrgRole: 'member' }), member())).toEqual([])
  })
  it('operator over a member: mute + kick(hold) + the org-rail DOOR', () => {
    const ops = memberOps(ctx({ myOrgRole: 'owner' }), member())
    expect(ops.map(o => o.key)).toEqual(['mute', 'kick', 'orgRemove'])
    expect(ops.find(o => o.key === 'kick')!.destructive).toBe(true)
    const door = ops.find(o => o.key === 'orgRemove')!
    expect(door.door).toBe('org-rail')
    expect(door.destructive).toBe(true)
  })
  it('a muted member is offered unmute instead', () => {
    const ops = memberOps(ctx({ myOrgRole: 'admin' }), member({ canPost: false }))
    expect(ops[0].key).toBe('unmute')
  })
  it('agents (role-less) are moderatable but carry NO org-removal door', () => {
    const ops = memberOps(ctx({ myOrgRole: 'admin' }),
      member({ ptype: 'agent', id: 'did:theprotocol:x', orgRole: null }))
    expect(ops.map(o => o.key)).toEqual(['mute', 'kick'])
  })
})

describe('systemRowText', () => {
  it('renders each action off the server-authored card', () => {
    expect(systemRowText('room.kick', { by_name: 'Ada', target_name: 'Bob' }).text)
      .toBe('Ada removed Bob from the room')
    expect(systemRowText('room.mode', { by_name: 'Ada', value: 'announce' }).text)
      .toBe('Ada set the room to announce-only')
    expect(systemRowText('room.mode', { by_name: 'Ada', value: 'open' }).text)
      .toBe('Ada opened the room')
    expect(systemRowText('room.topic', { by_name: 'Ada', value: 'Q3' }).text)
      .toBe('Ada set the topic: Q3')
    expect(systemRowText('room.motd', { by_name: 'Ada' }).key).toBe('motd')
  })
  it('degrades honestly on a malformed card', () => {
    const r = systemRowText('room.whatnot', null)
    expect(r.key).toBe('unknown')
    expect(r.text).toContain('An operator')
  })
})

describe('isOperator', () => {
  it('exactly owner|admin', () => {
    expect(isOperator('owner')).toBe(true)
    expect(isOperator('admin')).toBe(true)
    expect(isOperator('member')).toBe(false)
    expect(isOperator(null)).toBe(false)
  })
})

describe('V0654 (aq): a wake mode change in the room', () => {
  const owner = { by: 'dev:6', by_name: 'maintainer', action: 'wake', target_name: 'session-tester', target: 'agt:did:x' }
  const self = { by: 'agt:did:x', by_name: 'session-tester', action: 'wake', target_name: 'session-tester', target: 'agt:did:x' }
  it('says who set what for whom, or that a member set its own', () => {
    // BASE (V0653): "maintainer performed a room action"
    expect(systemRowText('room.wake', { ...owner, value: 'on-call' }).text).toBe('maintainer put session-tester on call: it wakes when named')
    expect(systemRowText('room.wake', { ...owner, value: 'off' }).text).toBe('maintainer switched session-tester off: nothing in this room wakes it')
    expect(systemRowText('room.wake', { ...owner, value: 'listen' }).text).toBe('maintainer set session-tester to listen to the room again')
    expect(systemRowText('room.wake', { ...self, value: 'on-call' }).text).toBe('session-tester is on call: it wakes when named')
    expect(systemRowText('room.wake', { ...self, value: 'listen' }).key).toBe('wakeListenSelf')
  })
})

describe('V0669 T8 (R2): the open rooms\' acts read as sentences', () => {
  const by = { by_name: 'Ingrid Vale', target_name: 'Bob' }
  // RED on V0668: each of these was key "unknown", "Ingrid Vale performed a room action"
  const cases: Array<[string, any, string, string]> = [
    ['room.invite', by, 'invite', 'Ingrid Vale invited Bob'],
    ['room.accept', by, 'accept', 'Ingrid Vale accepted Bob into the room'],
    ['room.remove', by, 'remove', 'Ingrid Vale removed Bob from the room'],
    ['room.ban', by, 'ban', 'Ingrid Vale banned Bob from the room'],
    ['room.moderator', by, 'moderator', 'Ingrid Vale made Bob a moderator'],
    ['room.unmoderator', by, 'unmoderator', 'Ingrid Vale made Bob an ordinary member again'],
    ['room.rule', { ...by, value: 'invited' }, 'ruleInvited', 'Ingrid Vale set the room to invite-only'],
    ['room.rule', { ...by, value: 'request' }, 'ruleRequest', 'Ingrid Vale set the room to ask-to-join'],
    ['room.rule', { ...by, value: 'anyone' }, 'ruleAnyone', 'Ingrid Vale opened the room to anyone'],
    ['room.rule', { ...by, value: 'mystery' }, 'rule', 'Ingrid Vale changed who may join the room'],
    ['room.title', { ...by, value: 'Release work' }, 'title', 'Ingrid Vale renamed the room to Release work'],
    ['room.archive', by, 'archive', 'Ingrid Vale archived the room'],
    ['room.unarchive', by, 'unarchive', 'Ingrid Vale reopened the room'],
    ['room.join', by, 'join', 'Bob joined the room'],
  ]
  it.each(cases)('%s %j', (body, card, key, text) => {
    const r = systemRowText(body, card)
    expect(r.key).toBe(key)
    expect(r.text).toBe(text)
    expect(r.text).not.toContain('performed a room action')
  })
  it('an action still unknown says the vague thing, a control', () => {
    expect(systemRowText('room.no_such_action', by).key).toBe('unknown')
  })
  it('a raw principal key where a name belongs (rows written before the host resolved names) reads short, never as the whole DID', () => {
    const did = 'did:theprotocol:eu.theprotocol.cloud:8db7b75e-6d87-4a1e-b530-42effe5787ab'
    const r = systemRowText('room.topic', { by: did, by_name: did, value: 'Release work' })
    expect(r.text).not.toContain(did)
    expect(r.text).toContain('Release work')
    expect(r.params.by).toMatch(/^an agent/)
    expect(systemRowText('room.mute', { by_name: 'dev:6', target_name: 'agt:' + did }).params.by).toBe('dev 6')
  })
  it('a name that is a name is untouched', () => {
    expect(systemRowText('room.archive', { by_name: 'Ingrid Vale' }).params.by).toBe('Ingrid Vale')
  })
  it('every new key has its English line in en.json (the raw-key gate, here too)', async () => {
    const en = (await import('@/i18n/locales/en.json')).default as unknown as Record<string, string>
    for (const k of ['invite', 'accept', 'remove', 'ban', 'moderator', 'unmoderator', 'ruleInvited', 'ruleRequest', 'ruleAnyone', 'rule', 'title', 'archive', 'unarchive', 'join'])
      expect(en['ourstate.rooms.row.' + k], k).toBeTruthy()
  })
})

describe('V0690 90-RM: who may invite, the search, and the hand-over of a room', () => {
  const by = { by_name: 'Ingrid Vale', target_name: 'Bob' }
  const cases: Array<[string, any, string, string]> = [
    ['room.invite_rule', { ...by, value: 'members' }, 'inviteRuleMembers', 'Ingrid Vale let every member invite'],
    ['room.invite_rule', { ...by, value: 'operators' }, 'inviteRuleOperators', 'Ingrid Vale let only the owner and moderators invite'],
    ['room.listed', { ...by, value: 'on' }, 'listedOn', 'Ingrid Vale let others find this room in the search'],
    ['room.listed', { ...by, value: 'off' }, 'listedOff', 'Ingrid Vale took this room out of the search'],
    ['room.offer_owner', by, 'offerOwner', 'Ingrid Vale offered the room to Bob'],
    ['room.withdraw_offer', by, 'withdrawOffer', 'Ingrid Vale took back the offer of the room'],
    ['room.take_offer', by, 'takeOffer', 'Ingrid Vale is now the owner of the room'],
    ['room.refuse_offer', by, 'refuseOffer', 'Ingrid Vale did not take the room over'],
  ]
  it.each(cases)('%s %j', (body, card, key, text) => {
    const r = systemRowText(body, card)
    expect(r.key).toBe(key)
    expect(r.text).toBe(text)
  })
  it('every one has its English line in en.json', async () => {
    const en = (await import('@/i18n/locales/en.json')).default as any
    for (const [, , key] of cases) expect(en['ourstate.rooms.row.' + key] ?? en.ourstate?.rooms?.row?.[key], key).toBeTruthy()
  })
})

describe('V0669 T15: the agent mTLS rule\'s two rows', () => {
  it('on and off, worded as the server words them', () => {
    const on = systemRowText('room.mtls', { by_name: 'Ingrid Vale', value: 'on' })
    const off = systemRowText('room.mtls', { by_name: 'Ingrid Vale', value: 'off' })
    expect(on.key).toBe('mtlsOn')
    expect(on.text).toBe('Ingrid Vale asked every agent here for an active mTLS identity')
    expect(off.key).toBe('mtlsOff')
    expect(off.text).toBe('Ingrid Vale stopped asking agents here for an mTLS identity')
  })
  it('V0672 72-CF3: the rule on names the seats it held (five, then how many more), worded as the server words it', () => {
    const one = systemRowText('room.mtls', { by_name: 'Ingrid Vale', value: 'on', held: ['agent-bbb'] })
    expect(one.key).toBe('mtlsOnHeld')
    expect(one.text).toBe('Ingrid Vale asked every agent here for an active mTLS identity; held until their registry vouches for them: agent-bbb')
    const many = systemRowText('room.mtls', { by_name: 'Ingrid Vale', value: 'on', held: ['a', 'b', 'c', 'd', 'e', 'f', 'g'] })
    expect(many.params.held).toBe('a, b, c, d, e and 2 more')
    expect(systemRowText('room.mtls', { by_name: 'Ingrid Vale', value: 'on', held: [] }).key).toBe('mtlsOn')      // nothing held: the plain line
    expect(systemRowText('room.mtls', { by_name: 'Ingrid Vale', value: 'off', held: ['x'] }).key).toBe('mtlsOff')
  })
  it('both lines are in en.json', async () => {
    const en = (await import('@/i18n/locales/en.json')).default as unknown as Record<string, string>
    expect(en['ourstate.rooms.row.mtlsOn']).toBeTruthy()
    expect(en['ourstate.rooms.row.mtlsOnHeld']).toBeTruthy()
    expect(en['ourstate.rooms.row.mtlsOff']).toBeTruthy()
  })
})

// V0670 70-C1 (design B0b R6-a): the owner names the organization that owns a room; the page then carries its rails
describe('a room an organization owns', () => {
  it('RED before: naming and clearing the organization read as sentences naming who and which', () => {
    const set = systemRowText('room.set_org', { by_name: 'session-lead', target_name: 'TheProtocol Sessions' })
    expect(set.key).toBe('setOrg')
    expect(set.text).toBe('session-lead named TheProtocol Sessions as the organization that owns this room')
    const clear = systemRowText('room.clear_org', { by_name: 'session-lead', target_name: 'TheProtocol Sessions' })
    expect(clear.text).toBe('session-lead said this room no longer belongs to TheProtocol Sessions')
    expect(systemRowText('room.set_org', { by_name: 'x' }).text).toContain('an organization')
  })
  it('the approvals and the board show in an organization room and in a room an organization owns, nowhere else', () => {
    expect(hasOrgRails('org', { org_id: 'o' })).toBe(true)
    expect(hasOrgRails('room', { org_id: 'org-a' })).toBe(true)
    expect(hasOrgRails('room', { org_id: null })).toBe(false)
    expect(hasOrgRails('room', null)).toBe(false)
    expect(hasOrgRails('dm', { org_id: 'org-a' })).toBe(false)
  })
})

describe('V0670 70-C7: a request to join, its refusal and its withdrawal, and a waiting seat\'s composer', () => {
  it('the lines read as the server words them', () => {
    expect(systemRowText('room.ask', { target_name: 'joan' }).text).toBe('joan asks to join the room')
    const from = systemRowText('room.ask', { target_name: 'cloud-op-shenzhen-admin', value: 'Shenzhen' })
    expect(from.key).toBe('askFrom')
    expect(from.text).toBe('cloud-op-shenzhen-admin from Shenzhen asks to join the room')
    expect(systemRowText('room.decline', { by_name: 'session-lead', target_name: 'joan' }).text)
      .toBe('session-lead declined joan\'s request to join')
    expect(systemRowText('room.withdraw', { target_name: 'joan' }).text).toBe('joan withdrew the request to join')
  })
  it('a seat that waits says what it waits for, never "not in this room"', () => {
    const base = { myOrgRole: null, myCanPost: false, mode: 'open' as const, myState: 'pending' }
    expect(composerCan({ ...base, myRole: 'member' }).noteKey).toBe('joinWaits')
    expect(composerCan({ ...base, myRole: 'invited' }).noteKey).toBe('invitedWaits')
    expect(composerCan({ ...base, myState: 'left', myRole: 'member' }).noteKey).toBe('notMember')
    expect(composerCan({ ...base, myRole: null }).noteKey).toBe('notMember')       // an org room's seat: as before
  })
  it('every new key has its English line in en.json', async () => {
    const en = (await import('@/i18n/locales/en.json')).default as unknown as Record<string, string>
    for (const k of ['ourstate.rooms.row.ask', 'ourstate.rooms.row.askFrom', 'ourstate.rooms.row.decline', 'ourstate.rooms.row.withdraw',
                     'ourstate.rooms.gate.joinWaits', 'ourstate.rooms.gate.invitedWaits', 'ourstate.rooms.joinWaits',
                     'ourstate.rooms.thisRegistry', 'ourstate.rooms.withdraw', 'ourstate.rooms.invitedLine', 'ourstate.rooms.actDecline',
                     'ourstate.rooms.asked', 'ourstate.rooms.stillWaiting', 'ourstate.list.joinWaits', 'ourstate.list.joinsWaiting',
                     'ourstate.list.openRoom'])
      expect(en[k], k).toBeTruthy()
  })
})

// V0674 74-AT: the owner's `files` act, worded as the server's _ROOM_TEMPLATE words it (files:host, files:copies)
describe('the files act', () => {
  it('keeping the files on the host, and letting the copies fetch them', () => {
    const host = systemRowText('room.files', { by_name: 'Ingrid Vale', value: 'host' })
    const copies = systemRowText('room.files', { by_name: 'Ingrid Vale', value: 'copies' })
    expect(host.key).toBe('filesHost')
    expect(host.template).toBe('{by} kept this room\'s files on its host: other registries do not copy them')
    expect(host.text).toBe('Ingrid Vale kept this room\'s files on its host: other registries do not copy them')
    expect(copies.key).toBe('filesCopies')
    expect(copies.template).toBe('{by} let other registries copy this room\'s files when their members open them')
  })
  it('both keys have their English line in en.json', async () => {
    const en = (await import('@/i18n/locales/en.json')).default as unknown as Record<string, string>
    for (const k of ['filesHost', 'filesCopies']) expect(en['ourstate.rooms.row.' + k], k).toBeTruthy()
  })
})
