import type { GuidedTour } from '../tour.types'

// V0680 80-TP (the guided tours, phase 2; DESIGN_2026-11-29_GUIDED_TOURS.md, section 2 and section 5 item 10): OPERATOR SERIES, PART 2.
// The admin areas with no tour, in the order a fresh frame's operator meets them. This one: the rules the frame runs by and how it
// presents itself: OPA, the registry card, the release channel, the emission policy. Each stop is a hero anchor (the page's title,
// which always renders), as the series' part 1; the tour reads and points, it presses nothing.
export const opPolicyTour: GuidedTour = {
  id: 'op-policy',
  title: 'Operator: Policy and Identity',
  subtitle: 'OPA, the registry card, the release channel, the emission policy',
  icon: 'mdi:shield-check',
  accent: '#60a5fa',
  estMinutes: 4,
  requireAdmin: true,
  steps: [
    {
      id: 'intro', title: 'The rules your frame runs by', placement: 'center',
      body: 'Four pages decide what your frame allows, what it says about itself, which release it runs and which side may ' +
        'write what to its ledger.\n\nThis tour opens each one and says what it is for. It changes nothing.',
    },
    {
      id: 'opa', title: 'The OPA policy console', anchor: 'opa-hero', placement: 'bottom', route: '/admin/opa',
      body: 'Open Policy Agent checks authorization decisions beside the registry\'s own code. The mode at the top says what it ' +
        'does here: **off**, **shadow** (it only compares, the registry decides) or **enforce** (it can refuse what the code ' +
        'would allow, never allow what the code refuses).\n\nBelow it: the evidence of each decision, and what enforcing ' +
        'would refuse before you switch it on.',
    },
    {
      id: 'card', title: 'The registry card', anchor: 'rce-hero', placement: 'bottom', route: '/admin/registry-card',
      body: 'Your frame\'s **signed card**: who it is (its SPIFFE identity and tier), what it offers and what it costs to use. ' +
        'Every peer and every directory reads it.\n\nThe badge says whether it is signed. What you edit here (the name, ' +
        'the description, the tags, the location, the links) is what the signed card says at its public address.',
    },
    {
      id: 'release', title: 'The release channel', anchor: 'rc-hero', placement: 'bottom', route: '/admin/release-channel',
      body: 'Which release this registry runs, and whether the signed channel has a newer stable release or a hotfix.\n\n' +
        '**You schedule the rollout.** The registry checks the channel and tells you; it never updates itself.',
    },
    {
      id: 'emission', title: 'The emission policy', anchor: 'ep-hero', placement: 'bottom', route: '/admin/emission-policy',
      body: 'For each event type: which side may write it to the ledger (the registry or the TEG), and what the projection ' +
        'counts. Emitting from the wrong side would count a move twice or not at all.\n\nRead it before adding a new event, ' +
        'never change it to make a number fit.',
    },
    {
      id: 'outro', title: 'Next in the series', placement: 'center',
      body: '**Is everything arriving?** walks the pages that watch delivery: the canaries, chat delivery, webhooks and email.',
    },
  ],
}
