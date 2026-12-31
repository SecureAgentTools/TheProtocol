/**
 * V0689 89-LI: a line that was typed and not sent belongs to the account and the sender it was typed for.
 *
 * This device keeps two kinds (localStorage): the line in the box, one per account, sender ("you" or an agent's DID) and thread,
 * and the lines that wait for the network, each with its account and sender. Signing out forgets both. What an older page kept
 * without an account is deleted: nobody can tell whose it was.
 */
const DRAFT = 'os_line|'          // os_line|<account>|<sender>|<conversation>
const QUEUE = 'os_outbox'
const OLD_DRAFT = 'os_draft_'
const ASKS = 'ourchat.assistAsks.'  // services/chat/assistOn.ts: typed requests to the assistant, for this browser session

export interface WaitingLine {
  account: string
  sender: string
  conversationId: string
  payload: { kind: 'text'; body: string; client_ref: string; reply_to?: string }
  /** 91-CO: it left this device and no answer came back: it may be in the thread (absent: it never left) */
  lost?: boolean
}

function local(): Storage | null {
  try { return typeof localStorage !== 'undefined' ? localStorage : null } catch { return null }
}

function keys(kv: Storage, prefix: string): string[] {
  const out: string[] = []
  for (let i = 0; i < kv.length; i++) {
    const k = kv.key(i)
    if (k && k.startsWith(prefix)) out.push(k)
  }
  return out
}

const draftKey = (account: string, sender: string, conversationId: string) => `${DRAFT}${account}|${sender}|${conversationId}`

export function readDraft(account: string, sender: string, conversationId: string): string {
  try { return local()?.getItem(draftKey(account, sender, conversationId)) || '' } catch { return '' }
}

/** Keep the line; an empty one leaves nothing stored. */
export function writeDraft(account: string, sender: string, conversationId: string, text: string): void {
  if (!account || !sender || !conversationId) return
  try {
    if (text) local()?.setItem(draftKey(account, sender, conversationId), text)
    else local()?.removeItem(draftKey(account, sender, conversationId))
  } catch { /* a full or blocked storage: the line holds for this page only */ }
}

function wellFormed(x: any): x is WaitingLine {
  return !!x && typeof x.account === 'string' && !!x.account && typeof x.sender === 'string' && !!x.sender
    && typeof x.conversationId === 'string' && typeof x.payload?.client_ref === 'string'
}

export function readQueue(): WaitingLine[] {
  try {
    const q = JSON.parse(local()?.getItem(QUEUE) || '[]')
    return Array.isArray(q) ? q.filter(wellFormed) : []
  } catch { return [] }
}

export function writeQueue(lines: WaitingLine[]): void {
  try {
    if (lines.length) local()?.setItem(QUEUE, JSON.stringify(lines))
    else local()?.removeItem(QUEUE)
  } catch { /* full or blocked */ }
}

export function queueLine(line: WaitingLine): void {
  writeQueue([...readQueue(), line])
}

/** A burned thread leaves no typed line of this account on this device. */
export function forgetDrafts(account: string, conversationId: string): void {
  const kv = local()
  if (!kv || !account || !conversationId) return
  try {
    for (const k of keys(kv, `${DRAFT}${account}|`)) if (k.endsWith(`|${conversationId}`)) kv.removeItem(k)
  } catch { /* blocked */ }
}

/** What an older page kept without an account goes. */
export function dropOldLines(): void {
  const kv = local()
  if (!kv) return
  try {
    for (const k of keys(kv, OLD_DRAFT)) kv.removeItem(k)
    if (kv.getItem(QUEUE) !== null) writeQueue(readQueue())
  } catch { /* blocked */ }
}

/** Signing out: whoever signs in next finds nothing. */
export function forgetTypedLines(): void {
  try {
    const kv = local()
    if (kv) {
      for (const k of [...keys(kv, DRAFT), ...keys(kv, OLD_DRAFT)]) kv.removeItem(k)
      kv.removeItem(QUEUE)
    }
    if (typeof sessionStorage !== 'undefined') for (const k of keys(sessionStorage, ASKS)) sessionStorage.removeItem(k)
  } catch { /* blocked */ }
}
