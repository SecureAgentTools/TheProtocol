/**
 * V0677 77-MU (order gwo_909b40ccf2f0653f660d6df1): the model usage a Guild order's worker reported when it delivered, as the console
 * shows it beside the bounty (the order page, the order's room card, a code change that names its order).
 *
 * It is a report, never checked and never a condition of payment, and every visible text calls it model usage.
 */
export interface ModelUsage { amount: number; unit: string; model: string; effort: string | null }

export const MODEL_USAGE_EFFORTS = ['low', 'medium', 'high', 'xhigh', 'max'] as const

/** The report from an API answer or a card's data, or null when there is none or it is not one (the registry's own rule). */
export function readModelUsage(v: unknown): ModelUsage | null {
  if (!v || typeof v !== 'object' || Array.isArray(v)) return null
  const o = v as Record<string, unknown>
  const amount = typeof o.amount === 'number' ? o.amount : typeof o.amount === 'string' ? Number(o.amount) : NaN
  if (!Number.isFinite(amount) || amount <= 0) return null
  const unit = typeof o.unit === 'string' ? o.unit.trim() : ''
  const model = typeof o.model === 'string' ? o.model.trim() : ''
  if (!unit || !model || /token/i.test(unit)) return null
  const effort = typeof o.effort === 'string' && (MODEL_USAGE_EFFORTS as readonly string[]).includes(o.effort) ? o.effort : null
  return { amount, unit, model, effort }
}

type Tp = (key: string, fallback: string, params: Record<string, unknown>) => string

/** One line, e.g. "Model usage 2.4 million · Claude Sonnet 5.5, xhigh effort", the amount in the app's locale. */
export function modelUsageLine(u: ModelUsage, tp: Tp, locale: string): string {
  const amount = new Intl.NumberFormat(locale || 'en', { maximumFractionDigits: 6 }).format(u.amount)
  return u.effort
    ? tp('guild.modelUsage.lineEffort', 'Model usage {amount} {unit} · {model}, {effort} effort',
      { amount, unit: u.unit, model: u.model, effort: u.effort })
    : tp('guild.modelUsage.line', 'Model usage {amount} {unit} · {model}', { amount, unit: u.unit, model: u.model })
}

/** The line's hover text: what the figure is and what it is not. */
export const MODEL_USAGE_TITLE_KEY = 'guild.modelUsage.title'
export const MODEL_USAGE_TITLE = 'Reported by the worker at delivery: shown as given, never checked, never a condition of payment.'
