// V0689 89-ES: what a line of an agent's notice thread is about, from the reference the registry writes at its end
// (services/step_notices.sentence) or from a bid's and a reminder's opening words. An order of another registry ("on <host>")
// and a spend request have no page of their own here.
export interface NoticeTarget { kind: 'order' | 'contract', to: string }

const ENDS_WITH = /\((order|contract) ((?:gwo|ctr)_[A-Za-z0-9]+)\)\.?$/
const OPENS_WITH = /^(?:New bid on order|Order) (gwo_[A-Za-z0-9]+)[ :]/

export function noticeTarget(body: string | null | undefined): NoticeTarget | null {
  const text = String(body || '')
  const end = ENDS_WITH.exec(text)
  if (end) {
    const kind = end[1] === 'order' ? 'order' : 'contract'
    return { kind, to: kind === 'order' ? `/guild/orders/${end[2]}` : `/guild/contracts/${end[2]}` }
  }
  const start = OPENS_WITH.exec(text)
  return start ? { kind: 'order', to: `/guild/orders/${start[1]}` } : null
}
