/**
 * §OURSTATE-1 — the OurState chat API client.
 *
 * DELIBERATELY A BARE fetch CLIENT, not `apiClient` (the §FOREIGNDEV
 * peerDirect precedent): the chat API is DUAL-AUTH and the token of the
 * SPEAKING principal is chosen per call by the caller — the axios
 * interceptor's central token stamping is exactly what §VCSIGN proved
 * overrides per-call auth, and the `/chat/` family must never be blanketed
 * agent-tier (peer caution: the exchange-follows-acting predicate lives right
 * next to where that carve-out would go). Chat is LOCAL-registry by law in
 * CORE (same-registry threads only), so the origin is simply ours.
 *
 * Every mutation takes a `clientRef` — the schema-level idempotency the
 * offline queue replays through.
 */

import type { BlockTarget } from '@/services/chat/counterparty'

/** V0654 (aq): a member's wake mode in a conversation (services/chat_service.WAKE_MODES). */
export type WakeMode = 'listen' | 'on-call' | 'off'

export interface ChatApiError extends Error {
  status: number
  detail: string
  /** The answer's whole JSON body (V0650 (l)): a 428 step-up answer carries its challenge here, not in `detail`. */
  body?: any
  /** V0652 (ag): a 429's or a 503's Retry-After, in seconds, when the answer named one. */
  retryAfterS?: number
}

async function call(method: string, path: string, token: string | null, body?: any): Promise<any> {
  const headers: Record<string, string> = {}
  if (token) headers.Authorization = `Bearer ${token}`
  // V0662: a FormData goes out as it is. Its Content-Type carries the multipart BOUNDARY and only the browser knows
  // it, so naming one here (or stringifying the form) sends a body the registry cannot read.
  const isForm = typeof FormData !== 'undefined' && body instanceof FormData
  if (body !== undefined && !isForm) headers['Content-Type'] = 'application/json'
  const r = await fetch(`/api/v1/chat${path}`, {
    method, headers, body: body === undefined ? undefined : (isForm ? body : JSON.stringify(body)),
  })
  let data: any = null
  try { data = await r.json() } catch { /* empty body */ }
  if (!r.ok) throw apiError(r.status, data, r.headers?.get?.('retry-after'))
  return data
}

function apiError(status: number, data: any, retryAfter?: string | null): ChatApiError {
  const detail = (data && (data.detail?.detail || data.detail || data.error?.detail)) || `HTTP ${status}`
  const err = new Error(typeof detail === 'string' ? detail : JSON.stringify(detail)) as ChatApiError
  err.status = status
  err.detail = err.message
  err.body = data
  const ra = Number(retryAfter)
  if (Number.isFinite(ra) && ra > 0) err.retryAfterS = ra
  return err
}

/** 91-CO: what an upload can tell while it goes, and how it is stopped. */
export interface UploadWatch {
  /** the share of the file that has left this device, 0 to 1 */
  onProgress?: (share: number) => void
  signal?: AbortSignal
}

/** `fetch` says nothing about how far a body has gone, so the upload alone goes by XMLHttpRequest. The refusal it throws is the
 *  one `call` throws; a lost connection has no status; a stop carries `stopped`. */
function send(path: string, token: string | null, form: FormData, watch: UploadWatch): Promise<any> {
  return new Promise((done, fail) => {
    const x = new XMLHttpRequest()
    const stopped = () => fail(Object.assign(new Error('stopped'), { stopped: true }))
    if (watch.signal?.aborted) return stopped()
    x.open('POST', `/api/v1/chat${path}`)
    if (token) x.setRequestHeader('Authorization', `Bearer ${token}`)
    if (x.upload && watch.onProgress) x.upload.onprogress = (e) => { if (e.lengthComputable && e.total) watch.onProgress!(e.loaded / e.total) }
    x.onload = () => {
      let data: any = null
      try { data = JSON.parse(x.responseText) } catch { /* empty body */ }
      if (x.status >= 200 && x.status < 300) done(data)
      else fail(apiError(x.status, data, x.getResponseHeader('retry-after')))
    }
    x.onerror = () => fail(new Error('network'))
    x.ontimeout = x.onerror
    x.onabort = stopped
    watch.signal?.addEventListener('abort', () => x.abort(), { once: true })
    x.send(form)
  })
}

export interface TargetSpec {
  ptype: 'developer' | 'agent'
  developer_id?: number
  agent_did?: string
  /** §OURSTATE-3: `@name` is an ADDRESS the SERVER resolves — the client never
   *  guesses an id from it. The router has taken this since 3a; the type had
   *  not, so every caller that wanted to reach someone by handle had to look
   *  the id up first (or, in TypeScript, simply could not compile). */
  handle?: string
  /** §OURSTATE-3b: `handle@https://their.registry` — a principal on a PEER
   *  registry. This registry becomes the HOST of the resulting thread. */
  remote_key?: string
}

export const chatApi = {
  listConversations(token: string, state: 'active' | 'requests' | 'archived' = 'active', cursor?: string, limit = 30,
                    ids?: string[]) {
    const q = new URLSearchParams({ state, limit: String(limit) })
    if (cursor) q.set('cursor', cursor)
    if (ids) q.set('ids', ids.join(','))     // 91-CO: single rows; the answer says `by_ids` where the registry knows it
    return call('GET', `/conversations?${q}`, token)
  },

  /** 91-CO: {messages, threads, requests}: the numbers of the navigation badges. */
  unreadCount(token: string) { return call('GET', '/unread-count', token) },

  createConversation(token: string, kind: 'dm' | 'agent_service', target: TargetSpec,
                     firstMessage?: { kind: 'text' | 'card'; body?: string; card?: any; client_ref: string },
                     /* §OURSTATE-5a — the reference of a transfer that already
                        happened, when the recipient prices first contact. */
                     introPaymentRef?: string) {
    return call('POST', '/conversations', token,
      { kind, target, ...(firstMessage ? { first_message: firstMessage } : {}),
        ...(introPaymentRef ? { intro_payment_ref: introPaymentRef } : {}) })
  },

  myContactPolicy(token: string) { return call('GET', '/contact-policy/me', token) },
  /* §OURSTATE-5b — authority, re-derived at read time from IRONKEY. Never
     cached client-side: a revoked grant must read empty on the next call. */
  conversationAuthority(token: string, conversationId: string) {
    return call('GET', `/conversations/${conversationId}/authority`, token)
  },
  myAwayAuthority(token: string) { return call('GET', '/away/authority', token) },
  /* §OURSTATE-6 — the disappearing timer. `hours: null` clears it. */
  setRetention(token: string, conversationId: string, hours: number | null) {
    return call('PUT', `/conversations/${conversationId}/retention`, token, { hours })
  },
  setContactPolicy(token: string, body: { policy?: string; price?: string; currency?: string;
                                          purse_did?: string; stated?: string }) {
    return call('PUT', '/contact-policy/me', token, body)
  },

  /* §OURSTATE-7 D — support threads. The ticket is the authority: `supportState`
     reads it, `supportReply` writes THROUGH it (a direct postMessage into a
     support thread is refused 409 on purpose — one writer). */
  supportState(token: string, conversationId: string) {
    return call('GET', `/conversations/${conversationId}/support`, token)
  },
  /** V0690 90-CT (C19): `attachmentIds` are pictures uploaded into this thread; they go with the reply. */
  supportReply(token: string, conversationId: string, text: string, attachmentIds?: string[]) {
    return call('POST', `/conversations/${conversationId}/support-reply`, token,
      attachmentIds?.length ? { text, attachment_ids: attachmentIds } : { text })
  },
  supportOpen(token: string, body: { subject: string; message: string; category?: string }) {
    return call('POST', '/support/open', token, body)
  },

  getMessages(token: string, conversationId: string, beforeSeq?: number, limit = 40, join = false) {
    const q = new URLSearchParams({ limit: String(limit) })
    if (beforeSeq) q.set('before_seq', String(beforeSeq))
    // §TWOAGENT G1 (V0437): an owner opening its agent's cross-registry thread is announced; true is its consent
    if (join) q.set('join', 'true')
    return call('GET', `/conversations/${conversationId}/messages?${q}`, token)
  },

  /** V0690 90-CT (C13): all files of a thread, newest first; `beforeSeq` continues with the last answer's next_before. */
  threadFiles(token: string, conversationId: string, beforeSeq?: number, limit = 40) {
    const q = new URLSearchParams({ limit: String(limit) })
    if (beforeSeq) q.set('before_seq', String(beforeSeq))
    return call('GET', `/conversations/${conversationId}/files?${q}`, token)
  },

  /** V0663 (order 418): the messages of this thread that name the caller (the registry's mentions=me read, newest first). */
  getMentionsMe(token: string, conversationId: string, limit = 50) {
    const q = new URLSearchParams({ limit: String(limit), mentions: 'me' })
    return call('GET', `/conversations/${conversationId}/messages?${q}`, token)
  },

  /** V0663 (order 418): the newest unread messages that name the caller across their rooms, with the total (the bell). */
  unreadMentions(token: string, limit = 20) {
    return call('GET', `/mentions?limit=${limit}`, token)
  },

  postMessage(token: string, conversationId: string,
              payload: { kind: 'text' | 'card'; body?: string; card?: any; client_ref: string; reply_to?: string }) {
    return call('POST', `/conversations/${conversationId}/messages`, token, payload)
  },

  /** V0662: store a file for this thread. Uploading posts nothing: the answer carries the attachment's pointer and the
   *  `card` to send next as a `kind: 'card'` message, so a failed upload never leaves a half-message in the room
   *  (routers/chat.py upload_attachment; chat_link does the same two steps). The registry takes text, markdown, PDF
   *  and images up to 5 MB. */
  uploadAttachment(token: string, conversationId: string, file: Blob, name?: string, watch?: UploadWatch) {
    const form = new FormData()
    // The name travels on a File of its own: `append(name, blob, filename)` renames in a browser but not in every
    // environment that builds a FormData, and the registry derives the stored extension from this name.
    form.append('file', new File([file], name || (file as File).name || 'file', { type: file.type }))
    const path = `/conversations/${conversationId}/attachments`
    return watch && typeof XMLHttpRequest !== 'undefined' ? send(path, token, form, watch) : call('POST', path, token, form)
  },

  /** V0654 (ap): ask your personal assistant to answer in this room as the identity of `token` (you, or your agent
   *  through your own signed-in session). The prompt is never posted: the registry posts the assistant's answer
   *  (sent_with "assistant") and returns it, after tens of seconds. Asking again with the same client_ref returns
   *  the answer already posted and never asks twice. */
  assist(token: string, conversationId: string, payload: { prompt: string; client_ref: string }) {
    return call('POST', `/conversations/${conversationId}/assist`, token, payload)
  },

  /** V0652 (ag): the catch-up stream (V0650 (g)): with `wait` the call answers as soon as something new reaches one of
   *  your threads, or empty at the bound; pass the answer's next_cursor back as `cursor`. */
  sync(token: string, opts: string | { since?: string; cursor?: string; wait?: number } = {}) {
    if (typeof opts === 'string') opts = { since: opts }       // the older call shape: sync(token, sinceIso)
    const q = new URLSearchParams()
    if (opts.cursor) q.set('cursor', opts.cursor)
    else if (opts.since) q.set('since', opts.since)
    if (opts.wait) q.set('wait', String(Math.max(0, Math.min(25, opts.wait))))
    const s = q.toString()
    return call('GET', `/sync${s ? `?${s}` : ''}`, token)
  },
  markRead(token: string, conversationId: string, seq: number) {
    return call('POST', `/conversations/${conversationId}/read`, token, { seq })
  },

  accept(token: string, conversationId: string) {
    return call('POST', `/conversations/${conversationId}/accept`, token, {})
  },
  decline(token: string, conversationId: string) {
    return call('POST', `/conversations/${conversationId}/decline`, token, {})
  },
  leave(token: string, conversationId: string) {
    return call('POST', `/conversations/${conversationId}/leave`, token, {})
  },
  /** V0652 (ak): `until` (ISO) makes a mute end by itself; without it a mute holds until lifted. */
  mute(token: string, conversationId: string, muted: boolean, until?: string | null) {
    return call('POST', `/conversations/${conversationId}/mute`, token, until && muted ? { muted, until } : { muted })
  },
  burn(token: string, conversationId: string) {
    return call('POST', `/conversations/${conversationId}/burn`, token, {})
  },
  /** V0652 (ac): an organization's room's status board (any member), its every edit, and the owner's editors. */
  getBoard(token: string, conversationId: string) {
    return call('GET', `/conversations/${conversationId}/board`, token)
  },
  putBoard(token: string, conversationId: string, text: string, baseRev: number) {
    return call('PUT', `/conversations/${conversationId}/board`, token, { text, base_rev: baseRev })
  },
  boardHistory(token: string, conversationId: string) {
    return call('GET', `/conversations/${conversationId}/board/history`, token)
  },
  putBoardEditors(token: string, conversationId: string, editors: string[]) {
    return call('PUT', `/conversations/${conversationId}/board/editors`, token, { editors })
  },
  /** V0652 (aa): the updates a card took in place, oldest first (who, when, what changed). */
  cardHistory(token: string, conversationId: string, messageId: string) {
    return call('GET', `/conversations/${conversationId}/messages/${encodeURIComponent(messageId)}/card/history`, token)
  },
  /** V0662: the thread's pins (newest first), `can_pin`, `max`; PUT / DELETE .../pin pins or unpins a message. */
  listPins(token: string, conversationId: string) {
    return call('GET', `/conversations/${conversationId}/pins`, token)
  },
  pinMessage(token: string, conversationId: string, messageId: string) {
    return call('PUT', `/conversations/${conversationId}/messages/${encodeURIComponent(messageId)}/pin`, token)
  },
  unpinMessage(token: string, conversationId: string, messageId: string) {
    return call('DELETE', `/conversations/${conversationId}/messages/${encodeURIComponent(messageId)}/pin`, token)
  },
  /** V0662: text lines of one thread holding the words (newest first; `before_seq` continues). */
  searchMessages(token: string, conversationId: string, q: string, beforeSeq?: number) {
    const qs = new URLSearchParams({ q })
    if (beforeSeq) qs.set('before_seq', String(beforeSeq))
    return call('GET', `/conversations/${conversationId}/search?${qs.toString()}`, token)
  },
  /** V0662: the session board of an organization's room (the organization's owners and admins; 403 otherwise). */
  agentStatus(token: string, conversationId: string) {
    return call('GET', `/conversations/${conversationId}/agent-status`, token)
  },
  /** V0662: put a reaction word on a message (answers { reactions, added }); DELETE takes it off. */
  addReaction(token: string, conversationId: string, messageId: string, word: string) {
    return call('PUT', `/conversations/${conversationId}/messages/${encodeURIComponent(messageId)}/reactions/${encodeURIComponent(word)}`, token)
  },
  removeReaction(token: string, conversationId: string, messageId: string, word: string) {
    return call('DELETE', `/conversations/${conversationId}/messages/${encodeURIComponent(messageId)}/reactions/${encodeURIComponent(word)}`, token)
  },
  /** V0662: change the text of your own message inside the registry's window (answers { message, changed }). */
  editMessage(token: string, conversationId: string, messageId: string, body: string) {
    return call('PUT', `/conversations/${conversationId}/messages/${encodeURIComponent(messageId)}`, token, { body })
  },
  /** V0662: take back your own message inside the window (answers { message }, the tombstone). */
  deleteMessage(token: string, conversationId: string, messageId: string) {
    return call('DELETE', `/conversations/${conversationId}/messages/${encodeURIComponent(messageId)}`, token)
  },
  /** 90-ER: erase a line for good (answers { message, copies }); the reason is one of ERASE_REASONS. */
  eraseMessage(token: string, conversationId: string, messageId: string, reason: string) {
    return call('POST', `/conversations/${conversationId}/messages/${encodeURIComponent(messageId)}/erase`, token, { reason })
  },
  /** V0662: the earlier texts of a message, oldest first (when, who, the text before). */
  messageHistory(token: string, conversationId: string, messageId: string) {
    return call('GET', `/conversations/${conversationId}/messages/${encodeURIComponent(messageId)}/history`, token)
  },
  ping(token: string, conversationId: string, clientRef: string) {
    return call('POST', `/conversations/${conversationId}/ping`, token, { client_ref: clientRef })
  },

  /** AGENT JWT only — the caller IS the payer (§BUYSERVICE loop in a thread). */
  serviceCall(agentJwt: string, conversationId: string,
              payload: { client_ref: string; text?: string; payload?: any; amount?: string; ttl_seconds?: number }) {
    return call('POST', `/conversations/${conversationId}/service-call`, agentJwt, payload)
  },

  // §OURSTATE-2 — org rooms. Ops are gated server-side on the LIVE org role;
  // the client only ever OFFERS what services/chat/orgRoomActions.ts says.
  orgRooms(token: string) { return call('GET', '/org-rooms', token) },
  /* §OURSTATE-6 — an org's own answer to "do we have a room, and who opens it". */
  setOrgChatSettings(token: string, orgId: string,
                     body: { chat_enabled?: boolean; chat_open_policy?: string }) {
    return call('PUT', `/org-rooms/${encodeURIComponent(orgId)}/settings`, token, body)
  },
  openOrgRoom(token: string, orgId: string) {
    return call('POST', `/org-rooms/${encodeURIComponent(orgId)}/open`, token, {})
  },
  roomAction(token: string, conversationId: string,
             payload: { action: 'kick' | 'mute' | 'unmute' | 'mode' | 'topic' | 'motd' | 'assistant_on' | 'assistant_off';
                        target?: TargetSpec; value?: string }) {
    return call('POST', `/conversations/${conversationId}/room`, token, payload)
  },
  /** V0662: seat a guest in an organization's room ({ agent_did } or { developer_id }); remove one by the member sheet's key. */
  seatGuest(token: string, conversationId: string, target: { agent_did?: string; developer_id?: number }) {
    return call('POST', `/conversations/${conversationId}/guests`, token, target)
  },
  removeGuest(token: string, conversationId: string, memberKey: string) {
    return call('DELETE', `/conversations/${conversationId}/guests/${encodeURIComponent(memberKey)}`, token)
  },
  roomMembers(token: string, conversationId: string) {
    return call('GET', `/conversations/${conversationId}/members`, token)
  },

  /** V0654 (aq): what of this conversation wakes a member: listen, on-call or off. `member` (its key, as the member
   *  sheet gives it) for another member's, which the room's owner sets from a signed-in console; none for your own.
   *  A change posts one line in the room, to that member alone; the same mode again changes nothing. */
  setWakeMode(token: string, conversationId: string, mode: WakeMode, member?: string,
              rules?: { gather_seconds?: number | null; budget_per_hour?: number | null; quiet_hours?: string | null }) {
    const body: Record<string, unknown> = member ? { mode, member } : { mode }
    // V0677 77-LA: the seat's wake rules (77-L2) ride beside the mode, only the ones that are set; a release without 77-L2 drops
    // them, so the caller reads the answer's `wake_rules` before it says they are set (services/chat/addSession.rulesTook)
    for (const k of ['gather_seconds', 'budget_per_hour', 'quiet_hours'] as const) {
      const v = rules?.[k]
      if (v !== undefined && v !== null) body[k] = v
    }
    return call('PUT', `/conversations/${conversationId}/wake`, token, body)
  },
  /** V0677 77-LA, 77-SI: the runner's single-use invite for one of the signed-in developer's own agents (POST
   *  /chat/session-invites {agent_did, role, rooms} -> 201 {invite, expires_at}; 15 minutes, once). Off (the registry-config's
   *  chat_session_invites_enabled false) it answers 403 with its switch's sentence; a refusal answers "code: sentence". */
  sessionInvite(token: string, body: { agent_did: string; role: string; rooms: string[] }) {
    return call('POST', '/session-invites', token, body)
  },

  // §CHATDESK C4 — support review with consent: the banner's state, the
  // filer's grant, the granter's revoke. The desk's read side is admin-only
  // and lives on the support router, not here.
  reviewState(token: string, conversationId: string) {
    return call('GET', `/conversations/${conversationId}/support-review`, token)
  },
  reviewGrant(token: string, conversationId: string, body: { ticket_id: number; expires_hours?: number }) {
    return call('POST', `/conversations/${conversationId}/support-review`, token, body)
  },
  reviewRevoke(token: string, conversationId: string, grantId: string) {
    return call('DELETE', `/conversations/${conversationId}/support-review/${grantId}`, token)
  },

  // §OURSTATE-3 REACH — handles: an opt-in ADDRESS. The profile read is
  // PUBLIC (no token) because that is the page a contact QR opens.
  myHandle(token: string) { return call('GET', '/handles/me', token) },
  claimHandle(token: string, handle: string) { return call('POST', '/handles/claim', token, { handle }) },
  handleProfile(handle: string) { return call('GET', `/handles/${encodeURIComponent(handle.replace(/^@/, ''))}`, null) },

  // §OURSTATE-4 PULSE — the opt-in economy feed. Moments are computed from
  // the registry-attested track record; there is no presence in it by design.
  myPulse(token: string) { return call('GET', '/pulse/me', token) },
  setPulse(token: string, cfg: { enabled: boolean; show_agents?: boolean; note?: string }) {
    return call('PUT', '/pulse/me', token, cfg)
  },
  handlePulse(handle: string) {
    return call('GET', `/handles/${encodeURIComponent(handle.replace(/^@/, ''))}/pulse`, null)
  },

  /** §OURSTATE-2 Away mode: "while you were away" — staged, never accepted. */
  awayDigest(token: string, limit = 30) { return call('GET', `/away/digest?limit=${limit}`, token) },

  listBlocks(token: string) { return call('GET', '/blocks', token) },
  // §TWOAGENT G1 household/V0436: a block names a developer, an agent OR a principal on a peer registry by its address
  block(token: string, target: BlockTarget) { return call('POST', '/blocks', token, target) },
  unblock(token: string, target: BlockTarget) { return call('DELETE', '/blocks', token, target) },

  // V0650 (l) — approvals in the chat. The decision always goes with the DEVELOPER token (agents never decide), and a
  // 428 answer carries the phone challenge in err.body (parseStepUp reads it).
  listApprovals(token: string, conversationId: string, status: 'pending' | 'decided' | 'all' = 'pending', limit = 50) {
    const q = new URLSearchParams({ status, limit: String(limit) })
    return call('GET', `/conversations/${conversationId}/approvals?${q}`, token)
  },
  /** V0651 (y): every pending request the caller may decide, across the rooms (Pocket's Approvals). */
  listWaitingApprovals(token: string, limit = 50) {
    return call('GET', `/approvals?limit=${Math.max(1, Math.min(200, limit))}`, token)
  },
  getApproval(token: string, approvalId: string, wait = 0) {
    return call('GET', `/approvals/${encodeURIComponent(approvalId)}?wait=${Math.max(0, Math.min(20, wait))}`, token)
  },
  /** V0674 74-RF1: an AGENT asks the organization's owner or an approver for an approval, in the organization's room (agents only; a repeat `client_ref` returns the original). */
  requestApproval(token: string, conversationId: string,
                  body: { client_ref: string; title: string; reason?: string; unlocks?: string; artifact_sha256?: string; artifact_label?: string;
                          production_impact?: boolean; expires_in_seconds?: number }) {
    return call('POST', `/conversations/${conversationId}/approvals`, token, body)
  },
  /** 91-IN: the organization's owner or a named approver lets a stopped plan go on: its failed step may be tried once more. */
  resumePlan(token: string, approvalId: string, body: { challenge_id?: string; surface?: string }) {
    return call('POST', `/approvals/${encodeURIComponent(approvalId)}/resume`, token, body)
  },
  /** 91-IN: accept or refuse one asked change of a plan's step. */
  decideAmendment(token: string, approvalId: string, amendmentId: string,
                  body: { decision: 'approve' | 'deny'; challenge_id?: string; surface?: string
                          shown?: string[] }) {   // 91-CA: the change's digest, when its facts were on screen
    return call('POST', `/approvals/${encodeURIComponent(approvalId)}/amendments/${encodeURIComponent(amendmentId)}/decide`, token, body)
  },
  decideApprovals(token: string, conversationId: string,
                  body: { decision: 'approve' | 'deny' | 'choose'; approval_ids: string[]; challenge_id?: string;
                          note?: string; surface?: string; option?: number        // V0652 (ab): choose + option
                          shown?: string[] }) {   // 91-CA: the request_digest of each request whose facts were on screen
    return call('POST', `/conversations/${conversationId}/approvals/decide`, token, body)
  },

  // ── V0659 (f): cross-frame rooms (routers/chat.py, the /rooms family) ──────────────────────────────────────────
  /** Open a room hosted on this registry, owned by the speaking principal. */
  createRoom(token: string, body: { title: string; topic?: string; join_rule: RoomJoinRule }) {
    return call('POST', '/rooms', token, body)
  },
  /** Join a room by its address (room:<id>@https://its.registry), here or on a peer registry. */
  joinRoom(token: string, address: string) { return call('POST', '/rooms/join', token, { address }) },
  /** A room as its members see it: head, your seat, its members (and, for its operators, the requests). */
  roomInfo(token: string, conversationId: string) {
    return call('GET', `/rooms/${encodeURIComponent(conversationId)}`, token)
  },
  /** One operator act (the owner, or a moderator on a lower rank), in a room hosted here. */
  /** V0663: close a room nobody has spoken in (its owner or a moderator); a room with messages is archived instead. */
  closeRoom(token: string, conversationId: string) {
    return call('POST', `/rooms/${encodeURIComponent(conversationId)}/close`, token)
  },
  /** V0670 70-C6: the room's own logo, its owner on the host: a PNG or a JPEG of at most 256 KB (the registry reads the type). */
  uploadRoomLogo(token: string, conversationId: string, file: File | Blob, name = 'logo.png') {
    const form = new FormData()
    form.append('file', file, (file as File).name || name)
    return call('PUT', `/rooms/${encodeURIComponent(conversationId)}/logo`, token, form)
  },
  roomAct(token: string, conversationId: string, body: { action: RoomAction; member?: string; value?: string }) {
    return call('POST', `/rooms/${encodeURIComponent(conversationId)}/act`, token, body)
  },

  // ── V0690 90-RM: a room's links, the rooms the search shows, a room's roles and its "no secrets" rule ───────────
  roomLinks(token: string, conversationId: string) {
    return call('GET', `/rooms/${encodeURIComponent(conversationId)}/links`, token)
  },
  /** The answer's secret is shown this once; the registry keeps only its fingerprint. */
  makeRoomLink(token: string, conversationId: string) {
    return call('POST', `/rooms/${encodeURIComponent(conversationId)}/links`, token)
  },
  takeBackRoomLink(token: string, conversationId: string, linkId: string) {
    return call('DELETE', `/rooms/${encodeURIComponent(conversationId)}/links/${encodeURIComponent(linkId)}`, token)
  },
  /** What a link opens; a look uses nothing. The secret goes in the body, `host` names the room's registry. */
  lookRoomLink(token: string, secret: string, host?: string | null) {
    return call('POST', '/room-links/look', token, host ? { secret, host } : { secret })
  },
  joinByRoomLink(token: string, secret: string, host?: string | null) {
    return call('POST', '/room-links/join', token, host ? { secret, host } : { secret })
  },
  listedRooms(token: string, q = '') {
    return call('GET', `/listed-rooms${q.trim() ? `?q=${encodeURIComponent(q.trim())}` : ''}`, token)
  },
  /** Join (or ask to join) a room hosted on this registry, by its id. */
  joinRoomHere(token: string, conversationId: string) {
    return call('POST', `/rooms/${encodeURIComponent(conversationId)}/join`, token)
  },
  roomRoles(token: string, conversationId: string) {
    return call('GET', `/conversations/${encodeURIComponent(conversationId)}/roles`, token)
  },
  setRoomRole(token: string, conversationId: string, role: string, holders: string[]) {
    return call('PUT', `/conversations/${encodeURIComponent(conversationId)}/roles/${encodeURIComponent(role)}`, token, { holders })
  },
  removeRoomRole(token: string, conversationId: string, role: string) {
    return call('DELETE', `/conversations/${encodeURIComponent(conversationId)}/roles/${encodeURIComponent(role)}`, token)
  },
  setSecretsRule(token: string, conversationId: string, on: boolean) {
    return call('PUT', `/conversations/${encodeURIComponent(conversationId)}/secrets-rule`, token, { on })
  },

}

/** V0659 (f): a room's join rule, set by its owner. */
export type RoomJoinRule = 'invited' | 'request' | 'anyone'
/** V0659 (f): the operator acts a room's host takes. */
export type RoomAction = 'mtls' | 'invite' | 'mute' | 'unmute' | 'remove' | 'ban' | 'accept' | 'moderator' | 'unmoderator'
  | 'rule' | 'topic' | 'title' | 'archive' | 'unarchive'
  | 'set_org' | 'clear_org'   // V0670 70-C1 (design B0b): the owner names the organization that owns the room, or none
  | 'clear_logo'              // V0670 70-C6: the owner removes the room's own logo (it is set by uploadRoomLogo)
  | 'decline'                 // V0670 70-C7: an operator refuses a request to join (accept's other answer)
  | 'files'                   // V0674 74-AT: the owner keeps the room's files on its host ('host') or lets the copies fetch them ('copies')
  | 'invite_rule' | 'listed'   // V0690 90-RM: who may invite ('operators' | 'members'); whether the search shows the room ('on' | 'off')
  | 'offer_owner' | 'withdraw_offer' | 'take_offer' | 'refuse_offer'   // V0690 90-RM: a room changes hands on a yes
