/**
 * V0681 80-F1 (token-economics 2, and agora, staking, governance, disputes and attestations, the same wallet step): the wallet step's
 * button gives way to "You act as <name>" when an agent acts; its press already continued then (GuidedTour.onCta).
 * RED before: the button read "Create my wallet agent" whatever the person was acting as.
 */
import { describe, expect, it } from 'vitest'
import { actingAgentName, ctaLabel } from './tourCta'
import gt from './GuidedTour.vue?raw'
import { TOURS } from './tourRegistry'

const tp = (_k: string, fb: string, p: Record<string, unknown>) => fb.replace(/\{(\w+)\}/g, (_m, k) => String(p[k]))
const wallet = { label: 'Create my wallet agent', do: 'create-wallet' }

describe('the wallet step names the agent the person acts as (80-F1)', () => {
  it('an acting agent: "You act as <name>"', () => {
    expect(ctaLabel(wallet, 'Lantern Wallet (demo)', tp)).toBe('You act as Lantern Wallet (demo)')
  })

  it('no agent acting: the step\'s own label', () => {
    expect(ctaLabel(wallet, '', tp)).toBe('Create my wallet agent')
    expect(ctaLabel({ label: 'Open it', do: 'click-anchor' }, 'Lantern Wallet (demo)', tp)).toBe('Open it')
    expect(ctaLabel(undefined, 'x', tp)).toBe('')
  })

  it('the acting agent needs its token, and is named by its name, else its DID', () => {
    expect(actingAgentName({ name: 'Lantern Wallet (demo)', did: 'did:x:1' }, 'tok')).toBe('Lantern Wallet (demo)')
    expect(actingAgentName({ name: '', did: 'did:x:1' }, 'tok')).toBe('did:x:1')
    expect(actingAgentName({ name: 'Lantern Wallet (demo)' }, null)).toBe('')
    expect(actingAgentName(null, 'tok')).toBe('')
  })

  it('the coach card renders it, for every tour whose step creates a wallet', () => {
    expect(gt).toContain('{{ stepCtaLabel }}')
    expect(gt).not.toContain('{{ tour.currentStep.cta.label }}')
    const tours = TOURS.filter((t) => t.steps.some((s) => s.cta?.do === 'create-wallet')).map((t) => t.id).sort()
    expect(tours).toEqual(['agora', 'attestations', 'disputes', 'governance', 'pocket', 'staking', 'token-economics'])
  })
})
