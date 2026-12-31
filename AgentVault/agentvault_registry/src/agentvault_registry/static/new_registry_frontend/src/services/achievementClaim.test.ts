import { describe, expect, it, vi } from 'vitest'
import { tellClaim } from './achievementClaim'

const ui = () => ({ showSuccess: vi.fn(), showWarning: vi.fn(), showInfo: vi.fn() })
const t = (_key: string, fallback: string) => fallback
const funds = { type: 'first_agent', name: 'First agent', reason: 'funds', message: "The registry's funds did not cover it." }

describe('what a claim of achievement payouts tells the developer', () => {
  it('none paid is not called claimed: it says what waits and why', () => {
    const toasts = ui()
    tellClaim({ claimed: 0, waiting: [funds] }, 'Mara', toasts, t)
    expect(toasts.showSuccess).not.toHaveBeenCalled()
    expect(toasts.showWarning).toHaveBeenCalledWith('Not paid yet', "First agent: The registry's funds did not cover it.")
  })

  it('some paid and some waiting say both', () => {
    const toasts = ui()
    tellClaim({ claimed: 2, waiting: [funds] }, 'Mara', toasts, t)
    expect(toasts.showSuccess).toHaveBeenCalledWith('Achievements claimed', '2 payouts → Mara')
    expect(toasts.showWarning).toHaveBeenCalledOnce()
  })

  it('nothing pending says so', () => {
    const toasts = ui()
    tellClaim({ claimed: 0 }, 'Mara', toasts, t)
    expect(toasts.showInfo).toHaveBeenCalledWith('Nothing to claim')
    expect(toasts.showSuccess).not.toHaveBeenCalled()
  })

  it('asks for the reason under its own key', () => {
    const asked: string[] = []
    tellClaim({ claimed: 0, waiting: [funds] }, 'Mara', ui(), (key, fallback) => (asked.push(key), fallback))
    expect(asked).toContain('achievementClaim.why.funds')
  })
})
