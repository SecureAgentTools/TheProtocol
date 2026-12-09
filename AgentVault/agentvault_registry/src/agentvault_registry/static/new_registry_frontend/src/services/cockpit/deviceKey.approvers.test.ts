import { describe, it, expect } from 'vitest'
import { approversFor } from './deviceKey'

/**
 * V0683 83-PC: the devices that can approve this one, as a device waiting for that approval is told about them: every
 * enrolled device of the account other than this one, by name, phone or desk, when its key was enrolled and last used.
 * BASE (V0682 cut 2, a5ab1de62): there is no such list (the waiting notice said "open Approvals there").
 */
describe('the devices that can approve this one', () => {
  const rows = [
    { id: 5, webauthn_credential_id: 'DESK', webauthn_enrolled: true, label: 'Chrome on Linux', platform: 'web', form: 'desk',
      webauthn_enrolled_at: '2026-12-01T09:00:00Z', created_at: '2026-11-01T09:00:00Z', last_seen_at: '2026-12-06T07:00:00Z',
      last_signed_at: '2026-12-05T18:30:00Z' },
    // a push refresh moved last_seen_at; the key never signed: no use is recorded
    { id: 6, webauthn_credential_id: 'OLD', webauthn_enrolled: true, label: 'This device', platform: 'web', form: null,
      webauthn_enrolled_at: null, created_at: '2026-10-02T08:00:00Z', last_seen_at: '2026-12-06T07:00:00Z', last_signed_at: null },
    { id: 7, webauthn_credential_id: 'PUSH', webauthn_enrolled: true, label: null, platform: 'android', form: null },
    { id: 8, webauthn_credential_id: 'MINE', webauthn_enrolled: true, label: 'Chrome on Android', form: 'phone' },
    { id: 9, webauthn_credential_id: 'GONE', webauthn_enrolled: false, label: 'Firefox on Windows', form: 'desk' },
    { id: 10, webauthn_credential_id: null, webauthn_enrolled: false, label: 'ntfy', platform: 'android' },
  ]

  it('lists the enrolled devices other than this one, with what the registry knows of each', () => {
    expect(approversFor('MINE', rows)).toEqual([
      { id: 5, name: 'Chrome on Linux', form: 'desk', enrolledAt: '2026-12-01T09:00:00Z', lastUsedAt: '2026-12-05T18:30:00Z' },
      { id: 6, name: null, form: null, enrolledAt: '2026-10-02T08:00:00Z', lastUsedAt: null },
      { id: 7, name: null, form: 'phone', enrolledAt: null, lastUsedAt: null },
    ])
  })

  it('a list that could not be read names nobody', () => {
    expect(approversFor('MINE', null)).toEqual([])
  })
})
