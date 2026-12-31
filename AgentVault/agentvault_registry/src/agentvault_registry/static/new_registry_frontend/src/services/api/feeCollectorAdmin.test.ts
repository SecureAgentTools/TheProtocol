import { describe, expect, it, vi } from 'vitest'

const post = vi.hoisted(() => vi.fn(async () => ({ data: { transaction_id: 't1' } })))
vi.mock('./client', () => ({ apiClient: { post, get: vi.fn() } }))

import { feeCollectorAdminService } from './feeCollectorAdmin'

describe('the payout from the fee account', () => {
  it('hands its key on as the Idempotency-Key', async () => {
    const req = { target_agent_did: 'did:theprotocol:x', amount: '3', reason: 'manual_payout' }
    await feeCollectorAdminService.distribute(req, 'key-1')
    expect(post).toHaveBeenCalledWith('/admin/fee-collector/distribute', req, { headers: { 'Idempotency-Key': 'key-1' } })
  })
})
