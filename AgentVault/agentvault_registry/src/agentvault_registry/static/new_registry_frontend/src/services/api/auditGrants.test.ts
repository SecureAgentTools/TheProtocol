import { describe, expect, it, vi } from 'vitest'
import { grantsInOrder, issueProblems, MAX_DAYS, type AuditGrant } from './auditGrants'

// V0671 71-A1: the issue form's own bounds (the server's) and the order the panel shows grants in.
describe('issueProblems', () => {
  const ok = { scope_kind: 'developer' as const, grantee_handle: 'ada', purpose: 'the annual review', expires_in_days: 7 }

  it('passes a complete form', () => {
    expect(issueProblems(ok)).toEqual([])
    expect(issueProblems({ ...ok, grantee_handle: '', grantee_developer_id: 5 })).toEqual([])
  })

  it('asks a frame-wide grant for the two-factor code (V0671 71-A2)', () => {
    expect(issueProblems({ ...ok, scope_kind: 'frame_money' })).toEqual(['code'])
    expect(issueProblems({ ...ok, scope_kind: 'frame_compliance', totp_code: '12345' })).toEqual(['code'])
    expect(issueProblems({ ...ok, scope_kind: 'frame_money', totp_code: '123456' })).toEqual([])
  })

  it('takes an auditor on another registry by that registry and their id there (V0671 71-A3)', () => {
    const remote = { ...ok, grantee_handle: '', grantee_remote_registry: 'ASIA', grantee_remote_identity: '42' }
    expect(issueProblems(remote)).toEqual([])
    expect(issueProblems({ ...remote, grantee_remote_identity: '' })).toEqual(['grantee'])
    expect(issueProblems({ ...remote, grantee_remote_registry: ' ' })).toEqual(['grantee'])
  })

  it('names each missing or out-of-bounds field', () => {
    expect(issueProblems({ ...ok, scope_kind: 'organization' })).toEqual(['organization'])
    expect(issueProblems({ ...ok, grantee_handle: ' ' })).toEqual(['grantee'])
    expect(issueProblems({ ...ok, purpose: '' })).toEqual(['purpose'])
    expect(issueProblems({ ...ok, purpose: 'x'.repeat(501) })).toEqual(['purpose'])
    expect(issueProblems({ ...ok, expires_in_days: 0 })).toEqual(['days'])
    expect(issueProblems({ ...ok, expires_in_days: MAX_DAYS + 1 })).toEqual(['days'])
    expect(issueProblems({ ...ok, expires_in_days: 2.5 })).toEqual(['days'])
    expect(issueProblems({})).toEqual(['scope', 'grantee', 'purpose', 'days'])
  })
})

describe('grantsInOrder', () => {
  const g = (id: string, state: AuditGrant['state'], created: string, expires: string) =>
    ({ id, state, created_at: created, expires_at: expires } as AuditGrant)

  it('shows live grants first, the soonest to end first, then the rest newest first', () => {
    const rows = [
      g('old-revoked', 'revoked', '2026-11-01T00:00:00Z', '2026-11-05T00:00:00Z'),
      g('live-late', 'live', '2026-11-20T00:00:00Z', '2026-12-10T00:00:00Z'),
      g('new-expired', 'expired', '2026-11-10T00:00:00Z', '2026-11-11T00:00:00Z'),
      g('live-soon', 'live', '2026-11-19T00:00:00Z', '2026-11-25T00:00:00Z'),
    ]
    expect(grantsInOrder(rows).map(r => r.id)).toEqual(['live-soon', 'live-late', 'new-expired', 'old-revoked'])
  })
})

// V0671 71-A2F: the grants call is made only where the registry's config does not say the switch is off.
describe('auditGrantsApi.served', () => {
  it('asks nothing where the registry says audit grants are off (production\'s posture), and asks where it says on or says nothing', async () => {
    const { auditGrantsApi } = await import('./auditGrants')
    const { apiClient } = await import('./client')
    const calls: string[] = []
    const spy = vi.spyOn(apiClient, 'get').mockImplementation(async (url: string) => { calls.push(url); return { data: { grants: [] } } as any })
    try {
      expect(await auditGrantsApi.served({ audit_grants_enabled: false })).toBe(false)
      expect(calls).toEqual([])                                              // switch off: no call at all
      expect(await auditGrantsApi.served({ audit_grants_enabled: true })).toBe(true)
      expect(await auditGrantsApi.served({})).toBe(true)                      // an older registry that does not say: asked as before
      expect(await auditGrantsApi.served(null)).toBe(true)                    // a config that could not be read: asked as before
      expect(calls).toEqual(['/audit-grants', '/audit-grants', '/audit-grants'])
    } finally {
      spy.mockRestore()
    }
  })
})

// V0674 74-RF2: the grantee's two calls for audit openings
describe('audit openings, the grantee\'s calls', () => {
  it('names the key with PUT .../opening-key and asks with POST .../openings, the grant id encoded', async () => {
    const { apiClient } = await import('./client')
    const put = vi.spyOn(apiClient, 'put').mockResolvedValue({ data: { grant_id: 'a/b', opening_key: 'K' } } as any)
    const post = vi.spyOn(apiClient, 'post').mockResolvedValue({ data: { id: 'aop_1' } } as any)
    const { auditGrantsApi } = await import('./auditGrants')
    await auditGrantsApi.setOpeningKey('a/b', 'K')
    expect(put).toHaveBeenCalledWith('/audit-grants/a%2Fb/opening-key', { opening_key: 'K' })
    await auditGrantsApi.askOpening('a/b', 'att-1')
    expect(post).toHaveBeenCalledWith('/audit-grants/a%2Fb/openings', { attestation_id: 'att-1' })
  })
})

