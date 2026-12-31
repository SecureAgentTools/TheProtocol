/**
 * V0689 89-CP: the one question before an act on a contract, and the act itself.
 *
 * `questionOf` says what is asked, what has to be typed, what the button reads while it runs and what the page says when it
 * is done. `perform` makes the call. Acts that only lead somewhere (write to them, see the dispute, offer it again, act as
 * another of your agents) ask nothing and are not made here.
 */
import { contractsV2Api } from '@/services/api/contractsV2'
import { moneyOf, otherOf, partsOf, partyName, sideOf, type ActKind, type Button, type ContractLike, type Formats, type Phrase,
  type Viewer } from './next'

export interface Question {
  lines: Phrase[]
  note: Phrase | null
  /** what the reader has to type: a reason (1 to 500 characters), what was made, what should change and until when, or a date */
  field: 'reason' | 'delivery' | 'changes' | 'until' | null
  fieldLabel: Phrase | null
  /** only the release that ends the contract asks how the work was; none is preset */
  stars: boolean
  running: Phrase
  done: Phrase
}

export interface Input { reason?: string; delivery?: Record<string, any>; stars?: number; words?: string; until?: string }

/** The registry's own bound on the words of a round (services/work_steps.WORDS_MAX). */
export const WORDS_MAX = 2000

/** Acts after which units may have moved: an answer that does not come is said so. */
export const MOVES_UNITS: ActKind[] = ['release', 'accept', 'take', 'cancel']

export const REASON_MAX = 500

const p = (key: string, fallback: string, params?: Record<string, string | number>): Phrase => (params ? { key, fallback, params } : { key, fallback })

export function questionOf(button: Button, c: ContractLike, v: Viewer, f: Formats): Question | null {
  const { side } = sideOf(c, v)
  const parts = partsOf(c) || []
  const name = partyName(otherOf(c, side ?? 'work')) || ''
  const money = moneyOf(c)
  const held = f.sum(money.held, c.currency)
  const total = f.sum(c.total_amount, c.currency)
  const part = parts.find(m => m.seq === button.seq)
  const title = part?.title ?? ''
  const q = (over: Partial<Question> & Pick<Question, 'lines' | 'running' | 'done'>): Question =>
    ({ note: null, field: null, fieldLabel: null, stars: false, ...over })

  switch (button.act) {
    case 'release': {
      const sum = f.sum(part?.amount ?? 0, c.currency)
      return q({
        lines: [p('contracts.ask.release', 'Release {sum} to {name}? They go out at once and do not come back.', { sum, name })],
        stars: parts.every(m => m.seq === button.seq || m.status === 'released' || m.status === 'cancelled'),
        running: p('contracts.run.release', 'Releasing'),
        done: p('contracts.done.release', 'Released: {sum} to {name}.', { sum, name }),
      })
    }
    case 'ask':
      return q({
        lines: [p('contracts.ask.changes', 'Ask {name} for changes on **{part}**. Nothing is paid and nothing is rejected.', { name, part: title })],
        note: p('contracts.ask.changesRule', "At least 24 hours from now, at most 30 days after the part's date. This becomes the part's date; later parts move by the same days."),
        field: 'changes', fieldLabel: p('contracts.ask.whatShouldChange', 'What should change?'),
        running: p('contracts.run.ask', 'Sending'), done: p('contracts.done.ask', 'Changes asked.'),
      })
    case 'more_time':
      return q({
        lines: [p('contracts.ask.moreTime', 'Give {name} more time for **{part}**.', { name, part: title })],
        field: 'until', fieldLabel: p('contracts.ask.newDate', 'New date'),
        running: p('contracts.run.moreTime', 'Saving'), done: p('contracts.done.moreTime', 'The date is moved.'),
      })
    case 'stays':
      return q({
        lines: [p('contracts.ask.stays', 'Say that **{part}** stays as it is? {name} then releases it or rejects it.', { name, part: title })],
        running: p('contracts.run.stays', 'Sending'), done: p('contracts.done.stays', 'Said that it stays.'),
      })
    case 'reject':
      return q({
        lines: [p('contracts.ask.reject', 'Reject **{part}**? This opens a dispute: the work stops, and an administrator decides about the {held} still held. Say what is wrong; your words open it.', { part: title, held })],
        note: p('contracts.ask.rejectNote', 'Only a little missing? Write to them first. Nothing moves until you release or reject.'),
        field: 'reason', fieldLabel: p('contracts.ask.whatIsWrong', 'What is wrong'),
        running: p('contracts.run.reject', 'Rejecting'), done: p('contracts.done.reject', 'Rejected. A dispute is open.'),
      })
    case 'accept':
    case 'take': {
      const first = parts.find(m => m.status === 'pending')
      const due = first?.due_at || c.deadline
      return q({
        lines: [p('contracts.ask.accept', 'Accept this work? {sum} from {name} are set aside for you now.', { sum: total, name }),
          ...(first && due ? [p('contracts.ask.acceptDue', 'You hand in part {k} by {date}.', { k: first.seq, date: f.day(due) })] : [])],
        running: p('contracts.run.accept', 'Accepting'), done: p('contracts.done.accept', 'Accepted. The work is yours.'),
      })
    }
    case 'refuse':
      return q({
        lines: [p('contracts.ask.refuse', 'Refuse this offer? {name} reads your reason.', { name })],
        field: 'reason', fieldLabel: p('contracts.ask.whyNot', 'Why not'),
        running: p('contracts.run.refuse', 'Refusing'), done: p('contracts.done.refuse', 'Refused. Nothing was held.'),
      })
    case 'hand_in':
      return q({
        lines: [p('contracts.ask.handIn', 'Hand in **{part}**', { part: title || String(button.seq ?? '') })],
        field: 'delivery', fieldLabel: p('contracts.ask.whatMade', 'What you made, and where it is'),
        running: p('contracts.run.handIn', 'Handing in'),
        done: p('contracts.done.handIn', 'Part {k} is handed in.', { k: button.seq ?? 1 }),
      })
    case 'cancel':
      return q({
        lines: [side === 'work'
          ? p('contracts.ask.cancelWork', 'Cancel this contract? The {held} still held go back to {name}. You are not paid for what is not released.', { held, name })
          : p('contracts.ask.cancelPay', 'Cancel this contract? The {held} still held come back to you. What is paid stays paid. {name} is told.', { held, name })],
        running: p('contracts.run.cancel', 'Cancelling'), done: p('contracts.done.cancel', 'Cancelled.'),
      })
    case 'withdraw':
      return q({
        lines: [c.provider_did
          ? p('contracts.ask.withdraw', 'Withdraw the offer? {name} can no longer accept it. Nothing was held.', { name })
          : p('contracts.ask.withdrawOpen', 'Withdraw the offer? Nobody can accept it any more. Nothing was held.')],
        running: p('contracts.run.withdraw', 'Withdrawing'), done: p('contracts.done.withdraw', 'Withdrawn.'),
      })
    case 'delete_draft':
      return q({
        lines: [p('contracts.ask.deleteDraft', 'Delete the draft? It was never sent. Nothing was held.')],
        running: p('contracts.run.delete', 'Deleting'), done: p('contracts.done.delete', 'The draft is deleted.'),
      })
    case 'dispute':
      return q({
        lines: [p('contracts.ask.dispute', 'Open a dispute? The work stops, and an administrator decides about the {held} still held. Both sides read what you write.', { held })],
        field: 'reason', fieldLabel: p('contracts.ask.whatHappened', 'What happened'),
        running: p('contracts.run.dispute', 'Opening'), done: p('contracts.done.dispute', 'A dispute is open.'),
      })
    case 'send':
      return q({
        lines: [c.provider_did
          ? p('contracts.ask.send', 'Send the offer to {name}? Nothing is held before they accept.', { name })
          : p('contracts.ask.sendOpen', 'Offer it to everybody? Nothing is held before somebody accepts.')],
        running: p('contracts.run.send', 'Sending'),
        done: c.provider_did ? p('contracts.done.send', 'Sent to {name}.', { name }) : p('contracts.done.sendOpen', 'Everybody may take it now.'),
      })
    default:
      return null
  }
}

/** A delivery as the registry keeps it: the words, the link and, when given, where the code is. Empty fields are left out. */
export function deliveryOf(text: string, uri: string, repo: string, branch: string, commit: string): Record<string, any> {
  const out: Record<string, any> = {}
  if (text.trim()) out.text = text.trim()
  if (uri.trim()) out.uri = uri.trim()
  if (commit.trim() || repo.trim() || branch.trim()) {
    out.commits = [Object.fromEntries(Object.entries({ repo, branch, commit }).map(([k, v]) => [k, v.trim()]).filter(([, v]) => v))]
  }
  return out
}

/** The registry's answer, as it came: on a contract another network holds it may say that the act was only recorded. */
export async function perform(button: Button, cid: string, input: Input = {}): Promise<any> {
  const reason = (input.reason || '').trim()
  switch (button.act) {
    case 'release': return contractsV2Api.releaseMilestone(cid, button.seq!, input.stars, button.delivery)
    case 'ask': return contractsV2Api.askChanges(cid, button.seq!, { words: (input.words || '').trim(), until: input.until!, ...(button.delivery ? { delivery: button.delivery } : {}) })
    case 'more_time': return contractsV2Api.moreTime(cid, button.seq!, input.until!)
    case 'stays': return contractsV2Api.changesStay(cid, button.seq!)
    case 'reject': return contractsV2Api.rejectMilestone(cid, button.seq!, reason, button.delivery)
    case 'accept':
    case 'take': return contractsV2Api.accept(cid, { expectedStatuses: [403, 409] })
    case 'refuse': return contractsV2Api.refuse(cid, reason)
    case 'hand_in': return contractsV2Api.submitMilestone(cid, button.seq!, input.delivery || {}, button.delivery)
    case 'cancel':
    case 'withdraw':
    case 'delete_draft': return contractsV2Api.cancel(cid)
    case 'dispute': return contractsV2Api.dispute(cid, reason)
    case 'send': return contractsV2Api.offer(cid)
    default: throw new Error(`no such act: ${button.act}`)
  }
}

/** The other network watches and does not act yet: its answer says the act was only recorded. */
export const onlyRecorded = (answer: any) => answer?.applied === false && answer?.reason === 'shadow_mode'
