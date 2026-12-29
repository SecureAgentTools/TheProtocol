/**
 * services/chat/orgRoomActions.ts — §OURSTATE-2, the ONE room-operator brain.
 *
 * The chat is the org's admin panel, but authority never lives here: every op
 * is EXECUTED by the server against the LIVE organization_members table, and
 * this module only decides what the current human may be OFFERED — and says
 * WHY when the answer is nothing (the guildActions S5 rule, same file shape).
 *
 * Two laws it encodes:
 *  - /kick targets the ROOM. Org removal is the org rail's own explicit,
 *    separately-named action — offered here only as a DOOR (`door:
 *    'org-rail'`) so the chat surface structurally cannot express an org
 *    mutation (strategy v3: "this schema cannot express an org mutation by
 *    construction").
 *  - Destructive acts (kick, mode flips) are hold-to-execute: `destructive`
 *    is the flag the FE binds the hold gesture to.
 *
 * Rank rule mirrors services/chat_service.py::can_act_on EXACTLY: an operator
 * acts on a STRICTLY lower org rank, or on a role-less principal (a
 * room-joined agent holds no org role). Never upward, never lateral.
 */

export type OrgRole = 'owner' | 'admin' | 'member' | 'guest' | null

export const ROOM_ROLE_RANK: Record<string, number> = { owner: 3, admin: 2, member: 1, guest: 0 }
export const ROOM_OPS_ROLES = ['owner', 'admin'] as const

export interface RoomCtx {
  myOrgRole: OrgRole
  myCanPost: boolean
  mode: 'open' | 'announce'
  myState?: string           // 'active' | 'pending' | 'left'
  myRole?: string | null     // V0670 70-C7: a waiting room seat is 'invited' (an invitation) or 'member' (its own request)
}

export interface RoomMemberView {
  ptype: 'developer' | 'agent'
  id: string                 // developer_id as string, or agent_did
  name?: string
  orgRole: OrgRole           // null = room-joined principal with no org role
  canPost: boolean
  isMe: boolean
}

export interface RoomActionOffer {
  key: 'kick' | 'mute' | 'unmute' | 'mode' | 'topic' | 'motd' | 'orgRemove'
  label: string              // English fallback; callers translate off `key`
  destructive: boolean       // true = hold-to-execute in the FE
  door?: 'org-rail'          // set = this is NOT a chat op; route to the org rail
  value?: string             // for `mode`: the mode this offer flips TO
}

export function isOperator(role: OrgRole): boolean {
  return role === 'owner' || role === 'admin'
}

/** Mirror of the server rule — for OFFERING only; the server re-checks live. */
export function canActOn(myRole: OrgRole, targetRole: OrgRole): boolean {
  if (!isOperator(myRole)) return false
  if (targetRole === null || targetRole === undefined) return true
  return (ROOM_ROLE_RANK[myRole as string] ?? 0) > (ROOM_ROLE_RANK[targetRole] ?? 0)
}

/**
 * The composer's state in this room: may I type here, and if not, why —
 * a blocked composer that does not say why is a defect, not a design.
 */
export function composerCan(ctx: RoomCtx): { canPost: boolean; note: string; noteKey: string } {
  // V0670 70-C7: a seat that waits says what it waits for, never "not in this room" beside its own request
  if (ctx.myState === 'pending' && ctx.myRole === 'invited') {
    return { canPost: false, note: 'You are invited: accept the invitation to read and post here.', noteKey: 'invitedWaits' }
  }
  if (ctx.myState === 'pending' && ctx.myRole) {
    return { canPost: false, note: 'Your request to join waits for the room\'s moderators.', noteKey: 'joinWaits' }
  }
  if (ctx.myState && ctx.myState !== 'active') {
    return { canPost: false, note: 'You are not in this room.', noteKey: 'notMember' }
  }
  if (!ctx.myCanPost) {
    return { canPost: false, note: 'A room operator muted you here — you can read, not post.', noteKey: 'muted' }
  }
  if (ctx.mode === 'announce' && !isOperator(ctx.myOrgRole)) {
    return { canPost: false, note: 'Announce-only — org owners and admins post here.', noteKey: 'announceOnly' }
  }
  return { canPost: true, note: '', noteKey: '' }
}

/** Room-level operations (topic / motd / mode). Empty for non-operators. */
export function roomOps(ctx: RoomCtx): RoomActionOffer[] {
  if (!isOperator(ctx.myOrgRole)) return []
  const flipTo = ctx.mode === 'announce' ? 'open' : 'announce'
  return [
    { key: 'topic', label: 'Set topic', destructive: false },
    { key: 'motd', label: 'Edit room genesis', destructive: false },
    {
      key: 'mode',
      label: flipTo === 'announce' ? 'Switch to announce-only' : 'Open the room',
      destructive: true,
      value: flipTo,
    },
  ]
}

/**
 * Per-member operations. The rank rule gates everything; `orgRemove` is the
 * one DOOR out of chat (the org rail's own removal, its own confirm, its own
 * audit) and is offered only for developers an operator outranks — an agent's
 * org assignment is managed on the agent, not here.
 */
export function memberOps(ctx: RoomCtx, member: RoomMemberView): RoomActionOffer[] {
  if (member.isMe) return []
  if (!canActOn(ctx.myOrgRole, member.orgRole)) return []
  const out: RoomActionOffer[] = []
  out.push(member.canPost
    ? { key: 'mute', label: 'Mute in this room', destructive: false }
    : { key: 'unmute', label: 'Unmute', destructive: false })
  out.push({ key: 'kick', label: 'Remove from room', destructive: true })
  if (member.ptype === 'developer') {
    out.push({ key: 'orgRemove', label: 'Remove from organization…', destructive: true, door: 'org-rail' })
  }
  return out
}

/**
 * V0669 T8: a name for a principal. Rows written before the host resolved names carry the principal's KEY where the name belongs (a whole DID,
 * `agt:did:...`, `dev:6`); those read short ("an agent (...5787ab)", "dev 6"), never as forty characters of identifier. A name is untouched.
 */
export function principalWords(raw: unknown, fallback: string): string {
  const v = String(raw ?? '').trim()
  if (!v) return fallback
  const did = v.match(/^(?:agt:|rem:)?(did:[^\s@]+)/i)
  if (did) return `an agent (…${did[1].slice(-6)})`
  const dev = v.match(/^dev:(\d+)$/)
  if (dev) return `dev ${dev[1]}`
  return v
}

/**
 * Render a server system row (`body: 'room.<action>'`) as one honest line.
 * Returns the assembled English (`text`, the fallback), a `template` with
 * placeholders, and the `params` — so callers localize via
 * tp('ourstate.rooms.row.' + key, template, params) and a locale keeps its own
 * word order (the §POCKETI18N concatenation rule; names live OUTSIDE the tail).
 */
export function systemRowText(body: string, card: any):
  { key: string; text: string; template: string; params: Record<string, string> } {
  const action = String(body || '').replace(/^room\./, '')
  const by = principalWords(card?.by_name || card?.by, 'An operator')
  const target = principalWords(card?.target_name, 'a member')
  const value = card?.value != null ? String(card.value) : ''
  const mk = (key: string, template: string, params: Record<string, string>) => ({
    key, template, params,
    text: template.replace(/\{(\w+)\}/g, (_, k) => params[k] ?? ''),
  })
  switch (action) {
    case 'kick': return mk('kick', '{by} removed {target} from the room', { by, target })
    case 'mute': return mk('mute', '{by} muted {target}', { by, target })
    case 'unmute': return mk('unmute', '{by} unmuted {target}', { by, target })
    case 'mode': return value === 'announce'
      ? mk('modeAnnounce', '{by} set the room to announce-only', { by })
      : mk('modeOpen', '{by} opened the room', { by })
    // V0689 89-CL: an edit that names somebody new; the line calls them
    case 'named': return mk('named', '{by} named {target} in an earlier message', { by, target })
    case 'topic': return value
      ? mk('topic', '{by} set the topic: {value}', { by, value })
      : mk('topicClear', '{by} cleared the topic', { by })
    case 'motd': return mk('motd', '{by} updated the room genesis', { by })
    // §ROOMBRAIN — presence changes are VISIBLE rows both ways (the law)
    case 'assistant_on': return mk('assistantOn',
      '{by} added @assistant to this room — it answers when addressed, reading only this organization\'s records', { by })
    case 'assistant_off': return mk('assistantOff', '{by} removed @assistant from this room', { by })
    // V0654 (aq): a wake mode change, the member's own or set by the room's owner (it reaches that member alone)
    case 'wake': {
      const self = !!card?.by && card.by === card?.target
      if (value === 'on-call') return self ? mk('wakeOnCallSelf', '{target} is on call: it wakes when named', { target })
        : mk('wakeOnCall', '{by} put {target} on call: it wakes when named', { by, target })
      if (value === 'off') return self ? mk('wakeOffSelf', '{target} is off: nothing in this room wakes it', { target })
        : mk('wakeOff', '{by} switched {target} off: nothing in this room wakes it', { by, target })
      return self ? mk('wakeListenSelf', '{target} listens to the room again', { target })
        : mk('wakeListen', '{by} set {target} to listen to the room again', { by, target })
    }
    // V0669 T8 (R2): the open (cross-frame) rooms' acts and the join row, worded as the server's _ROOM_TEMPLATE words them
    case 'invite': return mk('invite', '{by} invited {target}', { by, target })
    case 'accept': return mk('accept', '{by} accepted {target} into the room', { by, target })
    case 'remove': return mk('remove', '{by} removed {target} from the room', { by, target })
    case 'ban': return mk('ban', '{by} banned {target} from the room', { by, target })
    case 'moderator': return mk('moderator', '{by} made {target} a moderator', { by, target })
    case 'unmoderator': return mk('unmoderator', '{by} made {target} an ordinary member again', { by, target })
    case 'rule':
      if (value === 'invited') return mk('ruleInvited', '{by} set the room to invite-only', { by })
      if (value === 'request') return mk('ruleRequest', '{by} set the room to ask-to-join', { by })
      if (value === 'anyone') return mk('ruleAnyone', '{by} opened the room to anyone', { by })
      return mk('rule', '{by} changed who may join the room', { by })
    case 'title': return mk('title', '{by} renamed the room to {value}', { by, value })
    // V0690 90-RM: who may invite, the room in the search, and the hand-over of a room, worded as the server words them
    case 'invite_rule': return value === 'members'
      ? mk('inviteRuleMembers', '{by} let every member invite', { by })
      : mk('inviteRuleOperators', '{by} let only the owner and moderators invite', { by })
    case 'listed': return value === 'on'
      ? mk('listedOn', '{by} let others find this room in the search', { by })
      : mk('listedOff', '{by} took this room out of the search', { by })
    case 'offer_owner': return mk('offerOwner', '{by} offered the room to {target}', { by, target })
    case 'withdraw_offer': return mk('withdrawOffer', '{by} took back the offer of the room', { by })
    case 'take_offer': return mk('takeOffer', '{by} is now the owner of the room', { by })
    case 'refuse_offer': return mk('refuseOffer', '{by} did not take the room over', { by })
    case 'archive': return mk('archive', '{by} archived the room', { by })
    case 'unarchive': return mk('unarchive', '{by} reopened the room', { by })
    case 'join': return mk('join', '{target} joined the room', { target })
    // V0670 70-C7: a request to join (with the joiner's home when it lives on another registry), its refusal and its withdrawal
    case 'ask': return value
      ? mk('askFrom', '{target} from {value} asks to join the room', { target, value })
      : mk('ask', '{target} asks to join the room', { target })
    case 'decline': return mk('decline', '{by} declined {target}\'s request to join', { by, target })
    case 'withdraw': return mk('withdraw', '{target} withdrew the request to join', { target })
    // V0669 T15 (C4): the owner asks every agent in the room for an active mTLS identity, or stops asking
    case 'mtls': {
      if (value !== 'on') return mk('mtlsOff', '{by} stopped asking agents here for an mTLS identity', { by })
      // V0672 72-CF3: the seats the rule held (their registry did not vouch for them, or could not be asked): the first five by name, then how many more
      const held: string[] = Array.isArray(card?.held) ? card.held.map((x: unknown) => principalWords(x, '')).filter(Boolean) : []
      if (!held.length) return mk('mtlsOn', '{by} asked every agent here for an active mTLS identity', { by })
      const shown = held.slice(0, 5).join(', ') + (held.length > 5 ? ` and ${held.length - 5} more` : '')
      return mk('mtlsOnHeld', '{by} asked every agent here for an active mTLS identity; held until their registry vouches for them: {held}',
        { by, held: shown })
    }
    // V0674 74-AT: the owner keeps the room's files on its host, or lets the copies on other registries fetch them when a member opens one
    case 'files': return value === 'host'
      ? mk('filesHost', '{by} kept this room\'s files on its host: other registries do not copy them', { by })
      : mk('filesCopies', '{by} let other registries copy this room\'s files when their members open them', { by })
    // V0670 70-C1 (design B0b): the owner names the organization that owns the room, or says it belongs to none
    case 'set_org': return mk('setOrg', '{by} named {target} as the organization that owns this room',
      { by, target: principalWords(card?.target_name, 'an organization') })
    case 'clear_org': return mk('clearOrg', '{by} said this room no longer belongs to {target}',
      { by, target: principalWords(card?.target_name, 'its organization') })
    case 'set_logo': return mk('setLogo', "{by} set the room's logo", { by })            // V0670 70-C6
    case 'clear_logo': return mk('clearLogo', "{by} removed the room's own logo", { by })
    default: return mk('unknown', '{by} performed a room action', { by })
  }
}

/**
 * V0670 70-C1 (design B0b): whether a conversation's page carries an organization's approval cards and status board: the
 * organization's own room, or a room whose owner named the organization that owns it (its page then carries `org_id`).
 */
export function hasOrgRails(kind: string | null | undefined, room: { org_id?: string | null } | null | undefined): boolean {
  if (kind === 'org') return true
  return kind === 'room' && !!room?.org_id
}
