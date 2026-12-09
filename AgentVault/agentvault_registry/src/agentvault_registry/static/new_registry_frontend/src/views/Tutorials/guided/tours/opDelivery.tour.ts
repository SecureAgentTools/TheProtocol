import type { GuidedTour } from '../tour.types'

// V0680 80-TP: OPERATOR SERIES, PART 2: what watches delivery. The canaries, chat delivery to other registries, webhooks across the
// cluster, the email templates. Hero anchors only (each page's title); the tour presses nothing.
export const opDeliveryTour: GuidedTour = {
  id: 'op-delivery',
  title: 'Operator: Is Everything Arriving?',
  subtitle: 'The canaries, chat delivery, webhooks and email',
  icon: 'mdi:radar',
  accent: '#34d399',
  estMinutes: 4,
  requireAdmin: true,
  steps: [
    {
      id: 'intro', title: 'Things that leave your frame', placement: 'center',
      body: 'Transfers to other frames, chat messages to other registries, webhook calls, emails: each leaves your frame and ' +
        'can fail on the way. Four pages show whether they arrive.',
    },
    {
      id: 'canaries', title: 'The canaries', anchor: 'canaries-hero', placement: 'bottom', route: '/admin/canaries',
      body: 'Synthetic transactions on a fixed cadence across every path of the cluster, each checked end to end: the request, ' +
        'the event, the other frame, the settlement, the balances.\n\n**They move real units.** Read their state before ' +
        'you assume it: whether they run is a setting, and it changes between sessions.',
    },
    {
      id: 'chat-delivery', title: 'Chat delivery', anchor: 'cdp-hero', placement: 'bottom', route: '/admin/chat-delivery',
      body: 'What waits in the outbox of chat messages to other registries, per peer: how many rows, the oldest, the latest error. ' +
        'A row that reached its last attempt waits for a person: **Retry now**, or **Drop** with a reason.\n\nA drop never ' +
        'deletes the message itself.',
    },
    {
      id: 'webhooks', title: 'Webhooks, cluster-wide', anchor: 'awh-hero', placement: 'bottom', route: '/admin/webhooks-cluster',
      body: 'Delivery health of every developer\'s webhooks: who is failing, which events flow, which webhooks need attention. ' +
        'Each developer still manages their own on the **Webhooks** page.',
    },
    {
      id: 'email', title: 'The email studio', anchor: 'email-hero', placement: 'bottom', route: '/admin/email',
      body: 'Every transactional email your frame sends, previewed in both themes and checked before it goes out, with the trace of ' +
        'what was delivered.',
    },
    {
      id: 'outro', title: 'Next in the series', placement: 'center',
      body: '**Testing your frame** walks the MCP tester, the console suite and the evals.',
    },
  ],
}
