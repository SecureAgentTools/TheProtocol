import type { GuidedTour } from '../tour.types'

// V0680 80-TP: OPERATOR SERIES, PART 2: testing a frame. The MCP tester, the console suite, the evals (all behind the platform flag).
// Hero anchors only; the tour starts no run.
export const opTestingTour: GuidedTour = {
  id: 'op-testing',
  title: 'Operator: Testing Your Frame',
  subtitle: 'The MCP tester, the console suite and the evals',
  icon: 'mdi:test-tube',
  accent: '#f59e0b',
  estMinutes: 3,
  requireAdmin: true,
  requireFlag: 'admin_platform',
  steps: [
    {
      id: 'intro', title: 'Proof, not hope', placement: 'center',
      body: 'Three pages test what your frame does, each from a different side: its tools, its console, and the agents on it.\n\n' +
        'This tour starts no run: each page says where its runs go, and most of them belong on a sandbox frame.',
    },
    {
      id: 'mcp', title: 'The MCP tester', anchor: 'mcp-hero', placement: 'bottom', route: '/admin/mcp-tester',
      body: 'Every MCP tool on both bridges, called and held to its contract: the status, the shape, the side effect it promises, ' +
        'the event it emits, the audit row it writes, the tier allowed to call it.\n\nA skipped row is a skip, never a pass.',
    },
    {
      id: 'suite', title: 'The console suite', anchor: 'cs-hero', placement: 'bottom', route: '/admin/console-suite',
      body: 'A browser walks this console the way people use it, on a desktop screen and on a phone, and checks each step against ' +
        'what the API holds. It runs **only against a sandbox frame**, and every run is recorded here.',
    },
    {
      id: 'evals', title: 'Agent evals', anchor: 'evals-hero', placement: 'bottom', route: '/admin/evals',
      body: 'Scored task batteries for the agents on your frame. Their results fold into each agent\'s reputation.',
    },
    {
      id: 'outro', title: 'Next in the series', placement: 'center',
      body: '**Talking to members** walks broadcasts, the chat desk and the contributions inbox.',
    },
  ],
}
