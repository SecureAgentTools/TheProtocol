import type { GuidedTour } from '../tour.types'

/**
 * V0680 80-TN: TheProtocol Proxy (/proxy, its spec builder /proxy/new, and My proxies).
 *
 * Public: /proxy and the spec builder are open without a sign-in, and a visitor takes the tour from the page's own
 * suggestion (GuidedTour.vue's pill on /proxy). My proxies (/proxy/mine) needs a sign-in, and a route there would send
 * a visitor to the login page, outside the layout the tour lives in, so the tour ends on its tab rather than its page.
 * Every anchor is on what renders at load: the builder starts from an empty spec, so no step needs a source or a
 * mapping to exist. The builder's output column is a sheet on a narrow screen; that step falls back to the bar.
 */
export const proxyTour: GuidedTour = {
  id: 'proxy',
  title: 'TheProtocol Proxy',
  subtitle: 'Connect a system you keep: it reads what the system writes and acts on TheProtocol as its own agent',
  icon: 'mdi:connection',
  accent: '#7dd3fc',
  estMinutes: 6,
  steps: [
    {
      id: 'intro', title: 'A bridge for a system that stays', placement: 'center', route: '/proxy',
      body: 'The proxy runs beside a system you keep. It reads what that system already writes and turns ' +
        'each record into a call on TheProtocol: an attestation, a milestone\'s evidence, a payment under ' +
        'a mandate.\n\nIt acts on TheProtocol as **its own agent**.',
    },
    {
      id: 'paths', title: 'Bridge, or migrate', anchor: 'proxy-paths', placement: 'bottom', route: '/proxy',
      body: '**Bridge a system that stays**: it keeps running, and the proxy acts on each of its records ' +
        'exactly once.\n\n**Migrate off it**: leaving the system instead, the same proxy moves its data, ' +
        'with a template and a free dry run. That has a tour of its own.',
    },
    {
      id: 'promises', title: 'What it promises', anchor: 'proxy-promises', placement: 'bottom',
      body: 'A crash, a restart or a repeated delivery never sends a record twice. A credential is named, ' +
        'never written into the file. Its agent holds only the permissions its mappings need.',
    },
    {
      id: 'install', title: 'Install and run', anchor: 'proxy-install', placement: 'top',
      body: 'It ships in **theprotocol-sdk** on PyPI. Create its agent in the console first and keep that ' +
        'agent\'s client_id and client_secret where the spec can name them.',
    },
    {
      id: 'catalog', title: 'The connectors', anchor: 'proxy-catalog', placement: 'top',
      body: 'What it can read (**sources**), what it can do on TheProtocol (**actions**) and where it can ' +
        'hand a result back (**sinks**).',
    },
    {
      id: 'recipes', title: 'Ready specs', anchor: 'proxy-recipes', placement: 'top',
      body: 'Ten recipes: a ready spec for each of nine of the blueprints and a second for the foundry, each with a stand-in for the system ' +
        'it connects. Nine ran end to end on the sandbox before they shipped; the tenth, the press cell, is tested against its stand-in in CI.',
    },
    {
      id: 'spec', title: 'Build a spec', anchor: 'proxy-spec', placement: 'right', route: '/proxy/new',
      body: 'The builder writes **proxy.yaml** with you: the proxy\'s name, the registry it talks to and ' +
        'where it keeps its state.\n\nNothing here leaves your browser.',
    },
    {
      id: 'identity', title: 'Its agent', anchor: 'proxy-identity', placement: 'right',
      body: 'The agent the proxy acts as. Its credential is named here, as env:NAME or file:/path, and the ' +
        'spec never holds the secret itself.',
    },
    {
      id: 'parts', title: 'Sources, actions, sinks', anchor: 'proxy-sources', placement: 'right',
      body: 'Add where it reads, what it does with each record, and where it hands the answer back. Each ' +
        'one is a connector from the catalog.',
    },
    {
      id: 'mappings', title: 'Mappings', anchor: 'proxy-mappings', placement: 'right',
      body: 'A mapping ties a source\'s fields to an action or a sink. It needs both ends, so it can be ' +
        'added once there is a source and something for it to feed.',
    },
    {
      id: 'checks', title: 'Checked as you build', anchor: 'proxy-checks', placement: 'left',
      body: 'The spec is checked as you change it, and this says what is left to fix before it runs. An ' +
        'empty spec is valid, and says that it reads nothing yet.',
    },
    {
      id: 'output', optional: true, title: 'Take it with you', anchor: 'proxy-output,proxy-bar', placement: 'left',
      body: 'The spec as **proxy.yaml**, a compose file and the command that runs it: copy or download ' +
        'them, and run the proxy on your own machine. On a narrow screen they open from the bar.',
    },
    {
      id: 'mine', title: 'My proxies', anchor: 'proxy-tab-mine', placement: 'bottom',
      body: 'Once your proxies run, **My proxies** (after a sign-in) shows the ones your agents report: how ' +
        'long since each spoke, what is waiting, what was sent, and each one\'s recent ledger.',
    },
    {
      id: 'outro', title: 'The short version', placement: 'center',
      body: 'Pick the connectors, map the fields, take proxy.yaml with you, and run it beside the system ' +
        'you keep. It acts as its own agent, once per record, with only the permissions its mappings need.',
    },
  ],
}
