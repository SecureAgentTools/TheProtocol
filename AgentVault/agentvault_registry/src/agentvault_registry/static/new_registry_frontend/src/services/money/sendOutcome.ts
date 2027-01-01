import { isLedgerRefusalAsItCame, routeCameBackSentence } from '@/services/api/ledgerRefusal'

/**
 * §FESUITE (2026-10-05): what a failed value-moving request tells the person who pressed. A response below 500 is the
 * server's answer: the request was refused and nothing moved (a 4xx), so the next press is a new request. No response at
 * all (a network error, a timeout, an abort) or a 5xx is NOT an answer: the registry or the TEG behind it could not say,
 * and the value may have moved (a late TEG answer is a 503). That outcome is unknown, never "failed": a person told
 * "Send failed" presses again, and a second press with a new Idempotency-Key is a second payment. An unknown outcome keeps
 * the request's key, so pressing again asks once more and the server answers from its claim instead of paying twice.
 */
export type FailedSendOutcome = 'refused' | 'unknown' | 'not_sent'

/** V0689 89-NT: the registry could not keep this press's key and did not send it (services/payout_outcome.py NOT_SENT). It says nothing
 *  about an earlier press: the key stays, and pressing again counts once. */
export const NOT_SENT = '(not sent)'

/**
 * §REPATLANE-5 (V0606): an answer below 500 that is no refusal. The registry answers some sends whose money may have moved
 * with a 4xx (an FX route's "(outcome not known): nothing refunded, held" is a 409), and a send while an earlier one under
 * the same key still runs with a 422. Read as a refusal, the next press got a NEW key and sent the payment a second time.
 * These sentences are the payout lane's (services/payout_outcome.py _MOVED and _CLAIMED, pinned the same by a test): a 4xx
 * carrying one is unknown, so the key stays and the server answers the repeat with what the earlier send left.
 */
export const MAY_HAVE_MOVED = [
  '(outcome not known)',
  'the ingress is parked at the gateway',
  'failed post-conversion',
  'partial commit',
  'core swap did not complete',
] as const
export const STILL_CLAIMED = ['is claimed on this endpoint', 'already in progress'] as const

function answerText(e: unknown): string {
  const data = (e as { response?: { data?: unknown } } | null)?.response?.data
  if (data === undefined || data === null) return ''
  if (typeof data === 'string') return data
  try {
    return JSON.stringify(data)
  } catch {
    return ''
  }
}

export function failedSendOutcome(e: unknown): FailedSendOutcome {
  const status = (e as { response?: { status?: unknown } } | null)?.response?.status
  const low = answerText(e).toLowerCase()
  const held = [...MAY_HAVE_MOVED, ...STILL_CLAIMED].some(s => low.includes(s))
  if (!held && low.includes(NOT_SENT)) return 'not_sent'
  if (typeof status === 'number' && status >= 400 && status < 500) {
    return held ? 'unknown' : 'refused'
  }
  // §LEDGERGATE: the TEG's ledger gate answered, and its answer is that nothing moved (a 503 passed on whole); or the
  // route's own answer that the payment came back (V0605)
  return isLedgerRefusalAsItCame(e) || routeCameBackSentence(e) !== null ? 'refused' : 'unknown'
}

/** V0688 87-FU: the registry's own sentence on a failed send, '' when it gave none (no answer at all, or an answer with no sentence in
 *  it). The API client has turned an object detail into its sentence by now (services/api/client.ts). */
export function registrySentence(e: unknown): string {
  const detail = (e as { response?: { data?: { detail?: unknown } } } | null)?.response?.data?.detail
  if (typeof detail !== 'string') return ''
  const said = detail.replace(/\s+/g, ' ').trim()
  return said.startsWith('{') ? '' : said.slice(0, 300)
}

/** V0688 87-FU: the "outcome unknown" text, and the registry's own sentence beside it where there is one: a send the registry answered
 *  with a sentence of its own (the key still stays, so pressing again never pays twice) tells the person what it said. */
export function unknownOutcomeText(base: string, e: unknown): string {
  const said = registrySentence(e)
  return said && !base.includes(said) ? `${base} ${said}` : base
}

/** V0689 89-NT: a 2xx answer that says the send failed (/teg/send passes a rail's "failed" on, the rail's answer under `detail`); null
 *  for any other answer. It is a refusal only where the rail says that nothing moved. */
export function failedAnswer(answer: unknown): { outcome: FailedSendOutcome; said: string } | null {
  const a = answer as { status?: unknown; detail?: unknown } | null | undefined
  if (!a || typeof a !== 'object' || String(a.status ?? '').toLowerCase() !== 'failed') return null
  const d = (a.detail && typeof a.detail === 'object' ? a.detail : a) as { error_message?: unknown }
  const said = typeof d.error_message === 'string' ? d.error_message : ''
  const low = said.toLowerCase()
  return { outcome: low.includes('(no funds moved)') && !low.includes('(outcome not known)') ? 'refused' : 'unknown', said }
}

/** 92-UK2: the registry forgets a key after 24 hours. A tab (or a phone app) that was never closed forgets it an hour before, with
 *  everything said about it: a later press is a new request. */
export const KEY_LIFE_MS = 23 * 60 * 60 * 1000

/** how often a person signed out in this tab: a key taken before the last sign-out is nobody's any more */
let signOuts = 0
/** what keeps keys in memory beyond one page (keptSend) says here how to drop them */
const inMemory: (() => void)[] = []
export function onSendKeysForgotten(drop: () => void): void {
  inMemory.push(drop)
}

/** One key per request: the same recipient, amount and memo keep it until the server has answered (a success or a
 *  refusal); anything else gets a new one.
 *  V0689 89-NT: once an answer under a key was not known, that request keeps its key until an answer says what became of it (`answered`);
 *  a later refusal is about the later press only. With a `name`, the keys not answered yet are kept for this tab and survive a reload. */
export class SendKey {
  private intent = ''
  /** request -> [its key, whether an earlier answer under it was not known, when the key was made] */
  private open: Record<string, [string, boolean, number]>
  private born = signOuts

  constructor(private readonly mint: () => string, private readonly name = '') {
    this.open = this.load()
  }

  for(intent: string): string {
    this.signedOutSince()
    this.forgetOld()
    this.intent = intent
    const kept = this.open[intent]
    if (kept) return kept[0]
    // a key that was never answered "not known" belongs to the request on the screen alone
    for (const [other, [, lost]] of Object.entries(this.open)) if (!lost) delete this.open[other]
    const key = this.mint()
    this.open[intent] = [key, false, Date.now()]
    this.save()
    return key
  }

  /** the server answered what became of the request (a success, or a proven refusal of it): the next press is a new request */
  answered(): void {
    if (this.signedOutSince()) return
    delete this.open[this.intent]
    this.intent = ''
    this.save()
  }

  /** A press under the current key failed; `now` is what its own answer says (failedSendOutcome). 'unknown' as soon as any answer under
   *  this key was; a 'refused' returned here ends the key; 'not_sent' leaves it as it was. */
  failed(now: FailedSendOutcome): FailedSendOutcome {
    if (this.signedOutSince()) return now
    const kept = this.open[this.intent]
    if (now === 'not_sent') return kept?.[1] ? 'unknown' : 'not_sent'
    if (now === 'refused' && !kept?.[1]) {
      this.answered()
      return 'refused'
    }
    if (kept) {
      kept[1] = true
      this.save()
    }
    return 'unknown'
  }

  /** true when a sign-out came since these keys were taken: they are dropped, and nothing of them is written again */
  private signedOutSince(): boolean {
    if (this.born === signOuts) return false
    this.born = signOuts
    this.intent = ''
    this.open = {}
    return true
  }

  private forgetOld(): void {
    const oldest = Date.now() - KEY_LIFE_MS
    const old = Object.entries(this.open).filter(([, [, , made]]) => made <= oldest)
    if (!old.length) return
    for (const [intent] of old) delete this.open[intent]
    this.save()
  }

  private load(): Record<string, [string, boolean, number]> {
    const out: Record<string, [string, boolean, number]> = {}
    if (!this.name) return out
    try {
      const kept: unknown = JSON.parse(window.sessionStorage.getItem(`tp.send.${this.name}`) || '{}')
      // what is still here was never answered (the page went before it was): not known
      for (const [intent, entry] of Object.entries(kept as Record<string, unknown>)) {
        // [key, when it was made]; a bare key was written before the time was kept with it, and its age starts now
        const [key, made] = Array.isArray(entry) ? entry : [entry, Date.now()]
        if (typeof key === 'string' && typeof made === 'number') out[intent] = [key, true, made]
      }
    } catch {
      /* no storage, or nothing readable in it: the keys live as long as the page */
    }
    return out
  }

  private save(): void {
    if (!this.name) return
    try {
      const keys = Object.fromEntries(Object.entries(this.open).map(([intent, [key, , made]]) => [intent, [key, made]]))
      if (Object.keys(keys).length) window.sessionStorage.setItem(`tp.send.${this.name}`, JSON.stringify(keys))
      else window.sessionStorage.removeItem(`tp.send.${this.name}`)
    } catch {
      /* no storage: the keys live as long as the page */
    }
  }
}

/** V0689 89-NT: the send keys this tab keeps (their entries name receiver, amount and memo) go when the person signs out, so the next person
 *  in the same tab finds none. A session that ends by itself keeps them: the same person signs in again and presses once more, and it must
 *  count once. */
export function forgetSendKeys(): void {
  signOuts++
  inMemory.forEach(drop => drop())
  try {
    for (const name of Object.keys(window.sessionStorage)) if (name.startsWith('tp.send.')) window.sessionStorage.removeItem(name)
  } catch {
    /* no storage: nothing was kept */
  }
}

/** §REPATLANE-7: the header the registry puts on an answer it gives again under the same Idempotency-Key (the payment an
 *  earlier press already made, answered again; nothing moved a second time). */
export const REPLAYED_HEADER = 'idempotent-replayed'

/** The answer, marked `replayed: true` when the registry says it is an earlier request's own (axios headers or a plain
 *  object; any other shape is left as it came). */
export function markReplayed<T>(data: T, headers: unknown): T {
  let v: unknown
  const h = headers as { get?: (k: string) => unknown } & Record<string, unknown> | null | undefined
  if (h && typeof h.get === 'function') v = h.get(REPLAYED_HEADER)
  if (v === undefined && h && typeof h === 'object') v = h[REPLAYED_HEADER] ?? h['Idempotent-Replayed']
  if (String(v ?? '').toLowerCase() === 'true' && data && typeof data === 'object' && !Array.isArray(data)) {
    return { ...(data as object), replayed: true } as T
  }
  return data
}

/** The answer is an earlier press's own payment, given again (markReplayed). */
export function answeredAgain(answer: unknown): boolean {
  return !!answer && typeof answer === 'object' && (answer as { replayed?: unknown }).replayed === true
}

/** §REPATLANE-7: the reference of a sent payment. /teg/send answers it as `transfer_id` (SmartSendResponse) and keeps the
 *  inner endpoint's answer under `detail`; the console read `transaction_id`, which it never carries, so every send said
 *  "confirmed" instead of its reference, and a receipt (the one a priced contact opens its thread with) had none. */
export function sendReference(answer: unknown): string {
  if (!answer || typeof answer !== 'object') return ''
  const a = answer as Record<string, unknown>
  const d = (a.detail && typeof a.detail === 'object' ? a.detail : {}) as Record<string, unknown>
  for (const v of [a.transfer_id, a.transaction_id, d.transaction_id, d.transfer_id, d.swap_id]) {
    if (typeof v === 'string' && v.trim()) return v.trim()
  }
  return ''
}
