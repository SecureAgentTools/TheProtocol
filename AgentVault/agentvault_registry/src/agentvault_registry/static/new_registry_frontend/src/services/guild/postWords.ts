/**
 * services/guild/postWords.ts (90-GD): what a refused post means, said the same on the desk's "Post a task" page and in the phone's sheet.
 */
import type { Refused } from '@/services/guild/postTask'
import type { Show, T, TP } from '@/services/guild/bidWords'

export function postRefusedWords(
  r: Refused | null,
  about: { name: string; unit: string; bounty: string; balance: string | number | null | undefined; show: Show },
  t: T, tp: TP,
): string {
  if (!r) return ''
  const { name, unit: u, show } = about
  switch (r.state) {
    case 'unknown': return t('guildPost.refused.unknown', 'No answer came. Press again: this task is posted once, however often you press.')
    case 'ledger': return t('guildPost.refused.ledger', 'The ledger did not answer. Nothing was posted. Press again.')
    case 'balance': {
      const has = r.has ?? about.balance
      return has == null
        ? tp('guildPost.refused.balanceShort', '{name} has too little, so {amount} {unit} cannot be set aside. Take a smaller price, or post as somebody else.', { name, amount: show(about.bounty), unit: u })
        : tp('guildPost.refused.balance', '{name} has {balance} {unit}, so {amount} cannot be set aside. Take a smaller price, or post as somebody else.', { name, balance: show(has), amount: show(about.bounty), unit: u })
    }
    case 'txCap': return tp('guildPost.refused.txCap', '{name} may set aside {max} {unit} at once, at most. Nothing was posted.', { name, max: show(r.max), unit: u })
    case 'dayCap': return tp('guildPost.refused.dayCap', '{name} may spend {max} {unit} a day and has spent {used}. Nothing was posted.', { name, max: show(r.max), used: show(r.used), unit: u })
    case 'approval': return t('guildPost.refused.approval', 'A person says yes first. The question stands in your approvals. After the yes, press again here: one yes is good for one post of this sum.')
    case 'denied': return t('guildPost.refused.denied', 'A person said no to this. Nothing was posted.')
    case 'ceiling': return tp('guildPost.refused.ceiling', 'Its organization lets its agents set aside {max} {unit} at once, at most. Nothing was posted.', { max: show(r.max), unit: u })
    case 'field': return r.words
    case 'words': return r.words || t('guildPost.refused.plain', 'Nothing was posted.')
  }
}
