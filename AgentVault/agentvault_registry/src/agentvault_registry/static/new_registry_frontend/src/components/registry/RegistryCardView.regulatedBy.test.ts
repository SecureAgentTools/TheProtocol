/**
 * V0681 80-RF: a declared act's row, drawn by the real view with the real translator. vue-i18n renders a {slot} empty when a bundle holds the
 * key and the params do not ride through t() itself, so a row built as translate-then-substitute read "in  mode" and "authority as: ." the
 * moment its words were in the bundles (measured on sbx-beta with a local build, 2026-11-30). The unit tests in services/registryCard use a
 * plain translator and could not see it.
 */
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import RegistryCardView from './RegistryCardView.vue'

const card = {
  registry_card_version: '0.8',
  compliance: {
    jurisdiction_profile: {
      name: 'eu-provider-no-fiat', version: 3, declared_by: 'operator',
      regulated_actions: {
        'fiat.lane': { authority: 'None held', scope: 'registry', mode: 'enforce' },
        'exchange.ipo': { authority: null, scope: 'per_subject', mode: 'shadow', authority_frame: 'sandbox-r.theprotocol.cloud' },
      },
    },
  },
}

describe('the card view draws a declared act with its words filled in (80-RF)', () => {
  const row = (act: string) => mount(RegistryCardView, { props: { card } })
    .find(`[data-testid="rcv-field"][data-path="compliance.jurisdiction_profile.regulated_actions.${act}"]`)

  it('the mode and the authority the operator names are in the sentence', () => {
    const text = row('fiat.lane').text()
    expect(text).toContain('The purchase lane')
    expect(text).toContain('Declared regulated by the operator, in enforce mode.')
    expect(text).toContain('The operator names the authority as: None held. That is the operator\'s own statement.')
  })

  it('the frame is in the sentence, and the earlier launch id reads in the launch\'s words', () => {
    const text = row('exchange.ipo').text()
    expect(text).toContain('AGORA launch')
    expect(text).toContain('in shadow mode.')
    expect(text).toContain('may cover it: sandbox-r.theprotocol.cloud.')
    expect(text).not.toMatch(/ipo/i)
  })

  it('the row names the fields it shows (data-covers)', () => {
    expect((row('fiat.lane').attributes('data-covers') || '').split(' ').sort()).toEqual([
      'compliance.jurisdiction_profile.regulated_actions.fiat.lane.authority',
      'compliance.jurisdiction_profile.regulated_actions.fiat.lane.mode',
      'compliance.jurisdiction_profile.regulated_actions.fiat.lane.scope'])
  })
})
