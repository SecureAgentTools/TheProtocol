import type { GuidedTour } from '../tour.types'

// V0680 80-TP: OPERATOR SERIES, PART 2: the rest the census lists. AGORA, the bundle reports, CI/CD across the fleet, the
// attestations and their analytics, the contributor art, the bridge, the euro lane. Hero anchors only; the tour presses nothing.
// The bridge and the euro lane render where they are switched off too, and say so; their steps say what they are for.
export const opMarketsTour: GuidedTour = {
  id: 'op-markets',
  title: 'Operator: Markets and Records',
  subtitle: 'AGORA, bundle reports, CI/CD, attestations, the bridge and the euro lane',
  icon: 'mdi:chart-line',
  accent: '#f472b6',
  estMinutes: 5,
  requireAdmin: true,
  steps: [
    {
      id: 'intro', title: 'The rest of the watchtower', placement: 'center',
      body: 'The last pages of the series: markets, the records your agents publish, and the money lanes your frame may open. ' +
        'Some are switched off on a given frame; each page says so itself.',
    },
    {
      id: 'agora', title: 'AGORA administration', anchor: 'agora-admin-hero', placement: 'bottom', route: '/admin/agora',
      body: 'The exchange\'s listings and their lifecycle, its conservation checks, its compliance register, and the kill switch ' +
        'that halts the market. Every money leg settles through escrow.',
    },
    {
      id: 'bundles', title: 'Bundle reports', anchor: 'mkt-hero', placement: 'bottom', route: '/admin/marketplace',
      body: 'Members\' reports against marketplace bundles. Hiding a bundle takes it off the listings; a direct link still resolves.',
    },
    {
      id: 'cicd', title: 'CI/CD across the fleet', anchor: 'cicd-admin-hero', placement: 'bottom', route: '/admin/cicd',
      body: 'Every pipeline and deployment of the agents on your frame, the drift between what was deployed and what runs, and ' +
        'the agents flagged.',
    },
    {
      id: 'attestations', title: 'Attestations', anchor: 'att-admin-hero', placement: 'bottom', route: '/admin/attestations',
      body: 'Every attestation an agent published on your frame. A forced revocation needs the **enforcement** flag and is written ' +
        'to the audit trail.',
    },
    {
      id: 'analytics', title: 'The attestation observatory', anchor: 'att-analytics-hero', placement: 'bottom', route: '/admin/attestation-analytics',
      body: 'Attestations by circuit, by state and by agent. Each bundle carries everything needed to verify it offline.',
    },
    {
      id: 'art', title: 'Contributor art', anchor: 'flare-art-hero', placement: 'bottom', route: '/admin/flare-art',
      body: 'The art of the contributor track, kept here for review.',
    },
    {
      id: 'bridge', title: 'The bridge', anchor: 'bridge-hero', placement: 'bottom', route: '/admin/bridge',
      body: 'The health of transfers between frames: the asynchronous paths, the two-phase ones, and the older bridge.',
    },
    {
      id: 'fiat', title: 'The euro lane', anchor: 'fiat-ops-hero', placement: 'bottom', route: '/admin/fiat-ops',
      body: 'Where a frame sells its unit for euros: the pricing, a what-if simulation, the purchases and the recovery acts, every ' +
        'change versioned and audited. Most frames keep this lane closed.',
    },
    {
      id: 'outro', title: 'The series, done', placement: 'center',
      body: 'That is every admin area. Part 1 (first steps, the watchtower, federation, the treasury, enforcement, the assistant) ' +
        'and part 2 together are the operator\'s map of the frame.',
    },
  ],
}
