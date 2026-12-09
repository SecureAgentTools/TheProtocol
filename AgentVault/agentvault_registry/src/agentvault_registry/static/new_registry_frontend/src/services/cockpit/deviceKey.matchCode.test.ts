/**
 * V0683 83-DW: the code a new device shows, the one its approver types (services/cockpit/deviceKey matchCode), and the
 * account's waiting removals as one read of its devices gives them (waitingRemovals).
 *
 * The code is the registry's own (device_enrollment.match_code): the same vectors as its test
 * (tests/test_device_matching_removal_v0683.py). It is derived under a label of its own, so the approval's reference,
 * which every enrolled device is sent (sha256 over the credential id), does not give it away.
 * BASE (V0683 83-PC, 12c6a3c84): no matchCode, no waitingRemovals (this file cannot import them).
 */
import { describe, expect, it } from 'vitest'
import { createHash } from 'node:crypto'
import { matchCode, typedCodeComplete, waitingRemovals } from './deviceKey'

const ALPHABET = '23456789ABCDEFGHJKMNPQRSTUVWXYZ'

describe("the code a new device shows", () => {
  it("is the registry's own: the shared vectors", async () => {
    expect(await matchCode('AQID')).toBe('XZH-VS3')
    expect(await matchCode('v0683-dw')).toBe('98S-C8P')
  })

  it("is not what the approval's reference gives away", async () => {
    for (const cred of ['AQID', 'v0683-dw', 'some-credential-id']) {
      // the reference's tail is sha256 over the bare credential id; the code read from those same bytes was the old one
      const bare = createHash('sha256').update(cred).digest()
      const fromReference = Array.from(bare.subarray(0, 6)).map((b) => ALPHABET[b % ALPHABET.length]).join('')
      expect((await matchCode(cred))!.replace('-', ''), cred).not.toBe(fromReference)
    }
  })

  it('a typed code is complete with its six characters, whatever the case, spaces and dashes', () => {
    expect(typedCodeComplete('xzh-vs3')).toBe(true)
    expect(typedCodeComplete(' XZH VS3 ')).toBe(true)
    expect(typedCodeComplete('XZH-VS')).toBe(false)
    expect(typedCodeComplete('')).toBe(false)
    expect(typedCodeComplete(null)).toBe(false)
    // look-alikes are not in a code: 0 O 1 I L
    expect(typedCodeComplete('0O1IL0')).toBe(false)
  })
})

describe("the account's waiting removals", () => {
  const removal = (id: string, due: string, extra: Record<string, unknown> = {}) =>
    ({ id, kind: 'revoke_key', via: 'totp', requested_at: '2026-12-06T10:00:00Z', due_at: due, ...extra })

  it('one entry per removal, with the devices it removes, soonest first', () => {
    const groups = waitingRemovals([
      { id: 3, label: 'Phone A', removal: removal('drm_b', '2026-12-07T12:00:00Z', { via: 'admin' }) },
      { id: 4, label: 'This device', removal: removal('drm_b', '2026-12-07T12:00:00Z', { via: 'admin' }) },
      { id: 5, label: 'Desk', removal: removal('drm_a', '2026-12-07T10:00:00Z', { kind: 'delete' }) },
      { id: 6, label: 'Spare', removal: null },
      { id: 7, label: 'Odd', removal: { id: '' } as any },
    ])
    expect(groups.map((g) => g.id)).toEqual(['drm_a', 'drm_b'])
    expect(groups[0]).toMatchObject({ kind: 'delete', via: 'totp', dueAt: '2026-12-07T10:00:00Z', devices: [{ id: 5, name: 'Desk' }] })
    expect(groups[1].via).toBe('admin')
    expect(groups[1].devices, 'the name every unnamed key once shared is no name').toEqual([{ id: 3, name: 'Phone A' }, { id: 4, name: null }])
  })

  it('nothing waits on a list that could not be read', () => {
    expect(waitingRemovals(null)).toEqual([])
  })
})
