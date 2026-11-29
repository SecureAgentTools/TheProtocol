// V0677 77-KC: the peer drawer's fee tiles read the keys the topology rail sends (Found on the way 5).
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'
import { formatPeerFee, peerFee } from './peerFees'

describe('a peer fee from the topology row', () => {
  it('reads fees_summary.intra_registry and cross_registry, the names the rail sends', () => {
    const s = { intra_registry: 0.5, cross_registry: 0.25 }
    expect(peerFee(s, 'intra')).toBe(0.5)
    expect(peerFee(s, 'cross')).toBe(0.25)
    expect(peerFee(s, 'hosting')).toBeNull()
    expect(peerFee(null, 'intra')).toBeNull()
  })
  it('shows a percent as the card states it, never times a hundred', () => {
    expect(formatPeerFee(0.5)).toBe('0.5%')
    expect(formatPeerFee(2)).toBe('2%')
    expect(formatPeerFee(null)).toBe('—')
  })
  it('the drawer reads its fees through this module', () => {
    const here = dirname(fileURLToPath(import.meta.url))
    const drawer = readFileSync(resolve(here, '..', '..', 'components', 'federation', 'PeerDetailDrawer.vue'), 'utf8')
    expect(drawer).toContain("from '@/services/registryCard/peerFees'")
    expect(drawer).not.toMatch(/f\.intra_pct \?\? f\.intra \?\?/)
  })
})
