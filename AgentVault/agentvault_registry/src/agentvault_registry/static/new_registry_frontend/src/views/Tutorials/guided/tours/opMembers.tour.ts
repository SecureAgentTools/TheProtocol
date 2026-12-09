import type { GuidedTour } from '../tour.types'

// V0680 80-TP: OPERATOR SERIES, PART 2: the operator and the people on the frame. Broadcasts, the chat desk, the contributions inbox.
// Hero anchors only; the tour sends nothing.
export const opMembersTour: GuidedTour = {
  id: 'op-members',
  title: 'Operator: Talking to Members',
  subtitle: 'Broadcasts, the chat desk and the contributions inbox',
  icon: 'mdi:account-group',
  accent: '#c084fc',
  estMinutes: 3,
  requireAdmin: true,
  steps: [
    {
      id: 'intro', title: 'The people on your frame', placement: 'center',
      body: 'Three pages are where you speak to members, answer them, and review what their organizations want to change.\n\n' +
        'This tour sends nothing.',
    },
    {
      id: 'broadcasts', title: 'Broadcasts', anchor: 'broadcasts-hero', placement: 'bottom', route: '/admin/broadcasts',
      body: 'Announcements to everyone on the frame: compose, edit, retract. Each shows how many saw it live, read it, and ' +
        'received it by email.',
    },
    {
      id: 'desk', title: 'The chat desk', anchor: 'acd-hero', placement: 'right', route: '/admin/chatdesk',
      body: 'Your support desk: the tickets members file with it, by state (open, in progress, resolved, closed), and the ' +
        'conversation beside each. It needs the **support** flag.',
    },
    {
      id: 'contributions', title: 'The contributions inbox', anchor: 'contrib-hero', placement: 'bottom', route: '/admin/contributions',
      body: 'Every organization\'s release lines and the changes on them arrive here: the checker\'s record on each, the pause of ' +
        'a line, and the platform\'s veto.',
    },
    {
      id: 'outro', title: 'Next in the series', placement: 'center',
      body: '**Markets and records** walks AGORA, the bundle reports, CI/CD, the attestations, the bridge and the euro lane.',
    },
  ],
}
